from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modelforge_api.domain.external_creative_cpu import (
    CpuAllocationState,
    CpuPriority,
    CpuWorkload,
    ExternalCpuAllocationCreate,
    ExternalCpuAllocationList,
    ExternalCpuAllocationResponse,
    ExternalCpuCompletionCreate,
    ExternalCpuCompletionResponse,
    ExternalCpuPoolApproval,
    ExternalCpuPoolList,
    ExternalCpuPoolResponse,
    ExternalCpuResourceApproval,
    ExternalCpuResourceList,
    ExternalCpuResourceResponse,
)
from modelforge_api.persistence.models import (
    ComputeNode,
    ExternalCreativeCpuAllocation,
    ExternalCreativeCpuCompletion,
    ExternalCreativeCpuPool,
    ExternalCreativeCpuResource,
    HostTelemetryLatest,
    Project,
    ProjectBinding,
    ServiceClient,
)
from modelforge_api.services.audit import AuditWriter
from modelforge_api.services.serving import ServingError, ServingService

ACTIVE_RESERVATIONS = {"granted", "uncertain"}
PRIORITY = {"production": 0, "interactive": 1, "background": 2, "benchmark": 3}
CPU_RUNTIME_IDENTITY_FIELDS = frozenset({
    "runtime", "python_version", "pytorch_version", "model_id",
    "model_revision", "model_artifact_sha256", "execution_device",
})


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _digest(value: object) -> str:
    payload = value.model_dump(mode="json") if hasattr(value, "model_dump") else value
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class ExternalCreativeCpuService:
    def __init__(self, session: Session, serving: ServingService):
        self.session = session
        self.serving = serving

    def _serialize(self) -> None:
        """Take the CPU coordination lock before any other row lock in this transaction.

        Admission, queue promotion, expiry and release lock service clients, allocations,
        resources, pools and nodes in data-dependent orders (promotion re-checks the owners of
        other clients' queued rows). Without one leading lock, concurrent acquire and release
        deadlock on PostgreSQL. Locking every pool row in primary-key order first gives all
        coordinating transactions the same first lock, so they queue instead of deadlocking.
        The pool set is small and operator-managed; SQLite ignores FOR UPDATE and already
        serialises writers.
        """

        self.session.scalars(
            select(ExternalCreativeCpuPool.id)
            .order_by(ExternalCreativeCpuPool.id)
            .with_for_update()
        ).all()

    def _audit(
        self, client_or_type: ServiceClient | str, actor_id: str | None = None
    ) -> AuditWriter:
        if isinstance(client_or_type, ServiceClient):
            return AuditWriter(self.session, "service_client", str(client_or_type.id))
        return AuditWriter(self.session, client_or_type, actor_id or "unknown")

    def _project(self, client: ServiceClient) -> tuple[uuid.UUID, str]:
        fresh = self.session.get(
            ServiceClient, client.id, populate_existing=True, with_for_update=True
        )
        binding = (
            self.session.get(
                ProjectBinding,
                fresh.project_binding_id,
                populate_existing=True,
                with_for_update=True,
            )
            if fresh and fresh.project_binding_id
            else None
        )
        project = (
            self.session.get(Project, binding.project_id, populate_existing=True, with_for_update=True)
            if binding
            else None
        )
        if (
            fresh is None
            or fresh.status != "active"
            or fresh.disabled_at is not None
            or "creative.cpu.resource@1" not in fresh.allowed_capabilities
            or binding is None
            or binding.deprecated_at is not None
            or project is None
            or not project.active
        ):
            raise ServingError(
                403,
                "PROJECT_BINDING_REQUIRED",
                "CPU creative coordination requires an active project-bound client",
            )
        environment = fresh.integration_environment or "lab"
        if environment not in {"production", "lab"}:
            raise ServingError(403, "ENVIRONMENT_UNSUPPORTED", "client environment is unsupported")
        return binding.project_id, environment

    def _priority(self, client: ServiceClient, requested: str) -> None:
        binding = self.session.get(ProjectBinding, client.project_binding_id)
        allowed = max(
            PRIORITY.get(client.workload_priority, 99),
            PRIORITY.get(binding.priority, 99) if binding else 99,
        )
        if PRIORITY.get(requested, -1) < allowed:
            raise ServingError(
                403,
                "ALLOCATION_PRIORITY_FORBIDDEN",
                "requested priority exceeds client or project policy",
            )

    def _expire(self, row: ExternalCreativeCpuAllocation) -> bool:
        expiry = row.expires_at
        if row.state == "granted" and (expiry is None or _aware(expiry) <= _now()):
            now = _now()
            row.state = "uncertain"
            row.uncertain_at = now
            row.expires_at = None
            row.updated_at = now
            row.decision_code = "CPU_ALLOCATION_EXPIRED_UNCERTAIN"
            self._audit("system", "external-creative-cpu-expiry").write(
                "EXTERNAL_CREATIVE_CPU_ALLOCATION_EXPIRED",
                "external_creative_cpu_allocation",
                str(row.id),
                {
                    "state": row.state,
                    "reserved_cpu_millicores": row.requested_cpu_millicores,
                    "reserved_ram_bytes": row.requested_ram_bytes,
                },
            )
            return True
        return False

    def _expire_grants(self) -> None:
        for row in self.session.scalars(
            select(ExternalCreativeCpuAllocation)
            .where(ExternalCreativeCpuAllocation.state == "granted")
            .order_by(ExternalCreativeCpuAllocation.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ):
            self._expire(row)
        self.session.flush()

    def _node_decision(
        self,
        node: ComputeNode,
        telemetry: HostTelemetryLatest | None,
        environment: str,
        requested_ram_bytes: int,
    ) -> tuple[str | None, dict[str, object]]:
        now = _now()
        evidence: dict[str, object] = {
            "compute_node_id": str(node.id),
            "environment": environment,
            "logical_cpu_count": node.logical_cpu_count,
            "available_ram_bytes": telemetry.available_ram_bytes if telemetry else None,
            "telemetry_observed_at": (
                telemetry.observed_at.isoformat() if telemetry else None
            ),
        }
        eligible = node.production_eligible if environment == "production" else node.lab_eligible
        if not node.enabled or node.decommissioned_at is not None or not eligible:
            return "CPU_NODE_INELIGIBLE", evidence
        if node.liveness_state != "online" or node.last_heartbeat_at is None:
            return "CPU_NODE_OFFLINE", evidence
        heartbeat_cutoff = now - timedelta(seconds=self.serving.settings.node_stale_after_seconds)
        if _aware(node.last_heartbeat_at) < heartbeat_cutoff:
            return "CPU_NODE_STALE", evidence
        if telemetry is None or telemetry.received_at is None:
            return "CPU_TELEMETRY_UNAVAILABLE", evidence
        telemetry_cutoff = now - timedelta(
            seconds=self.serving.settings.scheduler_telemetry_stale_seconds
        )
        if _aware(telemetry.received_at) < telemetry_cutoff or _aware(
            telemetry.observed_at
        ) < telemetry_cutoff:
            return "CPU_TELEMETRY_STALE", evidence
        if node.logical_cpu_count is None or node.logical_cpu_count <= 0:
            return "CPU_CAPACITY_UNKNOWN", evidence
        if telemetry.available_ram_bytes is None:
            return "CPU_RAM_CAPACITY_UNKNOWN", evidence
        if telemetry.available_ram_bytes < requested_ram_bytes:
            return "CPU_RAM_PRESSURE", evidence
        return None, evidence

    def _reservation_totals(self, pool_id: uuid.UUID) -> tuple[int, int]:
        rows = self.session.scalars(
            select(ExternalCreativeCpuAllocation)
            .where(
                ExternalCreativeCpuAllocation.pool_id == pool_id,
                ExternalCreativeCpuAllocation.state.in_(ACTIVE_RESERVATIONS),
            )
            .order_by(ExternalCreativeCpuAllocation.id)
            .with_for_update()
        ).all()
        return (
            sum(item.requested_cpu_millicores for item in rows),
            sum(item.requested_ram_bytes for item in rows),
        )

    def _resource_binding(
        self, project_id: uuid.UUID, request: ExternalCpuAllocationCreate
    ) -> ExternalCreativeCpuResource:
        resource = self.session.scalar(
            select(ExternalCreativeCpuResource)
            .where(
                ExternalCreativeCpuResource.project_id == project_id,
                ExternalCreativeCpuResource.resource_ref == request.resource_ref,
                ExternalCreativeCpuResource.workload == request.workload,
                ExternalCreativeCpuResource.provider_resource_id == request.provider_resource_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if resource is None or not resource.approved:
            raise ServingError(
                403,
                "RESOURCE_NOT_APPROVED",
                "CPU resource and provider binding is not approved for this project",
            )
        return resource

    def _queue_position(self, pool_id: uuid.UUID, priority: str) -> int:
        queued = self.session.scalars(
            select(ExternalCreativeCpuAllocation).where(
                ExternalCreativeCpuAllocation.pool_id == pool_id,
                ExternalCreativeCpuAllocation.state == "queued",
            )
        ).all()
        return 1 + sum(PRIORITY.get(item.priority, 9) <= PRIORITY[priority] for item in queued)

    def acquire(
        self, request: ExternalCpuAllocationCreate, client: ServiceClient
    ) -> ExternalCpuAllocationResponse:
        self._serialize()
        self._expire_grants()
        project_id, environment = self._project(client)
        self._priority(client, request.priority)
        digest = _digest(request)
        previous = self.session.scalar(
            select(ExternalCreativeCpuAllocation).where(
                ExternalCreativeCpuAllocation.service_client_id == client.id,
                ExternalCreativeCpuAllocation.idempotency_key == request.idempotency_key,
            )
        )
        if previous is not None:
            if previous.request_sha256 != digest:
                raise ServingError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "idempotency key belongs to another CPU allocation request",
                )
            self.session.commit()
            return self._response(previous)

        self._promote_queue()
        resource = self._resource_binding(project_id, request)
        pool = self.session.get(
            ExternalCreativeCpuPool,
            resource.pool_id,
            with_for_update=True,
            populate_existing=True,
        )
        if pool is None or not pool.approved or pool.environment != environment:
            raise ServingError(403, "CPU_POOL_NOT_APPROVED", "CPU pool is not approved for client")
        if request.ttl_seconds > pool.max_ttl_seconds:
            raise ServingError(422, "CPU_TTL_EXCEEDS_POOL", "requested TTL exceeds CPU pool policy")
        if (
            request.requested_cpu_millicores > pool.allocatable_cpu_millicores
            or request.requested_ram_bytes > pool.allocatable_ram_bytes
        ):
            raise ServingError(422, "CPU_REQUEST_EXCEEDS_POOL", "request exceeds CPU pool limits")
        node = self.session.get(
            ComputeNode, pool.compute_node_id, with_for_update=True, populate_existing=True
        )
        if node is None:
            raise ServingError(409, "CPU_NODE_MISSING", "configured CPU node no longer exists")
        telemetry = self.session.scalar(
            select(HostTelemetryLatest)
            .where(HostTelemetryLatest.compute_node_id == node.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        blocked_code, evidence = self._node_decision(
            node, telemetry, environment, request.requested_ram_bytes
        )
        reserved_cpu, reserved_ram = self._reservation_totals(pool.id)
        cpu_limit = min(pool.allocatable_cpu_millicores, (node.logical_cpu_count or 0) * 1000)
        capacity_available = (
            reserved_cpu + request.requested_cpu_millicores <= cpu_limit
            and reserved_ram + request.requested_ram_bytes <= pool.allocatable_ram_bytes
        )
        if blocked_code is not None:
            state, decision_code = "blocked", blocked_code
        elif capacity_available:
            state, decision_code = "granted", "CPU_CAPACITY_GRANTED"
        else:
            state, decision_code = "queued", "CPU_CAPACITY_QUEUED"
        now = _now()
        evidence.update(
            {
                "installation_id": request.installation_id,
                "reserved_cpu_millicores_before": reserved_cpu,
                "reserved_ram_bytes_before": reserved_ram,
                "pool_cpu_millicores": pool.allocatable_cpu_millicores,
                "pool_ram_bytes": pool.allocatable_ram_bytes,
                "queue_position": self._queue_position(pool.id, request.priority)
                if state == "queued"
                else None,
            }
        )
        row = ExternalCreativeCpuAllocation(
            service_client_id=client.id,
            project_id=project_id,
            pool_id=pool.id,
            resource_id=resource.id,
            compute_node_id=node.id,
            request_id=request.request_id,
            idempotency_key=request.idempotency_key,
            request_sha256=digest,
            installation_id=request.installation_id,
            provider_execution_id=request.provider_execution_id,
            workload=request.workload,
            resource_ref=request.resource_ref,
            provider_resource_id=request.provider_resource_id,
            requested_cpu_millicores=request.requested_cpu_millicores,
            requested_ram_bytes=request.requested_ram_bytes,
            priority=request.priority,
            ttl_seconds=request.ttl_seconds,
            state=state,
            decision_code=decision_code,
            decision_evidence=evidence,
            acquired_at=now if state == "granted" else None,
            heartbeat_at=now if state == "granted" else None,
            expires_at=(now + timedelta(seconds=request.ttl_seconds))
            if state == "granted"
            else None,
        )
        self.session.add(row)
        try:
            self.session.flush()
            self._audit(client).write(
                "EXTERNAL_CREATIVE_CPU_ALLOCATION_DECIDED",
                "external_creative_cpu_allocation",
                str(row.id),
                {
                    "project_id": str(project_id),
                    "pool_id": str(pool.id),
                    "state": row.state,
                    "decision_code": row.decision_code,
                },
            )
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ServingError(
                409,
                "CPU_ALLOCATION_CONFLICT",
                "CPU allocation was concurrently created; read back by idempotency key",
            ) from exc
        self.session.refresh(row)
        return self._response(row)

    def _promote_queue(self) -> None:
        self._expire_grants()
        queued = list(
            self.session.scalars(
                select(ExternalCreativeCpuAllocation)
                .where(ExternalCreativeCpuAllocation.state == "queued")
                .order_by(
                    ExternalCreativeCpuAllocation.created_at,
                    ExternalCreativeCpuAllocation.id,
                )
                .with_for_update()
            )
        )
        queued.sort(key=lambda row: (PRIORITY.get(row.priority, 9), row.created_at, str(row.id)))
        positions: dict[uuid.UUID, int] = {}
        for row in queued:
            client = self.session.get(ServiceClient, row.service_client_id, populate_existing=True)
            try:
                project_id, environment = self._project(client) if client else (None, None)
                self._priority(client, row.priority) if client else None
            except ServingError:
                project_id, environment = None, None
            resource = self.session.get(
                ExternalCreativeCpuResource,
                row.resource_id,
                with_for_update=True,
                populate_existing=True,
            )
            pool = self.session.get(
                ExternalCreativeCpuPool,
                row.pool_id,
                with_for_update=True,
                populate_existing=True,
            )
            node = self.session.get(
                ComputeNode,
                row.compute_node_id,
                with_for_update=True,
                populate_existing=True,
            )
            if (
                client is None
                or project_id != row.project_id
                or resource is None
                or not resource.approved
                or pool is None
                or not pool.approved
                or node is None
                or environment != pool.environment
            ):
                row.state = "blocked"
                row.decision_code = "CPU_QUEUED_AUTHORITY_REVOKED"
                row.decision_evidence = {**(row.decision_evidence or {}), "queue_position": None}
                continue
            telemetry = self.session.scalar(
                select(HostTelemetryLatest)
                .where(HostTelemetryLatest.compute_node_id == node.id)
                .with_for_update()
            )
            blocked, evidence = self._node_decision(
                node, telemetry, pool.environment, row.requested_ram_bytes
            )
            if blocked is not None:
                row.state = "blocked"
                row.decision_code = blocked
                row.decision_evidence = {
                    **(row.decision_evidence or {}),
                    **evidence,
                    "queue_position": None,
                }
                continue
            reserved_cpu, reserved_ram = self._reservation_totals(pool.id)
            cpu_limit = min(pool.allocatable_cpu_millicores, (node.logical_cpu_count or 0) * 1000)
            if (
                reserved_cpu + row.requested_cpu_millicores > cpu_limit
                or reserved_ram + row.requested_ram_bytes > pool.allocatable_ram_bytes
            ):
                position = positions.get(pool.id, 0) + 1
                positions[pool.id] = position
                row.decision_evidence = {
                    **(row.decision_evidence or {}),
                    "queue_position": position,
                }
                continue
            now = _now()
            row.state = "granted"
            row.decision_code = "CPU_CAPACITY_GRANTED_FROM_QUEUE"
            row.acquired_at = now
            row.heartbeat_at = now
            row.expires_at = now + timedelta(seconds=row.ttl_seconds)
            row.updated_at = now
            row.decision_evidence = {
                **(row.decision_evidence or {}),
                **evidence,
                "queue_position": None,
                "promoted_at": now.isoformat(),
            }
        self.session.flush()

    def _owned_allocation(
        self,
        allocation_id: uuid.UUID,
        client: ServiceClient,
        request_id: str | None = None,
    ) -> ExternalCreativeCpuAllocation:
        self._serialize()
        self._project(client)
        row = self.session.get(
            ExternalCreativeCpuAllocation,
            allocation_id,
            with_for_update=True,
            populate_existing=True,
        )
        if (
            row is None
            or row.service_client_id != client.id
            or (request_id is not None and row.request_id != request_id)
        ):
            raise ServingError(404, "CPU_ALLOCATION_NOT_FOUND", "CPU allocation was not found")
        return row

    def get(
        self, allocation_id: uuid.UUID, client: ServiceClient
    ) -> ExternalCpuAllocationResponse:
        row = self._owned_allocation(allocation_id, client)
        self._expire(row)
        self._promote_queue()
        self.session.commit()
        self.session.refresh(row)
        return self._response(row)

    def get_by_idempotency_key(
        self, idempotency_key: str, client: ServiceClient
    ) -> ExternalCpuAllocationResponse:
        self._serialize()
        self._project(client)
        self._expire_grants()
        self._promote_queue()
        row = self.session.scalar(
            select(ExternalCreativeCpuAllocation).where(
                ExternalCreativeCpuAllocation.service_client_id == client.id,
                ExternalCreativeCpuAllocation.idempotency_key == idempotency_key,
            )
        )
        if row is None:
            raise ServingError(404, "CPU_ALLOCATION_NOT_FOUND", "CPU allocation was not found")
        self.session.commit()
        return self._response(row)

    def heartbeat(
        self, allocation_id: uuid.UUID, request_id: str, client: ServiceClient
    ) -> ExternalCpuAllocationResponse:
        row = self._owned_allocation(allocation_id, client, request_id)
        if self._expire(row):
            self.session.commit()
            raise ServingError(
                409,
                "CPU_ALLOCATION_EXPIRED",
                "expired CPU allocation retains an uncertain reservation",
            )
        if row.state != "granted":
            raise ServingError(
                409, "CPU_ALLOCATION_NOT_ACTIVE", "only granted CPU allocations can be renewed"
            )
        now = _now()
        row.heartbeat_at = now
        row.expires_at = now + timedelta(seconds=row.ttl_seconds)
        row.updated_at = now
        self._write_action_audit(client, row, "HEARTBEAT")
        self.session.commit()
        self.session.refresh(row)
        return self._response(row)

    def mark_uncertain(
        self, allocation_id: uuid.UUID, request_id: str, client: ServiceClient
    ) -> ExternalCpuAllocationResponse:
        row = self._owned_allocation(allocation_id, client, request_id)
        if row.state not in {"granted", "uncertain"}:
            raise ServingError(
                409,
                "CPU_ALLOCATION_NOT_ACTIVE",
                "only granted or already uncertain allocations can be marked uncertain",
            )
        if row.state == "granted":
            now = _now()
            row.state = "uncertain"
            row.uncertain_at = now
            row.expires_at = None
            row.updated_at = now
            row.decision_code = "CPU_ALLOCATION_MARKED_UNCERTAIN"
        self._write_action_audit(client, row, "UNCERTAIN")
        self.session.commit()
        self.session.refresh(row)
        return self._response(row)

    def release(
        self, allocation_id: uuid.UUID, request_id: str, client: ServiceClient
    ) -> ExternalCpuAllocationResponse:
        row = self._owned_allocation(allocation_id, client, request_id)
        if row.state != "released":
            now = _now()
            row.state = "released"
            row.released_at = now
            row.expires_at = None
            row.updated_at = now
            row.decision_code = "CPU_ALLOCATION_RELEASED"
        self._write_action_audit(client, row, "RELEASE")
        self.session.flush()
        self._promote_queue()
        self.session.commit()
        self.session.refresh(row)
        return self._response(row)

    def _write_action_audit(
        self, client: ServiceClient, row: ExternalCreativeCpuAllocation, action: str
    ) -> None:
        self._audit(client).write(
            f"EXTERNAL_CREATIVE_CPU_ALLOCATION_{action}",
            "external_creative_cpu_allocation",
            str(row.id),
            {"state": row.state, "provider_execution_id": row.provider_execution_id},
        )

    def complete(
        self,
        allocation_id: uuid.UUID,
        body: ExternalCpuCompletionCreate,
        client: ServiceClient,
    ) -> ExternalCpuCompletionResponse:
        row = self._owned_allocation(allocation_id, client)
        if body.provider_execution_id != row.provider_execution_id:
            raise ServingError(
                409,
                "CPU_EXECUTION_MISMATCH",
                "completion evidence does not match the reserved execution identity",
            )
        if (body.tool == "deepfilternet") != (row.provider_resource_id == "deepfilternet3"):
            raise ServingError(
                409,
                "CPU_COMPLETION_TOOL_MISMATCH",
                "completion tool does not match the approved provider resource identity",
            )
        if row.state not in {"granted", "uncertain"}:
            raise ServingError(
                409,
                "CPU_COMPLETION_GRANT_REQUIRED",
                "completion evidence requires a granted or uncertain allocation",
            )
        evidence_payload = body.model_dump(mode="json")
        if body.tool != "deepfilternet":
            evidence_payload = {
                key: value for key, value in evidence_payload.items()
                if key not in CPU_RUNTIME_IDENTITY_FIELDS
            }
        evidence_sha256 = _digest(evidence_payload)
        existing = self.session.scalar(
            select(ExternalCreativeCpuCompletion).where(
                ExternalCreativeCpuCompletion.allocation_id == row.id
            )
        )
        if existing is not None:
            if existing.evidence_sha256 != evidence_sha256:
                raise ServingError(
                    409,
                    "CPU_COMPLETION_CONFLICT",
                    "allocation already has different completion evidence",
                )
            return self._completion_response(existing)
        persisted_evidence = body.model_dump()
        for field in ("started_at", "completed_at"):
            persisted_evidence[field] = _aware(persisted_evidence[field])
        completion = ExternalCreativeCpuCompletion(
            allocation_id=row.id,
            evidence_sha256=evidence_sha256,
            created_at=_now(),
            **persisted_evidence,
        )
        self.session.add(completion)
        try:
            self.session.flush()
            self._audit(client).write(
                "EXTERNAL_CREATIVE_CPU_COMPLETION_ATTESTED",
                "external_creative_cpu_completion",
                str(completion.id),
                {
                    "allocation_id": str(row.id),
                    "provider_execution_id": body.provider_execution_id,
                    "tool": body.tool,
                    "outcome": body.outcome,
                },
            )
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ServingError(
                409,
                "CPU_COMPLETION_CONFLICT",
                "completion evidence was concurrently recorded; read back the allocation",
            ) from exc
        self.session.refresh(completion)
        return self._completion_response(completion)

    def _completion_response(
        self, row: ExternalCreativeCpuCompletion
    ) -> ExternalCpuCompletionResponse:
        values = {
            field: getattr(row, field)
            for field in ExternalCpuCompletionResponse.model_fields
            if field not in {"completion_id", "allocation_id"}
        }
        for field in ("started_at", "completed_at", "created_at"):
            values[field] = _aware(values[field])
        return ExternalCpuCompletionResponse(
            completion_id=row.id,
            allocation_id=row.allocation_id,
            **values,
        )

    def get_completion(
        self, allocation_id: uuid.UUID, client: ServiceClient
    ) -> ExternalCpuCompletionResponse:
        row = self._owned_allocation(allocation_id, client)
        completion = self.session.scalar(select(ExternalCreativeCpuCompletion).where(
            ExternalCreativeCpuCompletion.allocation_id == row.id,
        ))
        if completion is None:
            raise ServingError(404, "CPU_COMPLETION_NOT_FOUND", "completion evidence was not found")
        return self._completion_response(completion)

    def _response(self, row: ExternalCreativeCpuAllocation) -> ExternalCpuAllocationResponse:
        return ExternalCpuAllocationResponse(
            allocation_id=row.id,
            project_id=row.project_id,
            pool_id=row.pool_id,
            resource_id=row.resource_id,
            compute_node_id=row.compute_node_id,
            request_id=row.request_id,
            idempotency_key=row.idempotency_key,
            installation_id=row.installation_id,
            provider_execution_id=row.provider_execution_id,
            workload=cast(CpuWorkload, row.workload),
            resource_ref=row.resource_ref,
            provider_resource_id=row.provider_resource_id,
            requested_cpu_millicores=row.requested_cpu_millicores,
            requested_ram_bytes=row.requested_ram_bytes,
            priority=cast(CpuPriority, row.priority),
            ttl_seconds=row.ttl_seconds,
            state=cast(CpuAllocationState, row.state),
            decision_code=row.decision_code,
            decision_evidence=row.decision_evidence or {},
            acquired_at=_aware(row.acquired_at) if row.acquired_at is not None else None,
            heartbeat_at=_aware(row.heartbeat_at) if row.heartbeat_at is not None else None,
            expires_at=_aware(row.expires_at) if row.expires_at is not None else None,
            uncertain_at=_aware(row.uncertain_at) if row.uncertain_at is not None else None,
            released_at=_aware(row.released_at) if row.released_at is not None else None,
            queue_position=(row.decision_evidence or {}).get("queue_position"),
        )

    def upsert_pool(
        self, body: ExternalCpuPoolApproval, actor_id: str
    ) -> ExternalCpuPoolResponse:
        self._serialize()
        node = self.session.get(ComputeNode, body.compute_node_id)
        if node is None:
            raise ServingError(404, "CPU_NODE_NOT_FOUND", "compute node was not found")
        if (
            node.logical_cpu_count is not None
            and body.allocatable_cpu_millicores > node.logical_cpu_count * 1000
        ):
            raise ServingError(
                422, "CPU_POOL_EXCEEDS_NODE", "CPU pool exceeds known logical CPU capacity"
            )
        if (
            node.total_ram_bytes is not None
            and body.allocatable_ram_bytes > node.total_ram_bytes
        ):
            raise ServingError(
                422, "CPU_POOL_EXCEEDS_NODE", "CPU pool exceeds known RAM capacity"
            )
        row = self.session.scalar(
            select(ExternalCreativeCpuPool)
            .where(
                ExternalCreativeCpuPool.compute_node_id == body.compute_node_id,
                ExternalCreativeCpuPool.environment == body.environment,
            )
            .with_for_update()
        )
        now = _now()
        if row is None:
            row = ExternalCreativeCpuPool(**body.model_dump(), updated_at=now)
            self.session.add(row)
        else:
            for field, value in body.model_dump().items():
                setattr(row, field, value)
            row.updated_at = now
        self.session.flush()
        self._audit("operator", actor_id).write(
            "EXTERNAL_CREATIVE_CPU_POOL_CONFIGURED",
            "external_creative_cpu_pool",
            str(row.id),
            {"compute_node_id": str(row.compute_node_id), "approved": row.approved},
        )
        self.session.commit()
        self.session.refresh(row)
        return self._pool_response(row)

    def upsert_resource(
        self, body: ExternalCpuResourceApproval, actor_id: str
    ) -> ExternalCpuResourceResponse:
        self._serialize()
        pool = self.session.get(ExternalCreativeCpuPool, body.pool_id)
        project = self.session.get(Project, body.project_id)
        if pool is None or project is None:
            raise ServingError(404, "CPU_BINDING_TARGET_NOT_FOUND", "pool or project was not found")
        row = self.session.scalar(
            select(ExternalCreativeCpuResource)
            .where(
                ExternalCreativeCpuResource.project_id == body.project_id,
                ExternalCreativeCpuResource.resource_ref == body.resource_ref,
                ExternalCreativeCpuResource.workload == body.workload,
                ExternalCreativeCpuResource.provider_resource_id == body.provider_resource_id,
            )
            .with_for_update()
        )
        now = _now()
        if row is None:
            row = ExternalCreativeCpuResource(**body.model_dump(), updated_at=now)
            self.session.add(row)
        else:
            for field, value in body.model_dump().items():
                setattr(row, field, value)
            row.updated_at = now
        self.session.flush()
        self._audit("operator", actor_id).write(
            "EXTERNAL_CREATIVE_CPU_RESOURCE_CONFIGURED",
            "external_creative_cpu_resource",
            str(row.id),
            {"project_id": str(row.project_id), "pool_id": str(row.pool_id)},
        )
        self.session.commit()
        self.session.refresh(row)
        return self._resource_response(row)

    def _pool_response(self, row: ExternalCreativeCpuPool) -> ExternalCpuPoolResponse:
        return ExternalCpuPoolResponse(
            pool_id=row.id,
            **{
                field: getattr(row, field)
                for field in ExternalCpuPoolResponse.model_fields
                if field != "pool_id"
            },
        )

    def _resource_response(
        self, row: ExternalCreativeCpuResource
    ) -> ExternalCpuResourceResponse:
        return ExternalCpuResourceResponse(
            resource_id=row.id,
            **{
                field: getattr(row, field)
                for field in ExternalCpuResourceResponse.model_fields
                if field != "resource_id"
            },
        )

    def list_pools(self, limit: int, offset: int) -> ExternalCpuPoolList:
        total = self.session.scalar(select(func.count()).select_from(ExternalCreativeCpuPool)) or 0
        rows = self.session.scalars(
            select(ExternalCreativeCpuPool)
            .order_by(ExternalCreativeCpuPool.updated_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return ExternalCpuPoolList(items=[self._pool_response(row) for row in rows], total=total)

    def list_resources(
        self, project_id: uuid.UUID | None, limit: int, offset: int
    ) -> ExternalCpuResourceList:
        count_query = select(func.count()).select_from(ExternalCreativeCpuResource)
        rows_query = select(ExternalCreativeCpuResource)
        if project_id is not None:
            condition = ExternalCreativeCpuResource.project_id == project_id
            count_query = count_query.where(condition)
            rows_query = rows_query.where(condition)
        total = (
            self.session.scalar(count_query)
            or 0
        )
        rows = self.session.scalars(
            rows_query.order_by(ExternalCreativeCpuResource.updated_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return ExternalCpuResourceList(
            items=[self._resource_response(row) for row in rows], total=total
        )

    def list_allocations(
        self, state: str | None, limit: int, offset: int
    ) -> ExternalCpuAllocationList:
        count_query = select(func.count()).select_from(ExternalCreativeCpuAllocation)
        rows_query = select(ExternalCreativeCpuAllocation)
        if state is not None:
            condition = ExternalCreativeCpuAllocation.state == state
            count_query = count_query.where(condition)
            rows_query = rows_query.where(condition)
        total = (
            self.session.scalar(count_query)
            or 0
        )
        rows = self.session.scalars(
            rows_query.order_by(ExternalCreativeCpuAllocation.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return ExternalCpuAllocationList(items=[self._response(row) for row in rows], total=total)

    def reconcile(
        self, allocation_id: uuid.UUID, action: str, reason: str, actor_id: str
    ) -> ExternalCpuAllocationResponse:
        self._serialize()
        row = self.session.get(
            ExternalCreativeCpuAllocation,
            allocation_id,
            with_for_update=True,
            populate_existing=True,
        )
        if row is None:
            raise ServingError(404, "CPU_ALLOCATION_NOT_FOUND", "CPU allocation was not found")
        self._expire(row)
        if row.state != "uncertain":
            raise ServingError(
                409,
                "CPU_ALLOCATION_NOT_UNCERTAIN",
                "only uncertain CPU allocations can be reconciled",
            )
        if action == "confirm_released":
            now = _now()
            row.state = "released"
            row.released_at = now
            row.updated_at = now
            row.decision_code = "CPU_ALLOCATION_OPERATOR_RELEASED"
            self.session.flush()
            self._promote_queue()
        self._audit("operator", actor_id).write(
            "EXTERNAL_CREATIVE_CPU_ALLOCATION_RECONCILED",
            "external_creative_cpu_allocation",
            str(row.id),
            {"action": action, "reason": reason},
        )
        self.session.commit()
        self.session.refresh(row)
        return self._response(row)
