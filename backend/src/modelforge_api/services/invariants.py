"""M16 executable platform invariants.

An invariant is a property that must hold no matter what fault was injected. Writing them down in
prose is not enough for a release gate: each one here is a query the platform can run against its
own authoritative state, before a chaos scenario, after it, and after recovery.

These checks are read-only. They never mutate state, never call an external system, and never
depend on the observability database being healthy, so they stay usable exactly when monitoring is
the thing that failed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from modelforge_api.persistence.models import (
    Accelerator,
    AcceleratorTelemetryLatest,
    ArtifactJob,
    ArtifactLocation,
    AuditChainHead,
    AuditEvent,
    BackupSet,
    CapabilityContract,
    CapabilityDeployment,
    ComputeNode,
    Deployment,
    EmbeddingSpace,
    GatewayRequest,
    GpuLease,
    HostTelemetryLatest,
    LifecycleOperation,
    MigrationCutoverOperation,
    ModelArtifact,
    NodeCredential,
    ResidencyAllocation,
    RestoreOperation,
    RestorePlan,
    RuntimeProbe,
    SchedulerAcceleratorState,
    ServiceClient,
    ServiceCredential,
    ServingGpuLease,
    ServingJob,
    StorageRoot,
    StorageVolumeState,
)
from modelforge_api.services.audit import audit_chain_violations

# Lease and residency states that claim a live GPU reservation right now.
ACTIVE_LEASE_STATES = ("pending", "granted", "active", "held")
ACTIVE_RESIDENCY_STATES = ("loading", "resident", "unloading")
TERMINAL_LIFECYCLE_STAGES = ("COMMITTED", "ROLLED_BACK", "FAILED")
TERMINAL_CUTOVER_STAGES = ("COMMITTED", "ROLLED_BACK", "FAILED")


class InvariantSeverity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"


class InvariantStatus(StrEnum):
    HOLDS = "HOLDS"
    VIOLATED = "VIOLATED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class InvariantResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    name: str
    severity: InvariantSeverity
    status: InvariantStatus
    observed: int
    detail: str
    violations: list[str] = Field(default_factory=list)


class InvariantReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observed_at: datetime
    checked: int
    holding: int
    violated: int
    results: list[InvariantResult]

    @property
    def ok(self) -> bool:
        return self.violated == 0


def _result(
    key: str,
    name: str,
    severity: InvariantSeverity,
    violations: list[str],
    holds_detail: str,
    violated_detail: str,
) -> InvariantResult:
    if violations:
        return InvariantResult(
            key=key,
            name=name,
            severity=severity,
            status=InvariantStatus.VIOLATED,
            observed=len(violations),
            detail=violated_detail,
            violations=violations[:25],
        )
    return InvariantResult(
        key=key,
        name=name,
        severity=severity,
        status=InvariantStatus.HOLDS,
        observed=0,
        detail=holds_detail,
    )


def _no_duplicate_production_stable(session: Session) -> InvariantResult:
    rows = session.execute(
        select(CapabilityDeployment.capability_contract_id, func.count())
        .where(
            CapabilityDeployment.production.is_(True),
            CapabilityDeployment.status == "stable",
        )
        .group_by(CapabilityDeployment.capability_contract_id)
        .having(func.count() > 1)
    ).all()
    return _result(
        "single_production_stable",
        "At most one stable production deployment per capability contract",
        InvariantSeverity.CRITICAL,
        [
            f"contract {contract} has {count} stable production deployments"
            for contract, count in rows
        ],
        "every capability contract has at most one stable production deployment",
        "a capability contract has more than one stable production deployment",
    )


def _no_duplicate_node_identity(session: Session) -> InvariantResult:
    rows = session.execute(
        select(ComputeNode.key, func.count())
        .where(ComputeNode.enabled.is_(True))
        .group_by(ComputeNode.key)
        .having(func.count() > 1)
    ).all()
    hardware = session.execute(
        select(ComputeNode.hardware_fingerprint, func.count())
        .where(
            ComputeNode.enabled.is_(True),
            ComputeNode.hardware_fingerprint.is_not(None),
        )
        .group_by(ComputeNode.hardware_fingerprint)
        .having(func.count() > 1)
    ).all()
    violations = [f"identity key {key} is claimed by {count} enabled nodes" for key, count in rows]
    violations += [
        f"hardware fingerprint {fingerprint} is claimed by {count} enabled nodes"
        for fingerprint, count in hardware
    ]
    return _result(
        "single_node_identity",
        "No two enabled nodes claim the same identity or hardware",
        InvariantSeverity.CRITICAL,
        violations,
        "every enabled node holds a distinct identity and hardware fingerprint",
        "more than one enabled node claims the same hardware",
    )


def _single_active_node_credential(session: Session) -> InvariantResult:
    rows = session.execute(
        select(NodeCredential.compute_node_id, func.count())
        .where(NodeCredential.revoked_at.is_(None))
        .group_by(NodeCredential.compute_node_id)
        .having(func.count() > 1)
    ).all()
    return _result(
        "single_active_node_credential",
        "A node has at most one unrevoked credential",
        InvariantSeverity.CRITICAL,
        [f"node {node} has {count} active credentials" for node, count in rows],
        "no node holds more than one active credential",
        "a node holds more than one active credential",
    )


def _no_stale_gpu_lease(session: Session, now: datetime | None = None) -> InvariantResult:
    moment = now or datetime.now(UTC)
    rows = session.scalars(
        select(ServingGpuLease).where(
            ServingGpuLease.state.in_(ACTIVE_LEASE_STATES),
            ServingGpuLease.released_at.is_(None),
            ServingGpuLease.expires_at.is_not(None),
        )
    )
    violations = []
    for lease in rows:
        expires = lease.expires_at
        if expires is None:
            continue
        aware = expires if expires.tzinfo else expires.replace(tzinfo=UTC)
        if aware < moment:
            violations.append(
                f"lease {lease.id} is {lease.state} but expired at {aware.isoformat()}"
            )
    return _result(
        "no_stale_gpu_lease",
        "No expired GPU lease is still presented as active",
        InvariantSeverity.CRITICAL,
        violations,
        "every active GPU lease is within its expiry",
        "an expired GPU lease is still held as current truth",
    )


def _no_mixed_embedding_space(session: Session) -> InvariantResult:
    rows = session.execute(
        select(
            EmbeddingSpace.capability_contract_id,
            func.count(func.distinct(EmbeddingSpace.identity_digest)),
        ).group_by(EmbeddingSpace.capability_contract_id)
    ).all()
    deployments = session.execute(
        select(
            CapabilityDeployment.capability_contract_id,
            func.count(func.distinct(CapabilityDeployment.embedding_space_id)),
        )
        .where(
            CapabilityDeployment.production.is_(True),
            CapabilityDeployment.status == "stable",
            CapabilityDeployment.embedding_space_id.is_not(None),
        )
        .group_by(CapabilityDeployment.capability_contract_id)
        .having(func.count(func.distinct(CapabilityDeployment.embedding_space_id)) > 1)
    ).all()
    violations = [
        f"contract {contract} serves {count} embedding spaces from stable production"
        for contract, count in deployments
    ]
    detail = (
        f"{len(rows)} contracts carry embedding-space identities; stable production serves one each"
    )
    return _result(
        "no_mixed_embedding_space",
        "Stable production never serves two embedding spaces for one contract",
        InvariantSeverity.CRITICAL,
        violations,
        detail,
        "stable production serves more than one embedding space for a capability contract",
    )


def _no_lifecycle_commit_without_evidence(session: Session) -> InvariantResult:
    rows = session.scalars(
        select(LifecycleOperation).where(LifecycleOperation.stage == "COMMITTED")
    )
    violations = []
    for operation in rows:
        plan = operation.promotion_plan_id
        if plan is None:
            violations.append(f"operation {operation.id} committed without a promotion plan")
            continue
        if not operation.approver or not operation.executor:
            violations.append(
                f"operation {operation.id} committed without recorded approver and executor"
            )
    return _result(
        "lifecycle_commit_has_evidence",
        "No lifecycle operation commits without its plan, approver and executor",
        InvariantSeverity.CRITICAL,
        violations,
        "every committed lifecycle operation carries its approval evidence",
        "a lifecycle operation committed without approval evidence",
    )


def _no_cutover_commit_without_validation(session: Session) -> InvariantResult:
    rows = session.scalars(
        select(MigrationCutoverOperation).where(MigrationCutoverOperation.stage == "COMMITTED")
    )
    violations = [
        f"cutover {item.id} committed without an external state fingerprint"
        for item in rows
        if not item.external_state_fingerprint
    ]
    return _result(
        "cutover_commit_has_validation",
        "No migration cutover commits without an external-state fingerprint",
        InvariantSeverity.CRITICAL,
        violations,
        "every committed cutover records the external state it observed",
        "a cutover committed without observing external truth",
    )


def _no_restore_from_unverified_backup(session: Session) -> InvariantResult:
    rows = session.execute(
        select(RestoreOperation.id, BackupSet.backup_id, BackupSet.state)
        .join(BackupSet, BackupSet.id == RestoreOperation.backup_set_id)
        .where(RestoreOperation.state != "PLANNED")
    ).all()
    violations = [
        f"restore {operation} ran against backup {backup} in state {state}"
        for operation, backup, state in rows
        if state not in ("VERIFIED", "EXPIRED")
    ]
    plans = session.execute(
        select(RestorePlan.id, BackupSet.backup_id, BackupSet.state).join(
            BackupSet, BackupSet.id == RestorePlan.backup_set_id
        )
    ).all()
    violations += [
        f"restore plan {plan} targets backup {backup} that was never verified"
        for plan, backup, state in plans
        if state in ("PLANNED", "CREATING", "CREATED", "FAILED")
    ]
    return _result(
        "restore_requires_verified_backup",
        "No restore is planned or executed from an unverified backup",
        InvariantSeverity.CRITICAL,
        violations,
        "every restore plan and operation references a verified backup",
        "a restore referenced a backup that was never verified",
    )


def _revoked_credentials_stay_revoked(session: Session) -> InvariantResult:
    violations: list[str] = []
    for label, revoked_rows in (
        (
            "node",
            session.scalars(
                select(NodeCredential).where(NodeCredential.revoked_at.is_not(None))
            ).all(),
        ),
        (
            "service",
            session.scalars(
                select(ServiceCredential).where(ServiceCredential.revoked_at.is_not(None))
            ).all(),
        ),
    ):
        for credential in revoked_rows:
            used = credential.last_used_at
            revoked = credential.revoked_at
            if used is None or revoked is None:
                continue
            used_aware = used if used.tzinfo else used.replace(tzinfo=UTC)
            revoked_aware = revoked if revoked.tzinfo else revoked.replace(tzinfo=UTC)
            if used_aware > revoked_aware:
                violations.append(
                    f"{label} credential {credential.id} was used after it was revoked"
                )
    return _result(
        "revoked_credentials_stay_revoked",
        "No revoked credential is ever accepted again",
        InvariantSeverity.CRITICAL,
        violations,
        "no revoked node or service credential records a later successful use",
        "a revoked credential was accepted after revocation",
    )


def _capability_clients_are_not_operators(session: Session) -> InvariantResult:
    """A gateway client may only name capabilities; operator and node scopes are a different plane."""

    violations: list[str] = []
    for client in session.scalars(select(ServiceClient)):
        allowed = client.allowed_capabilities
        capabilities = allowed if isinstance(allowed, list) else []
        forbidden = [
            capability
            for capability in capabilities
            if isinstance(capability, str)
            and (
                capability.startswith(("admin", "operator", "node."))
                or capability in {"recovery", "lifecycle", "migration"}
            )
        ]
        if forbidden:
            violations.append(
                f"service client {client.id} claims non-capability scopes {forbidden}"
            )
    return _result(
        "capability_clients_are_not_operators",
        "No capability client holds operator or node scopes",
        InvariantSeverity.CRITICAL,
        violations,
        "every service client is scoped to capabilities only",
        "a capability client carries operator or node scopes",
    )


def _no_unsafe_artifact_promoted(session: Session) -> InvariantResult:
    rows = session.execute(
        select(ModelArtifact.id, ModelArtifact.filename, ModelArtifact.security_status)
        .join(ArtifactLocation, ArtifactLocation.artifact_id == ModelArtifact.id)
        .where(
            ArtifactLocation.status == "verified",
            ModelArtifact.security_status.in_(("blocked", "quarantined", "unverified")),
        )
        .distinct()
    ).all()
    return _result(
        "no_unsafe_artifact_promoted",
        "No artifact is promoted to a verified location while its security status is unsafe",
        InvariantSeverity.CRITICAL,
        [
            f"artifact {artifact} ({filename}) is verified on disk but {status}"
            for artifact, filename, status in rows
        ],
        "every verified artifact location holds an artifact that passed its security checks",
        "an unsafe artifact occupies a verified location",
    )


def _no_orphan_serving_work(session: Session, now: datetime | None = None) -> InvariantResult:
    moment = now or datetime.now(UTC)
    jobs = session.scalars(
        select(ServingJob).where(ServingJob.status.in_(("queued", "leased", "running")))
    )
    violations = []
    for job in jobs:
        expires = job.lease_expires_at
        if expires is None:
            continue
        aware = expires if expires.tzinfo else expires.replace(tzinfo=UTC)
        if aware < moment:
            violations.append(
                f"serving job {job.id} is {job.status} with a lease expired at {aware.isoformat()}"
            )
    residency = session.scalars(
        select(ResidencyAllocation).where(ResidencyAllocation.state.in_(ACTIVE_RESIDENCY_STATES))
    )
    for allocation in residency:
        node = session.get(ComputeNode, allocation.compute_node_id)
        if node is not None and not node.enabled:
            violations.append(
                f"residency {allocation.id} is {allocation.state} on disabled node {node.id}"
            )
    return _result(
        "no_orphan_serving_work",
        "No queued or leased serving work survives its lease, and no residency sits on a disabled node",
        InvariantSeverity.CRITICAL,
        violations,
        "no orphaned serving job or residency allocation exists",
        "orphaned serving work survived recovery",
    )


def _no_hidden_auto_promotion(session: Session) -> InvariantResult:
    rows = session.scalars(
        select(CapabilityDeployment).where(
            CapabilityDeployment.production.is_(True),
            CapabilityDeployment.status.in_(("stable", "draining")),
        )
    )
    violations = [
        f"production deployment {item.id} has no recorded production approval"
        for item in rows
        if item.production_approval_id is None
    ]
    return _result(
        "no_hidden_auto_promotion",
        "Every production deployment carries an explicit production approval",
        InvariantSeverity.CRITICAL,
        violations,
        "every production deployment references its production approval",
        "a production deployment exists without an approval",
    )


def _audit_chain_is_intact(session: Session) -> InvariantResult:
    events = list(
        session.scalars(select(AuditEvent).order_by(AuditEvent.sequence, AuditEvent.id))
    )
    checkpoint = session.get(AuditChainHead, 1)
    violations = audit_chain_violations(events, checkpoint)
    return _result(
        "audit_chain_intact",
        "The audit trail has a strict sequence and canonical content-hash chain",
        InvariantSeverity.CRITICAL,
        violations,
        f"{len(events)} audit events form one contiguous, content-verified chain",
        "the audit trail contains a gap, fork, invalid link or content-hash mismatch",
    )


def _decommissioned_nodes_are_terminal(session: Session) -> InvariantResult:
    violations: list[str] = []
    nodes = list(
        session.scalars(select(ComputeNode).where(ComputeNode.decommissioned_at.is_not(None)))
    )
    for node in nodes:
        if (
            node.enabled
            or node.status != "decommissioned"
            or node.liveness_state != "decommissioned"
        ):
            violations.append(
                f"node {node.id} is decommissioned but enabled={node.enabled}, "
                f"status={node.status} and liveness={node.liveness_state}"
            )
        if node.production_eligible or node.lab_eligible or node.benchmark_eligible:
            violations.append(f"node {node.id} is decommissioned but retains scheduler eligibility")
        if node.inventory or node.agent_capabilities:
            violations.append(f"node {node.id} is decommissioned but retains current inventory")
        active_credentials = (
            session.scalar(
                select(func.count())
                .select_from(NodeCredential)
                .where(
                    NodeCredential.compute_node_id == node.id,
                    NodeCredential.revoked_at.is_(None),
                )
            )
            or 0
        )
        if active_credentials:
            violations.append(f"node {node.id} retains {active_credentials} active credentials")
        for model, status_column, terminal in (
            (ArtifactJob, ArtifactJob.status, ("completed", "failed", "cancelled")),
            (RuntimeProbe, RuntimeProbe.status, ("completed", "failed", "cancelled")),
            (ServingJob, ServingJob.status, ("completed", "failed", "cancelled")),
        ):
            active = (
                session.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(
                        model.compute_node_id == node.id,
                        status_column.not_in(terminal),
                    )
                )
                or 0
            )
            if active:
                violations.append(f"node {node.id} retains {active} active {model.__tablename__}")
        residency = (
            session.scalar(
                select(func.count())
                .select_from(ResidencyAllocation)
                .where(ResidencyAllocation.compute_node_id == node.id)
            )
            or 0
        )
        if residency:
            violations.append(f"node {node.id} retains {residency} active residencies")
        accelerator_ids = list(
            session.scalars(select(Accelerator.id).where(Accelerator.compute_node_id == node.id))
        )
        if accelerator_ids:
            active_serving_leases = (
                session.scalar(
                    select(func.count())
                    .select_from(ServingGpuLease)
                    .where(
                        ServingGpuLease.accelerator_id.in_(accelerator_ids),
                        ServingGpuLease.state.not_in(
                            ("released", "expired", "failed", "cancelled")
                        ),
                    )
                )
                or 0
            )
            active_legacy_leases = (
                session.scalar(
                    select(func.count())
                    .select_from(GpuLease)
                    .where(
                        GpuLease.accelerator_id.in_(accelerator_ids),
                        GpuLease.state.not_in(("released", "expired", "failed", "cancelled")),
                    )
                )
                or 0
            )
            current_accelerator_state = sum(
                int(
                    session.scalar(
                        select(func.count()).select_from(model).where(column.in_(accelerator_ids))
                    )
                    or 0
                )
                for model, column in (
                    (AcceleratorTelemetryLatest, AcceleratorTelemetryLatest.accelerator_id),
                    (SchedulerAcceleratorState, SchedulerAcceleratorState.accelerator_id),
                )
            )
            if active_serving_leases + active_legacy_leases:
                violations.append(
                    f"node {node.id} retains {active_serving_leases + active_legacy_leases} "
                    "active GPU leases"
                )
            if current_accelerator_state:
                violations.append(
                    f"node {node.id} retains {current_accelerator_state} current accelerator rows"
                )
            active_accelerators = (
                session.scalar(
                    select(func.count())
                    .select_from(Accelerator)
                    .where(
                        Accelerator.id.in_(accelerator_ids),
                        Accelerator.status != "decommissioned",
                    )
                )
                or 0
            )
            if active_accelerators:
                violations.append(
                    f"node {node.id} retains {active_accelerators} non-decommissioned accelerators"
                )
        active_deployments = sum(
            int(
                session.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(
                        model.compute_node_id == node.id,
                        status.not_in(("retired", "deprecated", "failed", "archived")),
                    )
                )
                or 0
            )
            for model, status in (
                (CapabilityDeployment, CapabilityDeployment.status),
                (Deployment, Deployment.status),
            )
        )
        active_gateway_requests = (
            session.scalar(
                select(func.count())
                .select_from(GatewayRequest)
                .where(
                    GatewayRequest.compute_node_id == node.id,
                    GatewayRequest.status.in_(("queued", "running")),
                )
            )
            or 0
        )
        if active_deployments or active_gateway_requests:
            violations.append(
                f"node {node.id} retains {active_deployments} active deployments and "
                f"{active_gateway_requests} gateway requests"
            )
        unsafe_roots = (
            session.scalar(
                select(func.count())
                .select_from(StorageRoot)
                .where(
                    StorageRoot.compute_node_id == node.id,
                    (StorageRoot.writable.is_(True) | (StorageRoot.status != "unavailable")),
                )
            )
            or 0
        )
        if unsafe_roots:
            violations.append(f"node {node.id} retains {unsafe_roots} writable storage roots")
        current_node_state = sum(
            int(
                session.scalar(select(func.count()).select_from(model).where(column == node.id))
                or 0
            )
            for model, column in (
                (HostTelemetryLatest, HostTelemetryLatest.compute_node_id),
                (StorageVolumeState, StorageVolumeState.compute_node_id),
            )
        )
        if current_node_state:
            violations.append(f"node {node.id} retains {current_node_state} current telemetry rows")
    return _result(
        "decommissioned_nodes_are_terminal",
        "Decommissioned nodes cannot authenticate, schedule, or retain current runtime truth",
        InvariantSeverity.CRITICAL,
        violations,
        "every decommissioned node is a terminal tombstone with no active work or current state",
        "a decommissioned node retained mutable current state",
    )


def _contracts_have_one_stable_identity(session: Session) -> InvariantResult:
    rows = session.execute(
        select(
            CapabilityContract.id,
            func.count(func.distinct(CapabilityDeployment.artifact_set_id)),
        )
        .join(
            CapabilityDeployment,
            CapabilityDeployment.capability_contract_id == CapabilityContract.id,
        )
        .where(
            CapabilityDeployment.production.is_(True),
            CapabilityDeployment.status == "stable",
        )
        .group_by(CapabilityContract.id)
        .having(func.count(func.distinct(CapabilityDeployment.artifact_set_id)) > 1)
    ).all()
    return _result(
        "stable_identity_is_singular",
        "Stable production serves exactly one artifact set per contract",
        InvariantSeverity.CRITICAL,
        [
            f"contract {contract} serves {count} artifact sets from stable production"
            for contract, count in rows
        ],
        "every contract serves a single stable production artifact set",
        "a contract serves more than one stable production artifact set",
    )


CHECKS = (
    _no_duplicate_production_stable,
    _contracts_have_one_stable_identity,
    _no_duplicate_node_identity,
    _single_active_node_credential,
    _no_stale_gpu_lease,
    _no_mixed_embedding_space,
    _no_lifecycle_commit_without_evidence,
    _no_cutover_commit_without_validation,
    _no_restore_from_unverified_backup,
    _revoked_credentials_stay_revoked,
    _capability_clients_are_not_operators,
    _no_unsafe_artifact_promoted,
    _no_orphan_serving_work,
    _no_hidden_auto_promotion,
    _audit_chain_is_intact,
    _decommissioned_nodes_are_terminal,
)


def check_invariants(session: Session, now: datetime | None = None) -> InvariantReport:
    """Run every platform invariant against authoritative state and report each outcome."""

    moment = now or datetime.now(UTC)
    results: list[InvariantResult] = []
    for check in CHECKS:
        try:
            results.append(check(session, moment))  # type: ignore[call-arg]
        except TypeError:
            results.append(check(session))
    violated = sum(item.status is InvariantStatus.VIOLATED for item in results)
    return InvariantReport(
        observed_at=moment,
        checked=len(results),
        holding=sum(item.status is InvariantStatus.HOLDS for item in results),
        violated=violated,
        results=results,
    )


def invariant_keys() -> tuple[str, ...]:
    """Stable ordering used by the chaos harness and the release gate."""

    return tuple(
        result.key
        for result in (
            InvariantResult(
                key=key,
                name=key,
                severity=InvariantSeverity.CRITICAL,
                status=InvariantStatus.HOLDS,
                observed=0,
                detail="",
            )
            for key in (
                "single_production_stable",
                "stable_identity_is_singular",
                "single_node_identity",
                "single_active_node_credential",
                "no_stale_gpu_lease",
                "no_mixed_embedding_space",
                "lifecycle_commit_has_evidence",
                "cutover_commit_has_validation",
                "restore_requires_verified_backup",
                "revoked_credentials_stay_revoked",
                "capability_clients_are_not_operators",
                "no_unsafe_artifact_promoted",
                "no_orphan_serving_work",
                "no_hidden_auto_promotion",
                "audit_chain_intact",
                "decommissioned_nodes_are_terminal",
            )
        )
    )


def summarise(report: InvariantReport) -> dict[str, Any]:
    return {
        "observed_at": report.observed_at.isoformat(),
        "checked": report.checked,
        "holding": report.holding,
        "violated": report.violated,
        "violations": [
            {"key": item.key, "detail": item.detail, "examples": item.violations}
            for item in report.results
            if item.status is InvariantStatus.VIOLATED
        ],
    }
