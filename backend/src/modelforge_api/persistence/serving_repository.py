from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import TypeVar

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.orm import Session

from modelforge_api.db import rows_affected
from modelforge_api.persistence.models import (
    Accelerator,
    AcceleratorTelemetryLatest,
    ArtifactLocation,
    ArtifactSet,
    ArtifactSetMember,
    Capability,
    CapabilityContract,
    CapabilityDeployment,
    CapabilityExperimentRoute,
    CapabilityResourceEnvelope,
    ComputeNode,
    CoResidencyEvidence,
    DeploymentCandidate,
    EmbeddingSpace,
    ExecutionApproval,
    GatewayRequest,
    ModelArtifact,
    ModelRevision,
    PlacementPlanRecord,
    ProductionExecutionApproval,
    ResidencyAllocation,
    RuntimeEnvironment,
    RuntimeProbe,
    RuntimeProfile,
    SchedulerAcceleratorState,
    SchedulerPolicyRevision,
    ServiceClient,
    ServiceCredential,
    ServingGpuLease,
    ServingJob,
    StorageRoot,
)

T = TypeVar("T")


class ServingRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, entity: T) -> T:
        self.session.add(entity)
        self.session.flush()
        return entity

    def lock_contract_route(self, contract_id: uuid.UUID) -> CapabilityContract | None:
        """Serialize stable-route writers; caller retains this lock through commit."""
        return self.session.scalar(
            select(CapabilityContract)
            .where(CapabilityContract.id == contract_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    def capability(self, key: str) -> Capability | None:
        return self.session.scalar(select(Capability).where(Capability.key == key))

    def contract(self, key: str, version: int) -> CapabilityContract | None:
        return self.session.scalar(
            select(CapabilityContract)
            .join(Capability, Capability.id == CapabilityContract.capability_id)
            .where(Capability.key == key, CapabilityContract.version == version)
        )

    def candidate(self, candidate_id: uuid.UUID) -> DeploymentCandidate | None:
        return self.session.get(DeploymentCandidate, candidate_id)

    def probe(self, probe_id: uuid.UUID) -> RuntimeProbe | None:
        return self.session.get(RuntimeProbe, probe_id)

    def profile(self, profile_id: uuid.UUID) -> RuntimeProfile | None:
        return self.session.get(RuntimeProfile, profile_id)

    def environment(self, environment_id: uuid.UUID) -> RuntimeEnvironment | None:
        return self.session.get(RuntimeEnvironment, environment_id)

    def artifact_set(self, artifact_set_id: uuid.UUID) -> ArtifactSet | None:
        return self.session.get(ArtifactSet, artifact_set_id)

    def revision(self, revision_id: uuid.UUID) -> ModelRevision | None:
        return self.session.get(ModelRevision, revision_id)

    def node(self, node_id: uuid.UUID) -> ComputeNode | None:
        return self.session.get(ComputeNode, node_id)

    def accelerator(self, accelerator_id: uuid.UUID) -> Accelerator | None:
        return self.session.get(Accelerator, accelerator_id)

    def node_accelerators(self, node_id: uuid.UUID) -> list[Accelerator]:
        return list(
            self.session.scalars(
                select(Accelerator).where(
                    Accelerator.compute_node_id == node_id,
                    Accelerator.status == "active",
                )
            )
        )

    def lock_accelerator(self, accelerator_id: uuid.UUID) -> Accelerator | None:
        return self.session.scalar(
            select(Accelerator).where(Accelerator.id == accelerator_id).with_for_update()
        )

    def telemetry(self, accelerator_id: uuid.UUID) -> AcceleratorTelemetryLatest | None:
        return self.session.scalar(
            select(AcceleratorTelemetryLatest).where(
                AcceleratorTelemetryLatest.accelerator_id == accelerator_id
            )
        )

    def set_artifacts(self, artifact_set_id: uuid.UUID) -> list[ModelArtifact]:
        return list(
            self.session.scalars(
                select(ModelArtifact)
                .join(ArtifactSetMember, ArtifactSetMember.artifact_id == ModelArtifact.id)
                .where(ArtifactSetMember.artifact_set_id == artifact_set_id)
                .order_by(ArtifactSetMember.ordinal)
            )
        )

    def artifact_locations(self, artifact_ids: list[uuid.UUID]) -> list[ArtifactLocation]:
        return list(
            self.session.scalars(
                select(ArtifactLocation).where(ArtifactLocation.artifact_id.in_(artifact_ids))
            )
        )

    def storage_root(self, root_id: uuid.UUID) -> StorageRoot | None:
        return self.session.get(StorageRoot, root_id)

    def approval_by_fingerprint(self, fingerprint: str) -> ProductionExecutionApproval | None:
        return self.session.scalar(
            select(ProductionExecutionApproval).where(
                ProductionExecutionApproval.evidence_fingerprint == fingerprint
            )
        )

    def approval(self, approval_id: uuid.UUID) -> ProductionExecutionApproval | None:
        return self.session.get(ProductionExecutionApproval, approval_id)

    def execution_approval(self, approval_id: uuid.UUID) -> ExecutionApproval | None:
        return self.session.get(ExecutionApproval, approval_id)

    def approvals(self) -> list[ProductionExecutionApproval]:
        return list(
            self.session.scalars(
                select(ProductionExecutionApproval).order_by(
                    ProductionExecutionApproval.approved_at.desc()
                )
            )
        )

    def embedding_space_by_digest(self, digest: str) -> EmbeddingSpace | None:
        return self.session.scalar(
            select(EmbeddingSpace).where(EmbeddingSpace.identity_digest == digest)
        )

    def embedding_space(self, space_id: uuid.UUID | None) -> EmbeddingSpace | None:
        if space_id is None:
            return None
        return self.session.get(EmbeddingSpace, space_id)

    def deployment_by_fingerprint(self, fingerprint: str) -> CapabilityDeployment | None:
        return self.session.scalar(
            select(CapabilityDeployment).where(
                CapabilityDeployment.config_fingerprint == fingerprint
            )
        )

    def deployment(self, deployment_id: uuid.UUID) -> CapabilityDeployment | None:
        return self.session.get(CapabilityDeployment, deployment_id)

    def deployments(self) -> list[CapabilityDeployment]:
        return list(
            self.session.scalars(
                select(CapabilityDeployment).order_by(CapabilityDeployment.created_at.desc())
            )
        )

    def experiment_route(self, route_key: str) -> CapabilityExperimentRoute | None:
        return self.session.scalar(
            select(CapabilityExperimentRoute).where(
                CapabilityExperimentRoute.route_key == route_key
            )
        )

    def experiment_route_by_id(self, route_id: uuid.UUID) -> CapabilityExperimentRoute | None:
        return self.session.get(CapabilityExperimentRoute, route_id)

    def experiment_routes(self) -> list[CapabilityExperimentRoute]:
        return list(
            self.session.scalars(
                select(CapabilityExperimentRoute).order_by(
                    CapabilityExperimentRoute.created_at.desc()
                )
            )
        )

    def stable_deployment(self, contract_id: uuid.UUID) -> CapabilityDeployment | None:
        return self.session.scalar(
            select(CapabilityDeployment).where(
                CapabilityDeployment.capability_contract_id == contract_id,
                CapabilityDeployment.channel == "stable",
                CapabilityDeployment.status == "stable",
                CapabilityDeployment.production.is_(True),
            )
        )

    def envelope(self, deployment_id: uuid.UUID) -> CapabilityResourceEnvelope | None:
        return self.session.scalar(
            select(CapabilityResourceEnvelope).where(
                CapabilityResourceEnvelope.capability_deployment_id == deployment_id
            )
        )

    def residency(
        self, deployment_id: uuid.UUID, *, lock: bool = False, skip_locked: bool = False
    ) -> ResidencyAllocation | None:
        query = select(ResidencyAllocation).where(
            ResidencyAllocation.capability_deployment_id == deployment_id
        )
        if lock:
            query = query.with_for_update(skip_locked=skip_locked)
        return self.session.scalar(query)

    def deployment_residencies_for_sweep(
        self,
    ) -> list[tuple[CapabilityDeployment, ResidencyAllocation]]:
        """Every deployment with its residency, locked in one query; busy rows are skipped."""
        return [
            (deployment, residency)
            for deployment, residency in self.session.execute(
                select(CapabilityDeployment, ResidencyAllocation)
                .join(
                    ResidencyAllocation,
                    ResidencyAllocation.capability_deployment_id == CapabilityDeployment.id,
                )
                .order_by(CapabilityDeployment.created_at.desc())
                .with_for_update(of=ResidencyAllocation, skip_locked=True)
            )
        ]

    def node_residencies_to_reconcile(
        self,
        node_id: uuid.UUID,
        *,
        exclude_deployment_ids: set[uuid.UUID],
        other_than_worker: str | None = None,
    ) -> list[tuple[CapabilityDeployment, ResidencyAllocation]]:
        """Lock, in one query, the node's non-cold residencies a worker report must correct.

        A worker report used to read and lock every residency of the node one by one, about once a
        second, although nearly all of them are cold or already match the report. Only the rows
        that can change are returned, locked, in the order the per-row loop used.
        """
        query = (
            select(CapabilityDeployment, ResidencyAllocation)
            .join(
                ResidencyAllocation,
                ResidencyAllocation.capability_deployment_id == CapabilityDeployment.id,
            )
            .where(
                CapabilityDeployment.compute_node_id == node_id,
                ResidencyAllocation.state != "cold",
            )
            .order_by(CapabilityDeployment.created_at.desc())
            .with_for_update(of=ResidencyAllocation)
        )
        if exclude_deployment_ids:
            query = query.where(CapabilityDeployment.id.not_in(exclude_deployment_ids))
        if other_than_worker is not None:
            query = query.where(
                ResidencyAllocation.worker_instance_id.is_distinct_from(other_than_worker)
            )
        return [(deployment, residency) for deployment, residency in self.session.execute(query)]

    def accelerator_residencies(self, accelerator_id: uuid.UUID) -> list[ResidencyAllocation]:
        return list(
            self.session.scalars(
                select(ResidencyAllocation)
                .join(
                    CapabilityDeployment,
                    CapabilityDeployment.id == ResidencyAllocation.capability_deployment_id,
                )
                .where(CapabilityDeployment.accelerator_id == accelerator_id)
                .order_by(ResidencyAllocation.created_at)
            )
        )

    def client_by_name(self, name: str) -> ServiceClient | None:
        return self.session.scalar(select(ServiceClient).where(ServiceClient.name == name))

    def client(self, client_id: uuid.UUID) -> ServiceClient | None:
        return self.session.get(ServiceClient, client_id)

    def clients(self) -> list[ServiceClient]:
        return list(self.session.scalars(select(ServiceClient).order_by(ServiceClient.created_at)))

    def active_credential(self, client_id: uuid.UUID) -> ServiceCredential | None:
        return self.session.scalar(
            select(ServiceCredential).where(
                ServiceCredential.service_client_id == client_id,
                ServiceCredential.revoked_at.is_(None),
                ServiceCredential.superseded_at.is_(None),
            )
        )

    def credential_by_hash(
        self, secret_hash: str
    ) -> tuple[ServiceCredential, ServiceClient] | None:
        row = self.session.execute(
            select(ServiceCredential, ServiceClient)
            .join(ServiceClient, ServiceClient.id == ServiceCredential.service_client_id)
            .where(ServiceCredential.secret_hash == secret_hash)
        ).first()
        return (row[0], row[1]) if row else None

    def recent_request_count(self, client_id: uuid.UUID, since: datetime) -> int:
        return int(
            self.session.scalar(
                select(func.count(GatewayRequest.id)).where(
                    GatewayRequest.service_client_id == client_id,
                    GatewayRequest.created_at >= since,
                )
            )
            or 0
        )

    def active_client_requests(self, client_id: uuid.UUID) -> int:
        return int(
            self.session.scalar(
                select(func.count(GatewayRequest.id)).where(
                    GatewayRequest.service_client_id == client_id,
                    GatewayRequest.status.in_(("queued", "running")),
                )
            )
            or 0
        )

    def active_gateway_requests(self) -> int:
        return int(
            self.session.scalar(
                select(func.count(GatewayRequest.id)).where(
                    GatewayRequest.status.in_(("queued", "running"))
                )
            )
            or 0
        )

    def gateway_requests(self, limit: int = 100) -> list[GatewayRequest]:
        return list(
            self.session.scalars(
                select(GatewayRequest).order_by(GatewayRequest.created_at.desc()).limit(limit)
            )
        )

    def queued_job_count(self, deployment_id: uuid.UUID) -> int:
        return int(
            self.session.scalar(
                select(func.count(ServingJob.id)).where(
                    ServingJob.capability_deployment_id == deployment_id,
                    ServingJob.operation == "invoke",
                    ServingJob.status.in_(("queued", "running")),
                )
            )
            or 0
        )

    def job(self, job_id: uuid.UUID) -> ServingJob | None:
        return self.session.get(ServingJob, job_id)

    def job_by_key(self, key: str) -> ServingJob | None:
        return self.session.scalar(select(ServingJob).where(ServingJob.idempotency_key == key))

    def claimable_job(self, node_id: uuid.UUID, now: datetime) -> ServingJob | None:
        aging_cutoff = now - timedelta(minutes=5)
        priority_order = case(
            (ServingJob.priority == "production", 0),
            ((ServingJob.priority == "background") & (ServingJob.created_at < aging_cutoff), 1),
            (
                (ServingJob.priority.in_(("lab", "benchmark")))
                & (ServingJob.created_at < aging_cutoff),
                2,
            ),
            (ServingJob.priority == "interactive", 1),
            (ServingJob.priority == "background", 2),
            (ServingJob.priority.in_(("lab", "benchmark")), 3),
            else_=4,
        )
        return self.session.scalar(
            select(ServingJob)
            .where(
                ServingJob.compute_node_id == node_id,
                or_(
                    ServingJob.status == "queued",
                    (ServingJob.status == "running")
                    & ServingJob.lab_execution_run_id.is_(None)
                    & (ServingJob.lease_expires_at < now),
                ),
            )
            .order_by(priority_order, ServingJob.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )

    def active_leases(self, accelerator_id: uuid.UUID, now: datetime) -> list[ServingGpuLease]:
        return list(
            self.session.scalars(
                select(ServingGpuLease).where(
                    ServingGpuLease.accelerator_id == accelerator_id,
                    ServingGpuLease.state.in_(("pending", "granted", "active", "releasing")),
                    ServingGpuLease.expires_at > now,
                )
            )
        )

    def lease_for_request(self, request_id: uuid.UUID) -> ServingGpuLease | None:
        return self.session.scalar(
            select(ServingGpuLease).where(ServingGpuLease.request_id == request_id)
        )

    def expired_leases(self, now: datetime) -> list[ServingGpuLease]:
        return list(
            self.session.scalars(
                select(ServingGpuLease).where(
                    ServingGpuLease.state.in_(("pending", "granted", "active", "releasing")),
                    ServingGpuLease.expires_at <= now,
                )
            )
        )

    def claim_expired_lease(self, lease_id: uuid.UUID, now: datetime) -> bool:
        """Move one expired lease out of its held state; True only for the caller that did it.

        Concurrent reapers can select the same lease; the conditional update lets exactly one
        of them win, so only that one lowers the residency counter.
        """

        result = self.session.execute(
            update(ServingGpuLease)
            .where(
                ServingGpuLease.id == lease_id,
                ServingGpuLease.state.in_(("pending", "granted", "active", "releasing")),
            )
            .values(state="expired", released_at=now, failure_code="LEASE_TIMEOUT")
            .execution_options(synchronize_session=False)
        )
        return rows_affected(result) == 1

    def active_scheduler_policy(self) -> SchedulerPolicyRevision | None:
        return self.session.scalar(
            select(SchedulerPolicyRevision)
            .where(SchedulerPolicyRevision.active.is_(True))
            .order_by(SchedulerPolicyRevision.created_at.desc())
            .limit(1)
        )

    def scheduler_accelerator_state(
        self, accelerator_id: uuid.UUID
    ) -> SchedulerAcceleratorState | None:
        return self.session.scalar(
            select(SchedulerAcceleratorState).where(
                SchedulerAcceleratorState.accelerator_id == accelerator_id
            )
        )

    def placement_plans(self, limit: int = 100) -> list[PlacementPlanRecord]:
        return list(
            self.session.scalars(
                select(PlacementPlanRecord)
                .order_by(PlacementPlanRecord.created_at.desc())
                .limit(limit)
            )
        )

    def trim_placement_plans(self, keep: int) -> None:
        retained = (
            select(PlacementPlanRecord.id)
            .order_by(PlacementPlanRecord.created_at.desc())
            .limit(keep)
        )
        self.session.execute(
            delete(PlacementPlanRecord).where(PlacementPlanRecord.id.not_in(retained))
        )

    def co_residency_evidence(
        self, left_id: uuid.UUID, right_id: uuid.UUID
    ) -> CoResidencyEvidence | None:
        low, high = sorted((left_id, right_id), key=str)
        return self.session.scalar(
            select(CoResidencyEvidence).where(
                CoResidencyEvidence.left_deployment_id == low,
                CoResidencyEvidence.right_deployment_id == high,
            )
        )
