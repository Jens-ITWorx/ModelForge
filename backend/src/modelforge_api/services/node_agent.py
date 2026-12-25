from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn, TypeVar

from sqlalchemy import update
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from modelforge_api.db import rows_affected
from modelforge_api.domain.agent_protocol import (
    EnrollmentRequest,
    EnrollmentResponse,
    EnrollmentTokenCreate,
    EnrollmentTokenCreated,
    HeartbeatRequest,
    InventoryReport,
    NodeCredentialCreated,
    NodeManagementUpdate,
    ObservationAck,
    TelemetryReport,
)
from modelforge_api.domain.enums import NodeLiveness, ObservationSource
from modelforge_api.domain.hardware import NvidiaCollection, ObservedValue
from modelforge_api.persistence.hardware_repository import HardwareRepository
from modelforge_api.persistence.models import (
    AcceleratorTelemetryLatest,
    ComputeNode,
    HostTelemetryLatest,
    NodeCredential,
    NodeEnrollment,
    StorageVolumeState,
)
from modelforge_api.services.audit import AuditWriter
from modelforge_api.services.hardware_inventory import HardwareInventoryService
from modelforge_api.settings import Settings


class AgentProtocolError(RuntimeError):
    status_code = 400
    code = "agent_protocol_error"


class AgentAuthenticationError(AgentProtocolError):
    status_code = 401
    code = "agent_authentication_failed"


class AgentAuthorizationError(AgentProtocolError):
    status_code = 403
    code = "agent_not_authorized"


class AgentConflictError(AgentProtocolError):
    status_code = 409
    code = "agent_conflict"


class AgentNotFoundError(AgentProtocolError):
    status_code = 404
    code = "agent_resource_not_found"


@dataclass(frozen=True, slots=True)
class NodeAuthenticationEvidence:
    """Secret-free proof that pre-body authentication accepted one exact node credential."""

    credential_id: uuid.UUID
    node_id: uuid.UUID
    credential_sha256: str


def secret_hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


T = TypeVar("T")

# How stale a node credential's last-used timestamp may get before a request writes it again.
CREDENTIAL_LAST_USED_RESOLUTION = timedelta(seconds=60)


class _StaticCollector[T]:
    def __init__(self, value: T) -> None:
        self.value = value

    def collect(self) -> T:
        return self.value


class NodeAgentService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.repository = HardwareRepository(session)

    def _audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str | None,
        details: dict[str, Any],
    ) -> None:
        AuditWriter(self.session, "operator", "node-management").write(
            action, resource_type, resource_id, details
        )

    def create_enrollment(self, request: EnrollmentTokenCreate) -> EnrollmentTokenCreated:
        now = datetime.now(UTC)
        enrollment_id = uuid.uuid4()
        raw = f"mfenroll_{enrollment_id}_{secrets.token_urlsafe(32)}"
        enrollment = NodeEnrollment(
            id=enrollment_id,
            token_hash=secret_hash(raw),
            scope="node.enroll",
            requested_metadata=request.model_dump(mode="json"),
            expires_at=now + timedelta(seconds=request.expires_in_seconds),
        )
        self.session.add(enrollment)
        self.session.flush()
        self._audit(
            "NODE_ENROLLMENT_TOKEN_CREATED",
            "node_enrollment",
            str(enrollment.id),
            {"expires_at": enrollment.expires_at.isoformat()},
        )
        self.session.commit()
        return EnrollmentTokenCreated(
            id=str(enrollment.id),
            enrollment_token=raw,
            expires_at=enrollment.expires_at,
            setup_environment={
                "MODELFORGE_AGENT_ENROLLMENT_TOKEN": raw,
                "MODELFORGE_AGENT_CONTROL_PLANE_URL": "<control-plane-url>",
            },
        )

    def revoke_enrollment(self, enrollment_id: uuid.UUID) -> None:
        # Revocation and enrolment claim the same row with mutually exclusive predicates. On
        # PostgreSQL a concurrent UPDATE waits for the row owner, then re-evaluates its predicate
        # against the committed row: either revocation sets `revoked_at`, or enrolment sets
        # `used_at` and mints a credential in that same transaction. Both cannot report success.
        revoked = rows_affected(
            self.session.execute(
                update(NodeEnrollment)
                .where(
                    NodeEnrollment.id == enrollment_id,
                    NodeEnrollment.used_at.is_(None),
                    NodeEnrollment.revoked_at.is_(None),
                )
                .values(revoked_at=datetime.now(UTC))
                .execution_options(synchronize_session=False)
            )
        )
        if revoked == 1:
            self._audit(
                "NODE_ENROLLMENT_TOKEN_REVOKED",
                "node_enrollment",
                str(enrollment_id),
                {},
            )
            self.session.commit()
            return

        # A failed conditional write may leave an identity-mapped object stale. Roll back the
        # read transaction and force a database refresh before classifying the losing outcome.
        self.session.rollback()
        self.session.expire_all()
        enrollment = self.session.get(NodeEnrollment, enrollment_id, populate_existing=True)
        if enrollment is None:
            raise AgentNotFoundError("enrollment token not found")
        if enrollment.used_at is not None:
            raise AgentConflictError("used enrollment token cannot be revoked")
        if enrollment.revoked_at is not None:
            # DELETE is idempotent, but only the UPDATE winner emitted a revocation audit event.
            return
        raise AgentConflictError("enrollment token changed during revocation")

    def _claim_enrollment(
        self,
        *,
        enrollment_id: uuid.UUID,
        token_hash: str,
        claim_now: datetime,
    ) -> bool:
        return (
            rows_affected(
                self.session.execute(
                    update(NodeEnrollment)
                    .where(
                        NodeEnrollment.id == enrollment_id,
                        NodeEnrollment.token_hash == token_hash,
                        NodeEnrollment.used_at.is_(None),
                        NodeEnrollment.revoked_at.is_(None),
                        NodeEnrollment.scope == "node.enroll",
                        NodeEnrollment.expires_at > claim_now,
                    )
                    .values(used_at=claim_now)
                    .execution_options(synchronize_session=False)
                )
            )
            == 1
        )

    def _raise_failed_enrollment_claim(
        self,
        *,
        enrollment_id: uuid.UUID,
        token_hash: str,
        claim_now: datetime,
    ) -> NoReturn:
        # The conditional UPDATE is the authorization decision. Discard its transaction and
        # refresh explicitly so a cached pre-race row cannot determine the typed losing result.
        self.session.rollback()
        self.session.expire_all()
        enrollment = self.session.get(NodeEnrollment, enrollment_id, populate_existing=True)
        if enrollment is None or not hmac.compare_digest(enrollment.token_hash, token_hash):
            raise AgentAuthenticationError("invalid enrollment token")
        if enrollment.scope != "node.enroll":
            raise AgentAuthorizationError("enrollment token scope is not authorized")
        if enrollment.revoked_at is not None:
            raise AgentAuthenticationError("enrollment token revoked")
        if enrollment.used_at is not None:
            raise AgentAuthenticationError("enrollment token already used")
        if _aware(enrollment.expires_at) <= claim_now:
            raise AgentAuthenticationError("enrollment token expired")
        raise AgentAuthenticationError("enrollment token is no longer claimable")

    def enroll(self, request: EnrollmentRequest) -> EnrollmentResponse:
        if request.metadata.protocol_version != self.settings.agent_protocol_version:
            raise AgentConflictError(
                f"agent protocol {request.metadata.protocol_version} is incompatible; "
                f"control plane supports {self.settings.agent_protocol_version}"
            )
        token_hash = secret_hash(request.enrollment_token)
        enrollment = self.repository.enrollment_by_hash(token_hash)
        validation_now = datetime.now(UTC)
        if enrollment is None or not hmac.compare_digest(
            enrollment.token_hash, token_hash
        ):
            raise AgentAuthenticationError("invalid enrollment token")
        if enrollment.scope != "node.enroll":
            raise AgentAuthorizationError("enrollment token scope is not authorized")
        if enrollment.revoked_at is not None:
            raise AgentAuthenticationError("enrollment token revoked")
        if enrollment.used_at is not None:
            raise AgentAuthenticationError("enrollment token already used")
        if _aware(enrollment.expires_at) <= validation_now:
            raise AgentAuthenticationError("enrollment token expired")

        node = self.repository.node_by_key_for_update(request.identity_key)
        if node is not None and node.decommissioned_at is not None:
            raise AgentConflictError(
                "decommissioned node identity requires an explicit recovery enrollment flow"
            )

        # Re-sample time immediately before the authorization write. The claim predicate binds
        # every mutable authorization fact, including token identity and expiry, so a validation-
        # to-use interleaving cannot mint a credential from a token that is no longer valid.
        claim_now = datetime.now(UTC)
        claimed = self._claim_enrollment(
            enrollment_id=enrollment.id,
            token_hash=token_hash,
            claim_now=claim_now,
        )
        if not claimed:
            self._raise_failed_enrollment_claim(
                enrollment_id=enrollment.id,
                token_hash=token_hash,
                claim_now=claim_now,
            )

        # `synchronize_session=False` keeps the authorization UPDATE free of ORM-side inference.
        # Refresh the winning row before using the same identity-mapped instance below.
        self.session.refresh(enrollment)
        now = claim_now

        requested = enrollment.requested_metadata or {}
        created = node is None
        if node is None:
            node = ComputeNode(key=request.identity_key, hostname=request.hostname)
            self.session.add(node)
            self.session.flush()
        node.hostname = request.hostname
        node.display_name = (
            requested.get("display_name") or node.display_name or request.display_name
        )
        node.identity_source = request.identity_source
        node.enabled = True
        node.role = requested.get("role")
        node.labels = requested.get("labels") or {}
        node.production_eligible = bool(requested.get("production_eligible", False))
        node.lab_eligible = bool(requested.get("lab_eligible", True))
        node.benchmark_eligible = bool(requested.get("benchmark_eligible", False))
        node.observation_source = ObservationSource.REMOTE_AGENT
        node.liveness_state = NodeLiveness.ONLINE
        node.agent_version = request.metadata.agent_version
        node.agent_protocol_version = request.metadata.protocol_version
        node.agent_capabilities = request.metadata.supported_capabilities
        node.agent_started_at = request.metadata.started_at
        node.last_heartbeat_at = now

        try:
            self.session.flush()
        except StaleDataError as exc:
            self.session.rollback()
            raise AgentConflictError(
                "compute node changed during enrollment; retry with the unused enrollment token"
            ) from exc

        existing = self.repository.active_credential_for_node(node.id)
        if existing is not None:
            existing.revoked_at = now
        credential_id = uuid.uuid4()
        raw_credential = f"mfnode_{credential_id}_{secrets.token_urlsafe(48)}"
        credential = NodeCredential(
            id=credential_id,
            compute_node_id=node.id,
            secret_hash=secret_hash(raw_credential),
            scope="node.publish",
        )
        self.session.add(credential)
        self.session.flush()
        enrollment.enrolled_node_id = node.id
        self._audit(
            "NODE_ENROLLED",
            "compute_node",
            str(node.id),
            {"created": created, "credential_id": str(credential.id)},
        )
        self.session.commit()
        return EnrollmentResponse(
            node_id=str(node.id),
            credential_id=str(credential.id),
            node_credential=raw_credential,
        )

    @staticmethod
    def _parse_credential(authorization: str | None) -> tuple[uuid.UUID, str]:
        if not authorization or not authorization.startswith("Bearer "):
            raise AgentAuthenticationError("node credential required")
        raw = authorization.removeprefix("Bearer ").strip()
        parts = raw.split("_", 2)
        if len(parts) != 3 or parts[0] != "mfnode":
            raise AgentAuthenticationError("invalid node credential")
        try:
            credential_id = uuid.UUID(parts[1])
        except ValueError as exc:
            raise AgentAuthenticationError("invalid node credential") from exc
        return credential_id, raw

    def _resolve_authenticated_node(
        self,
        credential_id: uuid.UUID,
        raw: str,
        *,
        update_last_used: bool,
        lock_node: bool = False,
    ) -> tuple[NodeCredential, ComputeNode]:
        credential = self.repository.credential(credential_id)
        if credential is None or credential.revoked_at is not None:
            raise AgentAuthenticationError("node credential revoked or unknown")
        if not hmac.compare_digest(credential.secret_hash, secret_hash(raw)):
            raise AgentAuthenticationError("invalid node credential")
        if credential.scope != "node.publish":
            raise AgentAuthorizationError("node credential scope is not authorized for publishing")
        node = (
            self.repository.node_for_update(credential.compute_node_id)
            if lock_node
            else self.repository.node(credential.compute_node_id)
        )
        if node is None:
            raise AgentAuthenticationError("credential node no longer exists")
        if node.decommissioned_at is not None:
            raise AgentAuthenticationError("node credential belongs to a decommissioned node")
        if not node.enabled:
            raise AgentAuthorizationError("compute node is disabled")
        if update_last_used:
            now = datetime.now(UTC)
            last_used = _aware(credential.last_used_at) if credential.last_used_at else None
            # An idle worker authenticates several times a second; writing the credential row on
            # each request was the control plane's main idle write. Revocation is still checked
            # on every request above; only this usage timestamp is coarser.
            if last_used is None or now - last_used >= CREDENTIAL_LAST_USED_RESOLUTION:
                credential.last_used_at = now
        return credential, node

    def authenticate_with_evidence(
        self, authorization: str | None
    ) -> tuple[tuple[NodeCredential, ComputeNode], NodeAuthenticationEvidence]:
        credential_id, raw = self._parse_credential(authorization)
        credential, node = self._resolve_authenticated_node(
            credential_id,
            raw,
            update_last_used=True,
        )
        return (credential, node), NodeAuthenticationEvidence(
            credential_id=credential.id,
            node_id=node.id,
            credential_sha256=secret_hash(raw),
        )

    def authenticate(self, authorization: str | None) -> tuple[NodeCredential, ComputeNode]:
        credential_id, raw = self._parse_credential(authorization)
        return self._resolve_authenticated_node(
            credential_id,
            raw,
            update_last_used=True,
            lock_node=True,
        )

    def reuse_authentication(
        self,
        evidence: NodeAuthenticationEvidence,
        authorization: str | None,
    ) -> tuple[NodeCredential, ComputeNode]:
        """Revalidate current node state while reusing the pre-body credential proof."""

        credential_id, raw = self._parse_credential(authorization)
        if credential_id != evidence.credential_id or not hmac.compare_digest(
            secret_hash(raw), evidence.credential_sha256
        ):
            raise AgentAuthenticationError("invalid node credential")
        credential, node = self._resolve_authenticated_node(
            credential_id,
            raw,
            update_last_used=False,
            lock_node=True,
        )
        if node.id != evidence.node_id:
            raise AgentAuthenticationError("credential node identity changed")
        return credential, node

    @staticmethod
    def _assert_identity(node: ComputeNode, identity_key: str) -> None:
        if node.key != identity_key:
            raise AgentAuthorizationError("credential cannot publish for another node")

    @staticmethod
    def _assert_not_decommissioned(node: ComputeNode) -> None:
        if node.decommissioned_at is not None:
            raise AgentConflictError("decommissioned compute node cannot publish agent state")

    def _locked_publishable_node(self, node: ComputeNode) -> ComputeNode:
        """Fence an authenticated agent write against concurrent lifecycle changes.

        Agent routes also take this row lock while revalidating authentication. Keeping the same
        node-first lock order here protects direct service callers and makes each state publisher
        independently fail closed if its caller holds a stale ORM instance.
        """
        current = self.repository.node_for_update(node.id)
        if current is None:
            raise AgentNotFoundError("compute node no longer exists")
        self._assert_not_decommissioned(current)
        if not current.enabled:
            raise AgentAuthorizationError("compute node is disabled")
        return current

    def heartbeat(self, node: ComputeNode, request: HeartbeatRequest) -> ObservationAck:
        node = self._locked_publishable_node(node)
        self._assert_identity(node, request.identity_key)
        if request.metadata.protocol_version != self.settings.agent_protocol_version:
            raise AgentConflictError("agent protocol version is incompatible")
        now = datetime.now(UTC)
        previous = NodeLiveness(node.liveness_state)
        node.agent_version = request.metadata.agent_version
        node.agent_protocol_version = request.metadata.protocol_version
        node.agent_capabilities = request.metadata.supported_capabilities
        node.agent_started_at = request.metadata.started_at
        node.last_heartbeat_at = now
        node.last_connection_error = request.last_error
        node.liveness_state = NodeLiveness.ONLINE
        if previous in {NodeLiveness.STALE, NodeLiveness.OFFLINE}:
            self._audit("NODE_RETURNED_ONLINE", "compute_node", str(node.id), {"from": previous})
        self.session.commit()
        return ObservationAck(accepted=True, received_at=now)

    def publish_inventory(self, node: ComputeNode, report: InventoryReport) -> ObservationAck:
        node = self._locked_publishable_node(node)
        self._assert_identity(node, report.identity_key)
        if report.host.identity_key != node.key:
            raise AgentAuthorizationError("host inventory identity does not match credential node")
        if report.protocol_version != self.settings.agent_protocol_version:
            raise AgentConflictError("agent protocol version is incompatible")
        if report.sequence <= node.inventory_sequence:
            return ObservationAck(
                accepted=False,
                reason="replayed inventory sequence",
                received_at=datetime.now(UTC),
            )
        received_at = datetime.now(UTC)
        if _aware(report.observed_at) > received_at + timedelta(
            seconds=self.settings.agent_max_clock_skew_seconds
        ):
            node.inventory_sequence = report.sequence
            node.last_inventory_received_at = received_at
            node.last_connection_error = "inventory observation exceeds clock-skew limit"
            self.session.commit()
            return ObservationAck(
                accepted=False,
                reason="future inventory observation retained last-good state",
                received_at=received_at,
            )
        if node.last_inventory_observed_at is not None and _aware(report.observed_at) <= _aware(
            node.last_inventory_observed_at
        ):
            node.inventory_sequence = report.sequence
            node.last_inventory_received_at = received_at
            node.last_connection_error = "inventory observation clock moved backwards"
            self.session.commit()
            return ObservationAck(
                accepted=False,
                reason="older inventory observation retained last-good state",
                received_at=received_at,
            )
        nvidia = NvidiaCollection(
            availability=report.nvidia.availability,
            reason=report.nvidia.reason,
            inventory=report.nvidia.inventory,
            telemetry=[],
            observed_at=report.observed_at,
        )
        HardwareInventoryService(
            self.session,
            _StaticCollector(report.host),
            _StaticCollector(nvidia),
            source=ObservationSource.REMOTE_AGENT,
            received_at=received_at,
            observation_sequence=report.sequence,
        ).refresh()
        refreshed_node = self.repository.node(node.id)
        if refreshed_node is None:
            raise AgentNotFoundError("compute node disappeared during reconciliation")
        refreshed_node.inventory_sequence = report.sequence
        refreshed_node.last_inventory_observed_at = report.observed_at
        refreshed_node.last_inventory_received_at = received_at
        refreshed_node.last_connection_error = None
        self.session.commit()
        return ObservationAck(accepted=True, received_at=received_at)

    @staticmethod
    def _value(observation: ObservedValue[T]) -> T | None:
        return observation.value if observation.availability.value == "known" else None

    def publish_telemetry(self, node: ComputeNode, report: TelemetryReport) -> ObservationAck:
        node = self._locked_publishable_node(node)
        self._assert_identity(node, report.identity_key)
        if report.protocol_version != self.settings.agent_protocol_version:
            raise AgentConflictError("agent protocol version is incompatible")
        if report.sequence <= node.telemetry_sequence:
            return ObservationAck(
                accepted=False,
                reason="replayed telemetry sequence",
                received_at=datetime.now(UTC),
            )
        received_at = datetime.now(UTC)
        if _aware(report.observed_at) > received_at + timedelta(
            seconds=self.settings.agent_max_clock_skew_seconds
        ):
            node.telemetry_sequence = report.sequence
            node.last_telemetry_received_at = received_at
            node.last_connection_error = "telemetry observation exceeds clock-skew limit"
            self.session.commit()
            return ObservationAck(
                accepted=False,
                reason="future telemetry observation retained last-good state",
                received_at=received_at,
            )
        if node.last_telemetry_observed_at is not None and _aware(report.observed_at) <= _aware(
            node.last_telemetry_observed_at
        ):
            node.telemetry_sequence = report.sequence
            node.last_telemetry_received_at = received_at
            node.last_connection_error = "telemetry observation clock moved backwards"
            self.session.commit()
            return ObservationAck(
                accepted=False,
                reason="older telemetry observation retained last-good state",
                received_at=received_at,
            )
        host = self.repository.host_telemetry(node.id)
        if host is None:
            host = HostTelemetryLatest(compute_node_id=node.id, observed_at=report.observed_at)
            self.session.add(host)
        host.available_ram_bytes = self._value(report.available_ram_bytes)
        host.availability = {
            "available_ram_bytes": report.available_ram_bytes.model_dump(mode="json")
        }
        host.observed_at = report.observed_at
        host.received_at = received_at
        for storage in report.storage:
            current = self.repository.storage_by_key(node.id, storage.purpose, storage.path)
            if current is None:
                current = StorageVolumeState(
                    compute_node_id=node.id,
                    purpose=storage.purpose,
                    path=storage.path,
                    observed_at=report.observed_at,
                )
                self.session.add(current)
            current.total_bytes = self._value(storage.total_bytes)
            current.used_bytes = self._value(storage.used_bytes)
            current.free_bytes = self._value(storage.free_bytes)
            current.availability = {
                field: getattr(storage, field).model_dump(mode="json")
                for field in ("total_bytes", "used_bytes", "free_bytes")
            }
            current.observed_at = report.observed_at
            current.received_at = received_at
        known = {item.device_uuid: item for item in self.repository.accelerators(node.id)}
        for telemetry in report.accelerators:
            accelerator = known.get(telemetry.device_uuid)
            if accelerator is None:
                raise AgentConflictError(
                    f"telemetry references unknown accelerator {telemetry.device_uuid}"
                )
            latest = self.repository.accelerator_telemetry(accelerator.id)
            if latest is None:
                latest = AcceleratorTelemetryLatest(
                    accelerator_id=accelerator.id, observed_at=telemetry.observed_at
                )
                self.session.add(latest)
            for field in (
                "used_vram_bytes",
                "free_vram_bytes",
                "gpu_utilization_percent",
                "memory_utilization_percent",
                "temperature_c",
                "power_draw_w",
                "power_limit_w",
                "graphics_clock_mhz",
                "memory_clock_mhz",
                "fan_speed_percent",
                "performance_state",
            ):
                setattr(latest, field, self._value(getattr(telemetry, field)))
            latest.availability = {
                field: getattr(telemetry, field).model_dump(mode="json")
                for field in (
                    "used_vram_bytes",
                    "free_vram_bytes",
                    "gpu_utilization_percent",
                    "memory_utilization_percent",
                    "temperature_c",
                    "power_draw_w",
                    "power_limit_w",
                    "graphics_clock_mhz",
                    "memory_clock_mhz",
                    "fan_speed_percent",
                    "performance_state",
                )
            }
            latest.observed_at = telemetry.observed_at
            latest.received_at = received_at
        node.telemetry_sequence = report.sequence
        node.last_telemetry_observed_at = report.observed_at
        node.last_telemetry_received_at = received_at
        node.last_connection_error = None
        self.session.commit()
        return ObservationAck(accepted=True, received_at=received_at)

    def update_node(self, node_id: uuid.UUID, update: NodeManagementUpdate) -> ComputeNode:
        node = self.repository.node_for_update(node_id)
        if node is None:
            raise AgentNotFoundError("compute node not found")
        if node.decommissioned_at is not None:
            raise AgentConflictError("decommissioned compute node cannot be updated")
        values = update.model_dump(exclude_unset=True)
        if "enabled" in values:
            raise AgentConflictError(
                "node enabled state requires an impact preview and typed confirmation"
            )
        for key, value in values.items():
            setattr(node, key, value)
        self.session.commit()
        return node

    def revoke_credential(self, node_id: uuid.UUID) -> None:
        credential = self.repository.active_credential_for_node(node_id)
        if credential is None:
            raise AgentNotFoundError("active node credential not found")
        credential.revoked_at = datetime.now(UTC)
        node = self.repository.node(node_id)
        if node is not None:
            node.liveness_state = NodeLiveness.OFFLINE
            node.last_connection_error = "node credential revoked"
        self._audit(
            "NODE_CREDENTIAL_REVOKED",
            "node_credential",
            str(credential.id),
            {"node_id": str(node_id)},
        )
        self.session.commit()

    def rotate_credential(self, node_id: uuid.UUID) -> NodeCredentialCreated:
        node = self.repository.node_for_update(node_id)
        if node is None:
            raise AgentNotFoundError("compute node not found")
        if node.decommissioned_at is not None:
            raise AgentConflictError("decommissioned compute node cannot rotate credentials")
        current = self.repository.active_credential_for_node(node_id)
        if current is not None:
            current.revoked_at = datetime.now(UTC)
            self.session.flush()
        credential_id = uuid.uuid4()
        raw = f"mfnode_{credential_id}_{secrets.token_urlsafe(48)}"
        credential = NodeCredential(
            id=credential_id,
            compute_node_id=node_id,
            secret_hash=secret_hash(raw),
            scope="node.publish",
        )
        self.session.add(credential)
        node.liveness_state = NodeLiveness.STALE
        node.last_connection_error = "credential rotated; awaiting agent reconnect"
        self._audit(
            "NODE_CREDENTIAL_ROTATED",
            "node_credential",
            str(credential_id),
            {
                "node_id": str(node_id),
                "replaced_credential_id": str(current.id) if current else None,
            },
        )
        self.session.commit()
        return NodeCredentialCreated(
            node_id=str(node_id), credential_id=str(credential_id), node_credential=raw
        )

    def evaluate_liveness(self, now: datetime | None = None) -> None:
        current = now or datetime.now(UTC)
        for node in self.repository.nodes():
            if node.decommissioned_at is not None:
                if node.enabled or node.liveness_state != NodeLiveness.DECOMMISSIONED:
                    node.enabled = False
                    node.liveness_state = NodeLiveness.DECOMMISSIONED
                continue
            previous = NodeLiveness(node.liveness_state)
            if not node.enabled:
                target = NodeLiveness.DISABLED
            elif node.observation_source == ObservationSource.LOCAL_CONTROL_PLANE:
                target = previous
            elif node.last_heartbeat_at is None:
                target = NodeLiveness.OFFLINE
            else:
                age = (current - _aware(node.last_heartbeat_at)).total_seconds()
                target = (
                    NodeLiveness.OFFLINE
                    if age >= self.settings.node_offline_after_seconds
                    else (
                        NodeLiveness.STALE
                        if age >= self.settings.node_stale_after_seconds
                        else NodeLiveness.ONLINE
                    )
                )
            if target == previous:
                continue
            node.liveness_state = target
            if target == NodeLiveness.STALE:
                self._audit("NODE_BECAME_STALE", "compute_node", str(node.id), {})
            elif target == NodeLiveness.OFFLINE:
                self._audit("NODE_BECAME_OFFLINE", "compute_node", str(node.id), {})
        self.session.commit()
