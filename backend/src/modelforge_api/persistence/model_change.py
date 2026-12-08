from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from modelforge_api.persistence.models import Base, IdMixin, TimestampMixin

MODEL_CHANGE_STATUSES = (
    "searching",
    "found",
    "source_checked",
    "downloaded",
    "ready_to_test",
    "tested",
    "comparison_available",
    "migration_required",
    "ready_to_activate",
    "active",
    "checked",
    "rolled_back",
    "rejected",
)


class ModelChangeCase(Base, IdMixin, TimestampMixin):
    """User-facing workflow shell that only references authoritative ModelForge evidence."""

    __tablename__ = "model_change_cases"
    __table_args__ = (
        sa.CheckConstraint("version >= 1", name="ck_model_change_case_version"),
        sa.CheckConstraint(
            "status IN (" + ",".join(repr(value) for value in MODEL_CHANGE_STATUSES) + ")",
            name="ck_model_change_case_status",
        ),
        sa.Index("ix_model_change_cases_binding", "project_binding_id"),
        sa.Index("ix_model_change_cases_status", "status"),
        sa.Index(
            "uq_model_change_cases_open_binding",
            "project_binding_id",
            unique=True,
            postgresql_where=sa.text("closed_at IS NULL"),
            sqlite_where=sa.text("closed_at IS NULL"),
        ),
    )

    project_binding_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("project_bindings.id", ondelete="RESTRICT"), nullable=False
    )
    current_deployment_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("capability_deployments.id", ondelete="RESTRICT"), nullable=False
    )
    candidate_model_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("models.id", ondelete="RESTRICT")
    )
    candidate_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("model_revisions.id", ondelete="RESTRICT")
    )
    candidate_artifact_set_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("artifact_sets.id", ondelete="RESTRICT")
    )
    candidate_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("capability_deployments.id", ondelete="RESTRICT")
    )
    discovery_assessment_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("discovery_candidate_assessments.id", ondelete="RESTRICT")
    )
    download_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("download_plans.id", ondelete="RESTRICT")
    )
    artifact_job_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("artifact_jobs.id", ondelete="RESTRICT")
    )
    selected_comparison_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("selected_model_comparisons.id", ondelete="RESTRICT")
    )
    migration_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("migration_plans.id", ondelete="RESTRICT")
    )
    lifecycle_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("lifecycle_promotion_plans.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(sa.String(32), nullable=False, default="searching")
    status_reason: Mapped[str] = mapped_column(sa.Text, nullable=False, default="")
    version: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=1)
    created_by: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    updated_by: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    context: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)
    activated_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    checked_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
