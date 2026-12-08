from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modelforge_api.db import rows_affected
from modelforge_api.domain.node_decommission import (
    DecommissionBlocker,
    DecommissionRecordCount,
    NodeDecommissionExecute,
    NodeDecommissionPreview,
    NodeDecommissionResult,
)
from modelforge_api.domain.node_lifecycle import (
    NodeLifecycleBlocker,
    NodeLifecycleChange,
    NodeLifecyclePreview,
    NodeLifecyclePreviewRequest,
    NodeLifecycleResult,
)
from modelforge_api.persistence.models import (
    Accelerator,
    AcceleratorTelemetryLatest,
    ArtifactJob,
    ArtifactLocation,
    ArtifactRecoveryOperation,
    AuditEvent,
    CapabilityDeployment,
    CapabilityExperimentRoute,
    CapacityAggregate,
    CapacitySnapshot,
    ComputeNode,
    Deployment,
    DeploymentCandidate,
    DownloadPlan,
    GatewayRequest,
    GpuLease,
    HardwareInventoryRun,
    HostTelemetryLatest,
    LifecycleApprovalRequest,
    LifecycleOperation,
    LifecyclePromotionPlan,
    MigrationCutoverOperation,
    MigrationPlan,
    NodeCredential,
    NodeDecommissionOperation,
    NodeEnrollment,
    ProductionExecutionApproval,
    ResidencyAllocation,
    RuntimeCompatibilityAssessment,
    RuntimeProbe,
    SchedulerAcceleratorState,
    ServingGpuLease,
    ServingJob,
    StorageRoot,
    StorageVolumeState,
)
from modelforge_api.services.audit import AuditWriter


class NodeDecommissionError(RuntimeError):
    def __init__(
        self, status_code: int, code: str, message: str, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _references(value: object, references: set[str]) -> bool:
    if isinstance(value, str):
        return value in references or any(reference in value for reference in references)
    if isinstance(value, dict):
        return any(
            _references(key, references) or _references(item, references)
            for key, item in value.items()
        )
    if isinstance(value, list | tuple | set):
        return any(_references(item, references) for item in value)
    return False


def _count(record_type: str, count: int, action: str) -> DecommissionRecordCount:
    return DecommissionRecordCount(record_type=record_type, count=count, action=action)


class NodeDecommissionService:
    """Fail-closed node retirement while retaining every provenance-bearing identity row."""

    _terminal_job_states = ("completed", "failed", "cancelled")
    _terminal_lease_states = ("released", "failed", "expired", "cancelled")
    _terminal_deployment_states = ("retired", "deprecated", "failed", "archived")
    _terminal_lifecycle_stages = ("COMMITTED", "ROLLED_BACK", "FAILED")
    _terminal_migration_states = ("CUTOVER_COMMITTED", "ROLLED_BACK", "FAILED", "CANCELLED")
    _terminal_cutover_stages = ("COMMITTED", "ROLLED_BACK", "FAILED")

    def __init__(self, session: Session) -> None:
        self.session = session

    def _node(self, node_id: uuid.UUID, *, lock: bool = False) -> ComputeNode:
        statement = select(ComputeNode).where(ComputeNode.id == node_id)
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        node = self.session.scalar(statement)
        if node is None:
            raise NodeDecommissionError(
                404, "node_not_found", "compute node not found", {"node_id": str(node_id)}
            )
        return node

    def _lock_dependency_tables(self) -> None:
        if self.session.bind is None or self.session.bind.dialect.name != "postgresql":
            return
        # FK inserts do not conflict with a normal UPDATE of the node row. A short table lock makes
        # the dependency recheck and tombstone mutation one closed race window in production.
        tables = (
            "accelerator_telemetry_latest",
            "accelerators",
            "artifact_locations",
            "artifact_recovery_operations",
            "artifact_jobs",
            "capability_deployments",
            "capability_experiment_routes",
            "deployments",
            "download_plans",
            "gateway_requests",
            "gpu_leases",
            "host_telemetry_latest",
            "lifecycle_approval_requests",
            "lifecycle_operations",
            "lifecycle_promotion_plans",
            "migration_cutover_operations",
            "migration_plans",
            "node_credentials",
            "node_enrollments",
            "production_execution_approvals",
            "residency_allocations",
            "runtime_probes",
            "scheduler_accelerator_states",
            "serving_gpu_leases",
            "serving_jobs",
            "storage_roots",
            "storage_volume_states",
        )
        self.session.execute(text(f"LOCK TABLE {', '.join(tables)} IN SHARE ROW EXCLUSIVE MODE"))

    @staticmethod
    def _blocker(
        code: str, message: str, record_type: str, rows: list[Any]
    ) -> DecommissionBlocker | None:
        if not rows:
            return None
        return DecommissionBlocker(
            code=code,
            message=message,
            record_type=record_type,
            count=len(rows),
            resource_ids=[str(row.id) for row in rows[:100]],
        )

    def _snapshot(self, node: ComputeNode) -> NodeDecommissionPreview:
        node_id = node.id
        references = {str(node.id), node.key, node.hostname}
        accelerators = list(
            self.session.scalars(select(Accelerator).where(Accelerator.compute_node_id == node_id))
        )
        accelerator_ids = [row.id for row in accelerators]
        roots = list(
            self.session.scalars(select(StorageRoot).where(StorageRoot.compute_node_id == node_id))
        )
        root_ids = [row.id for row in roots]
        locations = (
            list(
                self.session.scalars(
                    select(ArtifactLocation).where(ArtifactLocation.storage_root_id.in_(root_ids))
                )
            )
            if root_ids
            else []
        )
        artifact_jobs = list(
            self.session.scalars(select(ArtifactJob).where(ArtifactJob.compute_node_id == node_id))
        )
        active_artifact_jobs = [
            row for row in artifact_jobs if row.status.lower() not in self._terminal_job_states
        ]
        probes = list(
            self.session.scalars(
                select(RuntimeProbe).where(RuntimeProbe.compute_node_id == node_id)
            )
        )
        active_probes = [
            row for row in probes if row.status.lower() not in self._terminal_job_states
        ]
        serving_jobs = list(
            self.session.scalars(select(ServingJob).where(ServingJob.compute_node_id == node_id))
        )
        active_serving_jobs = [
            row for row in serving_jobs if row.status.lower() not in self._terminal_job_states
        ]
        capability_deployments = list(
            self.session.scalars(
                select(CapabilityDeployment).where(CapabilityDeployment.compute_node_id == node_id)
            )
        )
        active_capability_deployments = [
            row
            for row in capability_deployments
            if row.status.lower() not in self._terminal_deployment_states
        ]
        production_deployments = [row for row in active_capability_deployments if row.production]
        references.update(str(row.id) for row in capability_deployments)
        references.update(str(row.artifact_set_id) for row in capability_deployments)
        experiment_routes = (
            list(
                self.session.scalars(
                    select(CapabilityExperimentRoute).where(
                        CapabilityExperimentRoute.capability_deployment_id.in_(
                            [row.id for row in capability_deployments]
                        ),
                        CapabilityExperimentRoute.status == "active",
                    )
                )
            )
            if capability_deployments
            else []
        )
        legacy_deployments = list(
            self.session.scalars(select(Deployment).where(Deployment.compute_node_id == node_id))
        )
        active_legacy_deployments = [
            row
            for row in legacy_deployments
            if row.status.lower() not in self._terminal_deployment_states
        ]
        references.update(str(row.id) for row in legacy_deployments)
        active_download_plans = list(
            self.session.scalars(
                select(DownloadPlan).where(
                    DownloadPlan.compute_node_id == node_id,
                    DownloadPlan.status.in_(["ready", "queued"]),
                    DownloadPlan.expires_at > datetime.now(UTC),
                )
            )
        )
        production_approvals = list(
            self.session.scalars(
                select(ProductionExecutionApproval).where(
                    ProductionExecutionApproval.compute_node_id == node_id,
                    ProductionExecutionApproval.status == "approved",
                    ProductionExecutionApproval.revoked_at.is_(None),
                )
            )
        )
        residencies = list(
            self.session.scalars(
                select(ResidencyAllocation).where(ResidencyAllocation.compute_node_id == node_id)
            )
        )
        active_residencies = [
            row for row in residencies if row.state.lower() not in {"cold", "failed"}
        ]
        gpu_leases = (
            list(
                self.session.scalars(
                    select(GpuLease).where(GpuLease.accelerator_id.in_(accelerator_ids))
                )
            )
            if accelerator_ids
            else []
        )
        active_gpu_leases = [
            row for row in gpu_leases if row.state.lower() not in self._terminal_lease_states
        ]
        serving_leases = (
            list(
                self.session.scalars(
                    select(ServingGpuLease).where(
                        ServingGpuLease.accelerator_id.in_(accelerator_ids)
                    )
                )
            )
            if accelerator_ids
            else []
        )
        active_serving_leases = [
            row for row in serving_leases if row.state.lower() not in self._terminal_lease_states
        ]
        gateways = list(
            self.session.scalars(
                select(GatewayRequest).where(GatewayRequest.compute_node_id == node_id)
            )
        )
        active_gateways = [row for row in gateways if row.status.lower() in {"queued", "running"}]

        approvals = list(self.session.scalars(select(LifecycleApprovalRequest)))
        relevant_approvals = [
            row
            for row in approvals
            if row.status in {"PENDING", "BLOCKED"}
            and _references(
                {
                    "target_type": row.target_type,
                    "target_ref": row.target_ref,
                    "evidence": row.evidence_snapshot,
                    "blockers": row.blockers,
                },
                references,
            )
        ]
        plans = list(self.session.scalars(select(LifecyclePromotionPlan)))
        deployment_ids = {row.id for row in capability_deployments}
        relevant_plan_ids = {
            row.id
            for row in plans
            if row.status in {"APPROVED", "EXECUTING"}
            and (
                row.candidate_deployment_id in deployment_ids
                or _references(
                    {
                        "affected": row.affected_identities,
                        "impact": row.impact_analysis,
                        "canary": row.canary_strategy,
                        "drain": row.drain_strategy,
                    },
                    references,
                )
            )
        }
        operations = list(self.session.scalars(select(LifecycleOperation)))
        relevant_operations = [
            row
            for row in operations
            if row.promotion_plan_id in relevant_plan_ids
            and row.stage not in self._terminal_lifecycle_stages
        ]

        migration_plans = list(self.session.scalars(select(MigrationPlan)))
        relevant_migrations = [
            row
            for row in migration_plans
            if row.state not in self._terminal_migration_states
            and _references(
                {
                    "source_identity": row.source_identity,
                    "target_identity": row.target_identity,
                    "target_storage": row.target_storage,
                    "shadow_policy": row.shadow_policy,
                    "cutover_policy": row.cutover_policy,
                    "schema_steps": row.schema_steps,
                    "source_data_target": row.source_data_target,
                    "target_shadow_target": row.target_shadow_target,
                },
                references,
            )
        ]
        migration_ids = {row.id for row in relevant_migrations}
        cutovers = list(self.session.scalars(select(MigrationCutoverOperation)))
        relevant_cutovers = [
            row
            for row in cutovers
            if row.migration_plan_id in migration_ids
            and row.stage not in self._terminal_cutover_stages
        ]
        now = datetime.now(UTC)
        enrollments = list(self.session.scalars(select(NodeEnrollment)))
        active_enrollments = [
            row
            for row in enrollments
            if row.used_at is None
            and row.revoked_at is None
            and row.expires_at.replace(tzinfo=row.expires_at.tzinfo or UTC) > now
            and _references(row.requested_metadata, references)
        ]
        live_location_statuses = {"present", "verified", "local"}
        last_copy_locations: list[ArtifactLocation] = []
        for location in locations:
            if location.status not in live_location_statuses:
                continue
            owner_filter = (
                ArtifactLocation.artifact_id == location.artifact_id
                if location.artifact_id is not None
                else ArtifactLocation.derived_artifact_id == location.derived_artifact_id
            )
            other_live = (
                self.session.scalar(
                    select(func.count())
                    .select_from(ArtifactLocation)
                    .where(
                        owner_filter,
                        ArtifactLocation.id != location.id,
                        ArtifactLocation.status.in_(live_location_statuses),
                    )
                )
                or 0
            )
            if not other_live:
                last_copy_locations.append(location)
        recovery_operations = (
            list(
                self.session.scalars(
                    select(ArtifactRecoveryOperation).where(
                        ArtifactRecoveryOperation.target_storage_root_id.in_(root_ids),
                        ArtifactRecoveryOperation.state.not_in(
                            ["COMPLETED", "FAILED", "CANCELLED"]
                        ),
                    )
                )
            )
            if root_ids
            else []
        )

        blockers = [
            self._blocker(
                "node_online",
                "node must be offline, stale, or administratively disabled",
                "compute_node",
                [node] if node.liveness_state == "online" else [],
            ),
            self._blocker(
                "active_production_deployment",
                "active production deployments must be retired or moved first",
                "capability_deployment",
                production_deployments,
            ),
            self._blocker(
                "active_capability_deployment",
                "active LAB or draining deployments still depend on this node",
                "capability_deployment",
                [row for row in active_capability_deployments if not row.production],
            ),
            self._blocker(
                "active_legacy_deployment",
                "active legacy deployments still depend on this node",
                "deployment",
                active_legacy_deployments,
            ),
            self._blocker(
                "active_experiment_route",
                "an active experiment route still targets a deployment on this node",
                "capability_experiment_route",
                experiment_routes,
            ),
            self._blocker(
                "active_download_plan",
                "an unexpired download plan can still create work for this node",
                "download_plan",
                active_download_plans,
            ),
            self._blocker(
                "active_production_approval",
                "a live production execution approval is pinned to this node",
                "production_execution_approval",
                production_approvals,
            ),
            self._blocker(
                "active_serving_job",
                "queued or running serving jobs must finish first",
                "serving_job",
                active_serving_jobs,
            ),
            self._blocker(
                "active_artifact_job",
                "queued or running artifact jobs must finish first",
                "artifact_job",
                active_artifact_jobs,
            ),
            self._blocker(
                "active_runtime_residency",
                "runtime residency must be cold before decommission",
                "residency_allocation",
                active_residencies,
            ),
            self._blocker(
                "active_gpu_lease",
                "GPU leases must be released before decommission",
                "gpu_lease",
                active_gpu_leases,
            ),
            self._blocker(
                "active_serving_lease",
                "serving leases must be released before decommission",
                "serving_gpu_lease",
                active_serving_leases,
            ),
            self._blocker(
                "active_gateway_request",
                "routed requests must finish before decommission",
                "gateway_request",
                active_gateways,
            ),
            self._blocker(
                "active_runtime_probe",
                "pending or running runtime probes must finish first",
                "runtime_probe",
                active_probes,
            ),
            self._blocker(
                "pending_lifecycle_approval",
                "a lifecycle approval references this node",
                "lifecycle_approval_request",
                relevant_approvals,
            ),
            self._blocker(
                "active_lifecycle_operation",
                "a lifecycle operation references this node",
                "lifecycle_operation",
                relevant_operations,
            ),
            self._blocker(
                "active_migration",
                "a migration plan references this node",
                "migration_plan",
                relevant_migrations,
            ),
            self._blocker(
                "active_migration_cutover",
                "a migration cutover references this node",
                "migration_cutover_operation",
                relevant_cutovers,
            ),
            self._blocker(
                "active_enrollment",
                "an enrollment or recovery token references this node identity",
                "node_enrollment",
                active_enrollments,
            ),
            self._blocker(
                "last_artifact_copy",
                "the node holds the only known live copy of one or more artifacts",
                "artifact_location",
                last_copy_locations,
            ),
            self._blocker(
                "active_artifact_recovery",
                "an artifact recovery operation targets storage on this node",
                "artifact_recovery_operation",
                recovery_operations,
            ),
        ]
        actual_blockers = [row for row in blockers if row is not None]

        system_production = list(
            self.session.scalars(
                select(CapabilityDeployment).where(
                    CapabilityDeployment.production.is_(True),
                    CapabilityDeployment.status.not_in(self._terminal_deployment_states),
                )
            )
        )
        alternative_nodes = list(
            self.session.scalars(
                select(ComputeNode).where(
                    ComputeNode.id != node_id,
                    ComputeNode.enabled.is_(True),
                    ComputeNode.production_eligible.is_(True),
                    ComputeNode.decommissioned_at.is_(None),
                )
            )
        )
        if node.production_eligible and system_production and not alternative_nodes:
            actual_blockers.append(
                DecommissionBlocker(
                    code="only_production_serving_node",
                    message="this is the only remaining production-eligible serving node",
                    record_type="compute_node",
                    count=1,
                    resource_ids=[str(node.id)],
                )
            )

        active_credentials = list(
            self.session.scalars(
                select(NodeCredential).where(
                    NodeCredential.compute_node_id == node_id,
                    NodeCredential.revoked_at.is_(None),
                )
            )
        )
        host_latest_count = (
            self.session.scalar(
                select(func.count())
                .select_from(HostTelemetryLatest)
                .where(HostTelemetryLatest.compute_node_id == node_id)
            )
            or 0
        )
        volume_count = (
            self.session.scalar(
                select(func.count())
                .select_from(StorageVolumeState)
                .where(StorageVolumeState.compute_node_id == node_id)
            )
            or 0
        )
        accelerator_telemetry_count = (
            self.session.scalar(
                select(func.count())
                .select_from(AcceleratorTelemetryLatest)
                .where(AcceleratorTelemetryLatest.accelerator_id.in_(accelerator_ids))
            )
            if accelerator_ids
            else 0
        ) or 0
        scheduler_state_count = (
            self.session.scalar(
                select(func.count())
                .select_from(SchedulerAcceleratorState)
                .where(SchedulerAcceleratorState.accelerator_id.in_(accelerator_ids))
            )
            if accelerator_ids
            else 0
        ) or 0
        inventory_runs = list(
            self.session.scalars(
                select(HardwareInventoryRun).where(HardwareInventoryRun.compute_node_id == node_id)
            )
        )
        assessments = list(
            self.session.scalars(
                select(RuntimeCompatibilityAssessment).where(
                    RuntimeCompatibilityAssessment.compute_node_id == node_id
                )
            )
        )
        candidates = list(
            self.session.scalars(
                select(DeploymentCandidate).where(DeploymentCandidate.compute_node_id == node_id)
            )
        )
        download_plans = list(
            self.session.scalars(
                select(DownloadPlan).where(DownloadPlan.compute_node_id == node_id)
            )
        )
        credentials = list(
            self.session.scalars(
                select(NodeCredential).where(NodeCredential.compute_node_id == node_id)
            )
        )
        node_enrollments = [row for row in enrollments if row.enrolled_node_id == node_id]
        capacity_snapshots = list(
            self.session.scalars(
                select(CapacitySnapshot).where(CapacitySnapshot.node_id == node_id)
            )
        )
        capacity_aggregates = list(
            self.session.scalars(
                select(CapacityAggregate).where(CapacityAggregate.node_id == node_id)
            )
        )
        audits = list(
            self.session.scalars(
                select(AuditEvent).where(
                    AuditEvent.resource_type == "compute_node",
                    AuditEvent.resource_id == str(node_id),
                )
            )
        )

        cleanup = [
            _count("active_node_credentials", len(active_credentials), "revoke"),
            _count("host_telemetry_latest", host_latest_count, "delete_current_state"),
            _count("storage_volume_states", volume_count, "delete_current_state"),
            _count(
                "accelerator_telemetry_latest",
                accelerator_telemetry_count,
                "delete_current_state",
            ),
            _count("scheduler_accelerator_states", scheduler_state_count, "delete_current_state"),
            _count("residency_allocations", len(residencies), "delete_cold_current_state"),
            _count("accelerators", len(accelerators), "mark_decommissioned"),
            _count("storage_roots", len(roots), "mark_unavailable"),
            _count("artifact_locations", len(locations), "mark_unreachable"),
            _count("node_inventory_snapshot", 1 if node.inventory else 0, "clear_current_state"),
        ]
        preserved = [
            _count("compute_node_tombstone", 1, "preserve"),
            _count("node_credentials", len(credentials), "preserve_revocation_ledger"),
            _count("node_enrollments", len(node_enrollments), "preserve"),
            _count("hardware_inventory_runs", len(inventory_runs), "preserve"),
            _count("download_plans", len(download_plans), "preserve"),
            _count("artifact_jobs", len(artifact_jobs), "preserve"),
            _count("runtime_assessments", len(assessments), "preserve"),
            _count("runtime_probes", len(probes), "preserve"),
            _count("deployment_candidates", len(candidates), "preserve"),
            _count("deployments", len(legacy_deployments), "preserve"),
            _count("capability_deployments", len(capability_deployments), "preserve"),
            _count("gpu_leases", len(gpu_leases) + len(serving_leases), "preserve"),
            _count("serving_jobs", len(serving_jobs), "preserve"),
            _count("gateway_requests", len(gateways), "preserve"),
            _count(
                "capacity_history", len(capacity_snapshots) + len(capacity_aggregates), "preserve"
            ),
            _count("audit_events", len(audits), "preserve"),
        ]
        dependent_records = sorted(
            cleanup + preserved,
            key=lambda row: (row.record_type, row.action),
        )
        digest_payload = {
            "node_id": str(node.id),
            "generation": node.generation,
            "liveness": node.liveness_state,
            "enabled": node.enabled,
            "decommissioned_at": (
                node.decommissioned_at.isoformat() if node.decommissioned_at else None
            ),
            "blockers": [row.model_dump(mode="json") for row in actual_blockers],
            "records": [row.model_dump(mode="json") for row in dependent_records],
        }
        dependency_digest = hashlib.sha256(
            json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return NodeDecommissionPreview(
            node_id=node.id,
            persisted_identity=node.key,
            hostname=node.hostname,
            display_name=node.display_name or node.hostname,
            current_state={
                "status": node.status,
                "liveness": node.liveness_state,
                "enabled": node.enabled,
                "production_eligible": node.production_eligible,
                "lab_eligible": node.lab_eligible,
                "benchmark_eligible": node.benchmark_eligible,
                "decommissioned_at": (
                    node.decommissioned_at.isoformat() if node.decommissioned_at else None
                ),
            },
            node_generation=node.generation,
            dependency_digest=dependency_digest,
            safe=not actual_blockers and node.decommissioned_at is None,
            blockers=actual_blockers,
            cleanup=cleanup,
            preserved=preserved,
            dependent_records=dependent_records,
        )

    def _lifecycle_preview(
        self, node: ComputeNode, request: NodeLifecyclePreviewRequest
    ) -> NodeLifecyclePreview:
        dependency_snapshot = self._snapshot(node)
        blockers: list[NodeLifecycleBlocker] = []
        active_credential_ids = sorted(
            str(value)
            for value in self.session.scalars(
                select(NodeCredential.id).where(
                    NodeCredential.compute_node_id == node.id,
                    NodeCredential.revoked_at.is_(None),
                )
            )
        )

        if node.decommissioned_at is not None:
            blockers.append(
                NodeLifecycleBlocker(
                    code="node_decommissioned",
                    message="decommissioned node identities are terminal and cannot be enabled or disabled",
                    record_type="compute_node",
                    count=1,
                    resource_ids=[str(node.id)],
                )
            )
        elif node.enabled == request.target_enabled:
            blockers.append(
                NodeLifecycleBlocker(
                    code="already_in_requested_state",
                    message="node is already in the requested enabled state",
                    record_type="compute_node",
                    count=1,
                    resource_ids=[str(node.id)],
                )
            )
        elif not request.target_enabled:
            # A live heartbeat is expected before an administrator disables a node. Every other
            # decommission dependency is conservatively treated as a blocker for temporary disable.
            blockers.extend(
                NodeLifecycleBlocker.model_validate(item.model_dump())
                for item in dependency_snapshot.blockers
                if item.code != "node_online"
            )
        elif node.observation_source == "remote_agent" and not active_credential_ids:
            blockers.append(
                NodeLifecycleBlocker(
                    code="active_node_credential_missing",
                    message="remote node has no active credential; rotate or re-enroll before enabling",
                    record_type="node_credential",
                    count=1,
                    resource_ids=[],
                )
            )

        digest_payload = {
            "base_dependency_digest": dependency_snapshot.dependency_digest,
            "node_id": str(node.id),
            "target_enabled": request.target_enabled,
            "active_credential_ids": active_credential_ids,
            "blockers": [item.model_dump(mode="json") for item in blockers],
        }
        dependency_digest = hashlib.sha256(
            json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return NodeLifecyclePreview(
            node_id=node.id,
            persisted_identity=node.key,
            hostname=node.hostname,
            display_name=node.display_name or node.hostname,
            current_enabled=node.enabled,
            current_liveness=node.liveness_state,
            target_enabled=request.target_enabled,
            node_generation=node.generation,
            dependency_digest=dependency_digest,
            can_apply=not blockers,
            blockers=blockers,
            agent_evidence_after_enable=(
                "awaiting_fresh_authenticated_heartbeat"
                if request.target_enabled and node.observation_source == "remote_agent"
                else "unchanged"
            ),
        )

    def preview_enabled_change(
        self, node_id: uuid.UUID, request: NodeLifecyclePreviewRequest
    ) -> NodeLifecyclePreview:
        return self._lifecycle_preview(self._node(node_id), request)

    def apply_enabled_change(
        self, node_id: uuid.UUID, request: NodeLifecycleChange
    ) -> NodeLifecycleResult:
        node = self._node(node_id, lock=True)
        if node.generation != request.expected_generation:
            raise NodeDecommissionError(
                409,
                "node_generation_conflict",
                "node generation changed after lifecycle preview",
                {"expected": request.expected_generation, "actual": node.generation},
            )
        if request.confirmation not in {node.key, node.hostname, node.display_name}:
            raise NodeDecommissionError(
                409,
                "node_lifecycle_confirmation_mismatch",
                "typed confirmation must exactly match the persisted identity, hostname, or display name",
            )

        self._lock_dependency_tables()
        preview = self._lifecycle_preview(
            node, NodeLifecyclePreviewRequest(target_enabled=request.target_enabled)
        )
        if preview.dependency_digest != request.dependency_digest:
            raise NodeDecommissionError(
                409,
                "node_lifecycle_preview_stale",
                "node state or dependencies changed after impact review; generate a fresh preview",
                {"preview": preview.model_dump(mode="json")},
            )
        if not preview.can_apply:
            raise NodeDecommissionError(
                409,
                "node_lifecycle_blocked",
                "node lifecycle transition is blocked until the listed dependencies are resolved",
                {"blockers": [item.model_dump(mode="json") for item in preview.blockers]},
            )

        target_liveness: Literal["offline", "disabled"] = (
            "offline" if request.target_enabled else "disabled"
        )
        values: dict[str, Any] = {
            "enabled": request.target_enabled,
            "generation": ComputeNode.generation + 1,
            "liveness_state": target_liveness,
        }
        if request.target_enabled and node.observation_source == "remote_agent":
            # Previous protocol/heartbeat facts must not make a re-enabled node look ready. A new
            # authenticated, protocol-compatible heartbeat will publish current evidence again.
            values.update(
                agent_protocol_version=None,
                agent_capabilities=[],
                agent_version=None,
                agent_started_at=None,
                last_heartbeat_at=None,
                last_connection_error="node enabled; awaiting fresh authenticated heartbeat",
            )
        claimed = rows_affected(
            self.session.execute(
                update(ComputeNode)
                .where(
                    ComputeNode.id == node_id,
                    ComputeNode.generation == request.expected_generation,
                    ComputeNode.enabled == preview.current_enabled,
                    ComputeNode.decommissioned_at.is_(None),
                )
                .values(**values)
                .execution_options(synchronize_session=False)
            )
        )
        if not claimed:
            self.session.rollback()
            raise NodeDecommissionError(
                409,
                "node_generation_conflict",
                "node changed while the lifecycle transition was being claimed",
                {"expected": request.expected_generation},
            )

        AuditWriter(self.session, "operator", request.operator).write(
            "NODE_ENABLED" if request.target_enabled else "NODE_DISABLED",
            "compute_node",
            str(node.id),
            {
                "operator": request.operator,
                "reason": request.reason,
                "previous_enabled": preview.current_enabled,
                "enabled": request.target_enabled,
                "generation": request.expected_generation + 1,
                "dependency_digest": request.dependency_digest,
                "liveness": target_liveness,
            },
        )
        self.session.commit()
        return NodeLifecycleResult(
            node_id=node.id,
            enabled=request.target_enabled,
            generation=request.expected_generation + 1,
            liveness=target_liveness,
            agent_evidence_state=(
                "awaiting_fresh_authenticated_heartbeat"
                if request.target_enabled and node.observation_source == "remote_agent"
                else "unchanged"
            ),
        )

    def preview(self, node_id: uuid.UUID) -> NodeDecommissionPreview:
        return self._snapshot(self._node(node_id))

    @staticmethod
    def _result(operation: NodeDecommissionOperation, *, replay: bool) -> NodeDecommissionResult:
        cleanup = {str(key): int(value) for key, value in operation.cleanup_summary.items()}
        return NodeDecommissionResult(
            operation_id=operation.id,
            node_id=operation.compute_node_id,
            persisted_identity=operation.persisted_identity,
            status=operation.status,
            decommissioned_at=operation.decommissioned_at,
            cleanup_summary=cleanup,
            previous_state=operation.previous_state,
            credential_revocations=cleanup.get("active_node_credentials", 0),
            idempotent_replay=replay,
        )

    def execute(
        self, node_id: uuid.UUID, request: NodeDecommissionExecute
    ) -> NodeDecommissionResult:
        node = self._node(node_id, lock=True)
        existing = self.session.scalar(
            select(NodeDecommissionOperation).where(
                NodeDecommissionOperation.compute_node_id == node_id
            )
        )
        if existing is not None:
            return self._result(existing, replay=True)
        if request.confirmation not in {node.key, node.hostname, node.display_name}:
            raise NodeDecommissionError(
                409,
                "decommission_confirmation_mismatch",
                "typed confirmation must exactly match the persisted identity, hostname, or display name",
            )
        if node.generation != request.expected_generation:
            raise NodeDecommissionError(
                409,
                "node_generation_conflict",
                "node generation changed after preview",
                {"expected": request.expected_generation, "actual": node.generation},
            )
        self._lock_dependency_tables()
        current = self._snapshot(node)
        if current.dependency_digest != request.preview_digest:
            raise NodeDecommissionError(
                409,
                "decommission_preview_stale",
                "node dependencies changed after preview; generate a new preview",
                {"preview": current.model_dump(mode="json")},
            )
        if current.blockers:
            raise NodeDecommissionError(
                409,
                "node_decommission_blocked",
                "node decommission safety preconditions are not satisfied",
                {"blockers": [row.model_dump(mode="json") for row in current.blockers]},
            )

        # Claim the terminal transition with a compare-and-swap. PostgreSQL additionally holds
        # the dependency-table locks above; the conditional write also gives SQLite and any future
        # backend a deterministic conflict instead of allowing two stale snapshots to proceed.
        claimed = rows_affected(
            self.session.execute(
                update(ComputeNode)
                .where(
                    ComputeNode.id == node_id,
                    ComputeNode.generation == request.expected_generation,
                    ComputeNode.decommissioned_at.is_(None),
                )
                .values(
                    generation=request.expected_generation + 1,
                    enabled=False,
                    status="decommissioning",
                    liveness_state="disabled",
                )
                .execution_options(synchronize_session=False)
            )
        )
        if not claimed:
            self.session.rollback()
            raise NodeDecommissionError(
                409,
                "node_generation_conflict",
                "node changed while the decommission transition was being claimed",
                {"expected": request.expected_generation},
            )
        self.session.expire(node)

        now = datetime.now(UTC)
        previous_state = dict(current.current_state)
        active_credentials = list(
            self.session.scalars(
                select(NodeCredential).where(
                    NodeCredential.compute_node_id == node_id,
                    NodeCredential.revoked_at.is_(None),
                )
            )
        )
        for credential in active_credentials:
            credential.revoked_at = now
        accelerators = list(
            self.session.scalars(select(Accelerator).where(Accelerator.compute_node_id == node_id))
        )
        accelerator_ids = [row.id for row in accelerators]
        roots = list(
            self.session.scalars(select(StorageRoot).where(StorageRoot.compute_node_id == node_id))
        )
        root_ids = [row.id for row in roots]
        locations = (
            list(
                self.session.scalars(
                    select(ArtifactLocation).where(ArtifactLocation.storage_root_id.in_(root_ids))
                )
            )
            if root_ids
            else []
        )
        for accelerator in accelerators:
            accelerator.status = "decommissioned"
            accelerator.status_reason = f"node decommissioned by {request.operator}"
        for root in roots:
            root.status = "unavailable"
            root.writable = False
            root.deprecated_at = now
            root.validation_details = {
                **(root.validation_details or {}),
                "node_decommissioned_at": now.isoformat(),
                "node_decommission_operator": request.operator,
            }
        for location in locations:
            if location.status not in {"removed", "archived"}:
                location.status = "unreachable"

        cleanup_summary = {
            "active_node_credentials": len(active_credentials),
            "host_telemetry_latest": int(
                self.session.scalar(
                    select(func.count())
                    .select_from(HostTelemetryLatest)
                    .where(HostTelemetryLatest.compute_node_id == node_id)
                )
                or 0
            ),
            "storage_volume_states": int(
                self.session.scalar(
                    select(func.count())
                    .select_from(StorageVolumeState)
                    .where(StorageVolumeState.compute_node_id == node_id)
                )
                or 0
            ),
            "accelerator_telemetry_latest": int(
                self.session.scalar(
                    select(func.count())
                    .select_from(AcceleratorTelemetryLatest)
                    .where(AcceleratorTelemetryLatest.accelerator_id.in_(accelerator_ids))
                )
                or 0
            )
            if accelerator_ids
            else 0,
            "scheduler_accelerator_states": int(
                self.session.scalar(
                    select(func.count())
                    .select_from(SchedulerAcceleratorState)
                    .where(SchedulerAcceleratorState.accelerator_id.in_(accelerator_ids))
                )
                or 0
            )
            if accelerator_ids
            else 0,
            "residency_allocations": int(
                self.session.scalar(
                    select(func.count())
                    .select_from(ResidencyAllocation)
                    .where(ResidencyAllocation.compute_node_id == node_id)
                )
                or 0
            ),
            "accelerators_marked": len(accelerators),
            "storage_roots_marked": len(roots),
            "artifact_locations_marked": len(locations),
            "node_inventory_snapshot": 1 if node.inventory else 0,
        }
        self.session.execute(
            delete(HostTelemetryLatest).where(HostTelemetryLatest.compute_node_id == node_id)
        )
        self.session.execute(
            delete(StorageVolumeState).where(StorageVolumeState.compute_node_id == node_id)
        )
        self.session.execute(
            delete(ResidencyAllocation).where(ResidencyAllocation.compute_node_id == node_id)
        )
        if accelerator_ids:
            self.session.execute(
                delete(AcceleratorTelemetryLatest).where(
                    AcceleratorTelemetryLatest.accelerator_id.in_(accelerator_ids)
                )
            )
            self.session.execute(
                delete(SchedulerAcceleratorState).where(
                    SchedulerAcceleratorState.accelerator_id.in_(accelerator_ids)
                )
            )

        node.enabled = False
        node.production_eligible = False
        node.lab_eligible = False
        node.benchmark_eligible = False
        node.status = "decommissioned"
        node.status_reason = request.reason
        node.liveness_state = "decommissioned"
        node.last_connection_error = "node decommissioned; explicit recovery enrollment required"
        node.inventory = {}
        node.agent_capabilities = []
        node.decommissioned_at = now
        node.decommission_reason = request.reason
        node.decommissioned_by = request.operator
        operation = NodeDecommissionOperation(
            compute_node_id=node.id,
            persisted_identity=node.key,
            idempotency_key=request.idempotency_key,
            expected_generation=request.expected_generation,
            preview_digest=request.preview_digest,
            reason=request.reason,
            operator=request.operator,
            previous_state=previous_state,
            cleanup_summary=cleanup_summary,
            status="completed",
            decommissioned_at=now,
        )
        self.session.add(operation)
        self.session.flush()
        AuditWriter(self.session, "operator", request.operator).write(
            "NODE_DECOMMISSIONED",
            "compute_node",
            str(node.id),
            {
                "persisted_identity": node.key,
                "reason": request.reason,
                "operator": request.operator,
                "timestamp": now.isoformat(),
                "cleanup_summary": cleanup_summary,
                "previous_state": previous_state,
                "credential_revocation_result": {
                    "revoked": len(active_credentials),
                    "active_remaining": 0,
                },
                "operation_id": str(operation.id),
            },
        )
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            concurrent = self.session.scalar(
                select(NodeDecommissionOperation).where(
                    NodeDecommissionOperation.compute_node_id == node_id
                )
            )
            if concurrent is None:
                raise
            return self._result(concurrent, replay=True)
        self.session.refresh(operation)
        return self._result(operation, replay=False)
