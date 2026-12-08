"""Add the user-facing model replacement case without duplicating lifecycle truth."""

import sqlalchemy as sa

from alembic import op

revision = "20260911_0035"
down_revision = "20260910_0034"
branch_labels = None
depends_on = None


STATUSES = (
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


def upgrade() -> None:
    op.create_table(
        "model_change_cases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_binding_id", sa.Uuid(), nullable=False),
        sa.Column("current_deployment_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_model_id", sa.Uuid(), nullable=True),
        sa.Column("candidate_revision_id", sa.Uuid(), nullable=True),
        sa.Column("candidate_artifact_set_id", sa.Uuid(), nullable=True),
        sa.Column("candidate_deployment_id", sa.Uuid(), nullable=True),
        sa.Column("discovery_assessment_id", sa.Uuid(), nullable=True),
        sa.Column("download_plan_id", sa.Uuid(), nullable=True),
        sa.Column("artifact_job_id", sa.Uuid(), nullable=True),
        sa.Column("selected_comparison_id", sa.Uuid(), nullable=True),
        sa.Column("migration_plan_id", sa.Uuid(), nullable=True),
        sa.Column("lifecycle_plan_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="searching"),
        sa.Column("status_reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("updated_by", sa.String(length=255), nullable=False),
        sa.Column("context", sa.JSON(), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_binding_id"], ["project_bindings.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["current_deployment_id"], ["capability_deployments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_model_id"], ["models.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_revision_id"], ["model_revisions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_artifact_set_id"], ["artifact_sets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_deployment_id"], ["capability_deployments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["discovery_assessment_id"], ["discovery_candidate_assessments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["download_plan_id"], ["download_plans.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["artifact_job_id"], ["artifact_jobs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["selected_comparison_id"], ["selected_model_comparisons.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["migration_plan_id"], ["migration_plans.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["lifecycle_plan_id"], ["lifecycle_promotion_plans.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("version >= 1", name="ck_model_change_case_version"),
        sa.CheckConstraint(
            "status IN (" + ",".join(repr(value) for value in STATUSES) + ")",
            name="ck_model_change_case_status",
        ),
    )
    op.create_index("ix_model_change_cases_binding", "model_change_cases", ["project_binding_id"])
    op.create_index("ix_model_change_cases_status", "model_change_cases", ["status"])
    op.create_index(
        "uq_model_change_cases_open_binding",
        "model_change_cases",
        ["project_binding_id"],
        unique=True,
        postgresql_where=sa.text("closed_at IS NULL"),
        sqlite_where=sa.text("closed_at IS NULL"),
    )


def downgrade() -> None:
    changes = sa.table("model_change_cases", sa.column("id"))
    if op.get_bind().scalar(sa.select(sa.func.count()).select_from(changes)):
        raise RuntimeError("Model change cases exist; restore the pre-migration backup instead.")
    op.drop_index("uq_model_change_cases_open_binding", table_name="model_change_cases")
    op.drop_index("ix_model_change_cases_status", table_name="model_change_cases")
    op.drop_index("ix_model_change_cases_binding", table_name="model_change_cases")
    op.drop_table("model_change_cases")
