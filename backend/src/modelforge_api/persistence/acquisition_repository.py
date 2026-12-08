from __future__ import annotations

import uuid
from datetime import datetime
from typing import TypeVar

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from modelforge_api.persistence.models import (
    ArtifactInspection,
    ArtifactJob,
    ArtifactSet,
    DownloadPlan,
    DownloadPlanFile,
    UpstreamFile,
    UpstreamSnapshot,
)

T = TypeVar("T")


class AcquisitionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, entity: T) -> T:
        self.session.add(entity)
        self.session.flush()
        return entity

    def latest_snapshot(self, model_id: uuid.UUID) -> UpstreamSnapshot | None:
        return self.session.scalar(
            select(UpstreamSnapshot)
            .where(UpstreamSnapshot.model_id == model_id)
            .order_by(UpstreamSnapshot.observed_at.desc(), UpstreamSnapshot.id.desc())
            .limit(1)
        )

    def snapshot(self, snapshot_id: uuid.UUID) -> UpstreamSnapshot | None:
        return self.session.get(UpstreamSnapshot, snapshot_id)

    def files(self, snapshot_id: uuid.UUID) -> list[UpstreamFile]:
        return list(
            self.session.scalars(
                select(UpstreamFile)
                .where(UpstreamFile.snapshot_id == snapshot_id)
                .order_by(UpstreamFile.path)
            )
        )

    def artifact_set(self, artifact_set_id: uuid.UUID) -> ArtifactSet | None:
        return self.session.get(ArtifactSet, artifact_set_id)

    def artifact_set_for_variant(self, revision_id: uuid.UUID, variant: str) -> ArtifactSet | None:
        return self.session.scalar(
            select(ArtifactSet).where(
                ArtifactSet.revision_id == revision_id, ArtifactSet.variant_key == variant
            )
        )

    def artifact_sets(self, revision_id: uuid.UUID) -> list[ArtifactSet]:
        return list(
            self.session.scalars(
                select(ArtifactSet)
                .where(ArtifactSet.revision_id == revision_id)
                .order_by(ArtifactSet.variant_key)
            )
        )

    def plan(self, plan_id: uuid.UUID) -> DownloadPlan | None:
        return self.session.get(DownloadPlan, plan_id)

    def plan_by_key(self, key: str) -> DownloadPlan | None:
        return self.session.scalar(select(DownloadPlan).where(DownloadPlan.idempotency_key == key))

    def plan_files(self, plan_id: uuid.UUID) -> list[DownloadPlanFile]:
        return list(
            self.session.scalars(
                select(DownloadPlanFile)
                .where(DownloadPlanFile.plan_id == plan_id)
                .order_by(DownloadPlanFile.ordinal)
            )
        )

    def job(self, job_id: uuid.UUID) -> ArtifactJob | None:
        return self.session.get(ArtifactJob, job_id)

    def job_for_plan(self, plan_id: uuid.UUID) -> ArtifactJob | None:
        return self.session.scalar(select(ArtifactJob).where(ArtifactJob.plan_id == plan_id))

    def jobs(self, limit: int = 100) -> list[ArtifactJob]:
        return list(
            self.session.scalars(
                select(ArtifactJob).order_by(ArtifactJob.created_at.desc()).limit(limit)
            )
        )

    def claimable_job(self, node_id: uuid.UUID, now: datetime) -> ArtifactJob | None:
        return self.session.scalar(
            select(ArtifactJob)
            .where(
                ArtifactJob.compute_node_id == node_id,
                ArtifactJob.cancel_requested.is_(False),
                or_(
                    ArtifactJob.status == "queued",
                    (ArtifactJob.status.in_(("claimed", "downloading", "verifying", "promoting")))
                    & (ArtifactJob.lease_expires_at < now),
                ),
            )
            .order_by(ArtifactJob.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )

    def inspections(self, job_id: uuid.UUID) -> list[ArtifactInspection]:
        return list(
            self.session.scalars(
                select(ArtifactInspection)
                .where(ArtifactInspection.job_id == job_id)
                .order_by(ArtifactInspection.file_path, ArtifactInspection.inspection_type)
            )
        )
