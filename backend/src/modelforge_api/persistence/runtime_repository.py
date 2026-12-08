from __future__ import annotations

import uuid
from datetime import datetime
from typing import TypeVar

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from modelforge_api.persistence.models import (
    Accelerator,
    ArtifactLocation,
    ArtifactSet,
    ArtifactSetMember,
    ComputeNode,
    DeploymentCandidate,
    ExecutionApproval,
    Model,
    ModelArtifact,
    ModelRevision,
    RuntimeCompatibilityAssessment,
    RuntimeEnvironment,
    RuntimeProbe,
    RuntimeProbeMetric,
    RuntimeProfile,
    StorageRoot,
)

T = TypeVar("T")


class RuntimeRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, entity: T) -> T:
        self.session.add(entity)
        self.session.flush()
        return entity

    def environment(self, environment_id: uuid.UUID) -> RuntimeEnvironment | None:
        return self.session.get(RuntimeEnvironment, environment_id)

    def environment_by_fingerprint(self, fingerprint: str) -> RuntimeEnvironment | None:
        return self.session.scalar(
            select(RuntimeEnvironment).where(RuntimeEnvironment.fingerprint == fingerprint)
        )

    def environments(self) -> list[RuntimeEnvironment]:
        return list(
            self.session.scalars(
                select(RuntimeEnvironment).order_by(RuntimeEnvironment.created_at.desc())
            )
        )

    def profile(self, profile_id: uuid.UUID) -> RuntimeProfile | None:
        return self.session.get(RuntimeProfile, profile_id)

    def profile_by_fingerprint(self, fingerprint: str) -> RuntimeProfile | None:
        return self.session.scalar(
            select(RuntimeProfile).where(RuntimeProfile.fingerprint == fingerprint)
        )

    def profiles(self) -> list[RuntimeProfile]:
        return list(
            self.session.scalars(select(RuntimeProfile).order_by(RuntimeProfile.created_at.desc()))
        )

    def artifact_set(self, artifact_set_id: uuid.UUID) -> ArtifactSet | None:
        return self.session.get(ArtifactSet, artifact_set_id)

    def revision(self, revision_id: uuid.UUID) -> ModelRevision | None:
        return self.session.get(ModelRevision, revision_id)

    def model(self, model_id: uuid.UUID) -> Model | None:
        return self.session.get(Model, model_id)

    def set_artifacts(
        self, artifact_set_id: uuid.UUID
    ) -> list[tuple[ArtifactSetMember, ModelArtifact]]:
        rows = self.session.execute(
            select(ArtifactSetMember, ModelArtifact)
            .join(ModelArtifact, ModelArtifact.id == ArtifactSetMember.artifact_id)
            .where(ArtifactSetMember.artifact_set_id == artifact_set_id)
            .order_by(ArtifactSetMember.ordinal)
        )
        return [(member, artifact) for member, artifact in rows]

    def artifact_locations(self, artifact_ids: list[uuid.UUID]) -> list[ArtifactLocation]:
        if not artifact_ids:
            return []
        return list(
            self.session.scalars(
                select(ArtifactLocation).where(ArtifactLocation.artifact_id.in_(artifact_ids))
            )
        )

    def storage_root(self, root_id: uuid.UUID) -> StorageRoot | None:
        return self.session.get(StorageRoot, root_id)

    def node(self, node_id: uuid.UUID) -> ComputeNode | None:
        return self.session.get(ComputeNode, node_id)

    def accelerators(self, node_id: uuid.UUID) -> list[Accelerator]:
        return list(
            self.session.scalars(
                select(Accelerator).where(
                    Accelerator.compute_node_id == node_id,
                    Accelerator.status == "active",
                )
            )
        )

    def assessment(self, assessment_id: uuid.UUID) -> RuntimeCompatibilityAssessment | None:
        return self.session.get(RuntimeCompatibilityAssessment, assessment_id)

    def assessments(self) -> list[RuntimeCompatibilityAssessment]:
        return list(
            self.session.scalars(
                select(RuntimeCompatibilityAssessment).order_by(
                    RuntimeCompatibilityAssessment.created_at.desc()
                )
            )
        )

    def approval(self, approval_id: uuid.UUID) -> ExecutionApproval | None:
        return self.session.get(ExecutionApproval, approval_id)

    def approvals(self, artifact_set_id: uuid.UUID | None = None) -> list[ExecutionApproval]:
        query = select(ExecutionApproval).order_by(ExecutionApproval.approved_at.desc())
        if artifact_set_id:
            query = query.where(ExecutionApproval.artifact_set_id == artifact_set_id)
        return list(self.session.scalars(query))

    def probe(self, probe_id: uuid.UUID) -> RuntimeProbe | None:
        return self.session.get(RuntimeProbe, probe_id)

    def probe_by_key(self, key: str) -> RuntimeProbe | None:
        return self.session.scalar(select(RuntimeProbe).where(RuntimeProbe.idempotency_key == key))

    def probes(self) -> list[RuntimeProbe]:
        return list(
            self.session.scalars(select(RuntimeProbe).order_by(RuntimeProbe.created_at.desc()))
        )

    def claimable_probe(self, node_id: uuid.UUID, now: datetime) -> RuntimeProbe | None:
        return self.session.scalar(
            select(RuntimeProbe)
            .where(
                RuntimeProbe.compute_node_id == node_id,
                RuntimeProbe.cancel_requested.is_(False),
                or_(
                    RuntimeProbe.status == "queued",
                    RuntimeProbe.status.in_(
                        ("preparing", "loading", "healthchecking", "ready", "unloading")
                    )
                    & (RuntimeProbe.lease_expires_at < now),
                ),
            )
            .order_by(RuntimeProbe.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )

    def candidate_for_probe(self, probe_id: uuid.UUID) -> DeploymentCandidate | None:
        return self.session.scalar(
            select(DeploymentCandidate).where(DeploymentCandidate.runtime_probe_id == probe_id)
        )

    def candidate(self, candidate_id: uuid.UUID) -> DeploymentCandidate | None:
        return self.session.get(DeploymentCandidate, candidate_id)

    def candidates(self) -> list[DeploymentCandidate]:
        return list(
            self.session.scalars(
                select(DeploymentCandidate).order_by(DeploymentCandidate.created_at.desc())
            )
        )

    def metrics(self, probe_id: uuid.UUID) -> list[RuntimeProbeMetric]:
        return list(
            self.session.scalars(
                select(RuntimeProbeMetric)
                .where(RuntimeProbeMetric.runtime_probe_id == probe_id)
                .order_by(RuntimeProbeMetric.observed_at)
            )
        )
