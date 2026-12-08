"""M7 first-class model comparisons and deterministic advisor evidence.

Revision ID: 20260825_0011
Revises: 20260825_0010
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260825_0011"
down_revision: str | None = "20260825_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_comparisons",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("capability_contract_id", sa.Uuid(), nullable=False),
        sa.Column("suite_revision_id", sa.Uuid(), nullable=False),
        sa.Column("current_run_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("candidates", sa.JSON(), nullable=False),
        sa.Column("comparability", sa.String(length=32), nullable=False),
        sa.Column("evidence_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["capability_contract_id"], ["capability_contracts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["suite_revision_id"], ["evaluation_suite_revisions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["current_run_id"], ["evaluation_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("evidence_fingerprint"),
    )
    op.create_index("ix_model_comparisons_project_id", "model_comparisons", ["project_id"])
    op.create_index("ix_model_comparisons_capability_contract_id", "model_comparisons", ["capability_contract_id"])
    op.create_index("ix_model_comparisons_suite_revision_id", "model_comparisons", ["suite_revision_id"])

    op.create_table(
        "advisor_policies",
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("required_evidence_level", sa.String(length=8), nullable=False),
        sa.Column("critical_regression_hard_block", sa.Boolean(), nullable=False),
        sa.Column("maximum_latency_p95_regression_ratio", sa.Float(), nullable=False),
        sa.Column("minimum_metric_deltas", sa.JSON(), nullable=False),
        sa.Column("require_verified_supply_chain", sa.Boolean(), nullable=False),
        sa.Column("require_runtime_fit", sa.Boolean(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
    )

    op.create_table(
        "advisor_recommendations",
        sa.Column("comparison_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("capability_contract_id", sa.Uuid(), nullable=False),
        sa.Column("policy_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_key", sa.String(length=128), nullable=False),
        sa.Column("current_deployment_id", sa.Uuid(), nullable=True),
        sa.Column("candidate_deployment_id", sa.Uuid(), nullable=True),
        sa.Column("current_embedding_space", sa.String(length=255), nullable=False),
        sa.Column("candidate_embedding_space", sa.String(length=255), nullable=True),
        sa.Column("verdict", sa.String(length=64), nullable=False),
        sa.Column("confidence", sa.String(length=16), nullable=False),
        sa.Column("evidence_level", sa.String(length=8), nullable=False),
        sa.Column("quality_deltas", sa.JSON(), nullable=False),
        sa.Column("latency_deltas", sa.JSON(), nullable=False),
        sa.Column("resource_deltas", sa.JSON(), nullable=False),
        sa.Column("migration_impact", sa.JSON(), nullable=False),
        sa.Column("security_state", sa.JSON(), nullable=False),
        sa.Column("key_improvements", sa.JSON(), nullable=False),
        sa.Column("blockers", sa.JSON(), nullable=False),
        sa.Column("policy_snapshot", sa.JSON(), nullable=False),
        sa.Column("evidence_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dismissed_by", sa.String(length=255), nullable=True),
        sa.Column("dismissal_reason", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["comparison_id"], ["model_comparisons.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["capability_contract_id"], ["capability_contracts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["policy_id"], ["advisor_policies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["current_deployment_id"], ["capability_deployments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_deployment_id"], ["capability_deployments.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("evidence_fingerprint"),
    )
    op.create_index("ix_advisor_recommendations_comparison_id", "advisor_recommendations", ["comparison_id"])
    op.create_index("ix_advisor_recommendations_project_id", "advisor_recommendations", ["project_id"])
    op.create_index("ix_advisor_recommendations_capability_contract_id", "advisor_recommendations", ["capability_contract_id"])
    op.create_index("ix_advisor_recommendations_verdict", "advisor_recommendations", ["verdict"])
    op.create_index("ix_advisor_recommendations_status", "advisor_recommendations", ["status"])


def downgrade() -> None:
    op.drop_table("advisor_recommendations")
    op.drop_table("advisor_policies")
    op.drop_table("model_comparisons")
