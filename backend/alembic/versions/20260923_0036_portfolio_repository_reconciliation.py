"""Persist secret-free repository observations and snapshot idempotency."""

import sqlalchemy as sa

from alembic import op

revision = "20260923_0036"
down_revision = "20260911_0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "portfolio_reconciliation_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_system", sa.String(length=16), nullable=False),
        sa.Column("snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("payload_digest", sa.String(length=64), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("stale_snapshot", sa.Boolean(), nullable=False),
        sa.Column("projects_created", sa.Integer(), nullable=False),
        sa.Column("repositories_created", sa.Integer(), nullable=False),
        sa.Column("repositories_updated", sa.Integer(), nullable=False),
        sa.Column("stale_observations", sa.Integer(), nullable=False),
        sa.Column("repositories_marked_stale", sa.Integer(), nullable=False),
        sa.Column("runtime_observations_updated", sa.Integer(), nullable=False),
        sa.Column("head_changes_review_required", sa.Integer(), nullable=False),
        sa.Column("head_changes_accepted", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_system", "snapshot_id", name="uq_portfolio_snapshot_identity"),
        sa.CheckConstraint("length(payload_digest) = 64", name="ck_portfolio_snapshot_digest_length"),
        sa.CheckConstraint(
            "projects_created >= 0 AND repositories_created >= 0 "
            "AND repositories_updated >= 0 AND stale_observations >= 0 "
            "AND repositories_marked_stale >= 0 AND runtime_observations_updated >= 0 "
            "AND head_changes_review_required >= 0 AND head_changes_accepted >= 0",
            name="ck_portfolio_snapshot_counts_nonnegative",
        ),
    )
    op.create_index(
        "ix_portfolio_snapshot_source_observed",
        "portfolio_reconciliation_runs",
        ["source_system", "complete", "observed_at"],
    )
    op.create_table(
        "portfolio_repository_observations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("project_key", sa.String(length=128), nullable=True),
        sa.Column("source_system", sa.String(length=16), nullable=False),
        sa.Column("external_repository_id", sa.String(length=128), nullable=False),
        sa.Column("slug", sa.String(length=255), nullable=False),
        sa.Column("default_branch", sa.String(length=255), nullable=False),
        sa.Column("head_sha", sa.String(length=40), nullable=False),
        sa.Column("classification", sa.String(length=32), nullable=False),
        sa.Column("code_evidence", sa.JSON(), nullable=False),
        sa.Column("runtime_evidence", sa.JSON(), nullable=False),
        sa.Column("source_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("source_snapshot_digest", sa.String(length=64), nullable=False),
        sa.Column("pending_head_sha", sa.String(length=40), nullable=True),
        sa.Column("pending_default_branch", sa.String(length=255), nullable=True),
        sa.Column("pending_project_key", sa.String(length=128), nullable=True),
        sa.Column("pending_classification", sa.String(length=32), nullable=True),
        sa.Column("pending_code_evidence", sa.JSON(), nullable=True),
        sa.Column("pending_observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pending_snapshot_id", sa.String(length=128), nullable=True),
        sa.Column("pending_snapshot_digest", sa.String(length=64), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stale_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_system", "external_repository_id", name="uq_portfolio_repo_external_id"
        ),
        sa.UniqueConstraint(
            "source_system", "project_key", name="uq_portfolio_source_project_key"
        ),
        sa.UniqueConstraint("project_id", name="uq_portfolio_repository_project_id"),
        sa.CheckConstraint("length(head_sha) = 40", name="ck_portfolio_repo_head_sha_length"),
        sa.CheckConstraint(
            "pending_head_sha IS NULL OR length(pending_head_sha) = 40",
            name="ck_portfolio_repo_pending_sha_length",
        ),
        sa.CheckConstraint(
            "classification IN ('local_model', 'hosted_model', 'gateway', 'mixed', "
            "'model_management', 'runtime_observer', 'non_ai', 'unknown')",
            name="ck_portfolio_repo_classification",
        ),
    )
    op.create_index(
        "ix_portfolio_repository_observations_project_id",
        "portfolio_repository_observations",
        ["project_id"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    runs = sa.table("portfolio_reconciliation_runs", sa.column("id"))
    repositories = sa.table("portfolio_repository_observations", sa.column("id"))
    if bind.scalar(sa.select(sa.func.count()).select_from(runs)) or bind.scalar(
        sa.select(sa.func.count()).select_from(repositories)
    ):
        raise RuntimeError(
            "portfolio reconciliation history exists; restore the pre-migration backup instead."
        )
    op.drop_index(
        "ix_portfolio_repository_observations_project_id",
        table_name="portfolio_repository_observations",
    )
    op.drop_table("portfolio_repository_observations")
    op.drop_index(
        "ix_portfolio_snapshot_source_observed", table_name="portfolio_reconciliation_runs"
    )
    op.drop_table("portfolio_reconciliation_runs")
