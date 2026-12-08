"""Bind persisted benchmark evidence to authenticated capability runs."""

import sqlalchemy as sa

from alembic import op

revision = "20260924_0039"
down_revision = "20260924_0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        # SQLite cannot ALTER TABLE to add the FK/check/unique constraints. Alembic's batch
        # recreation preserves historical benchmark rows and their indexes.
        with op.batch_alter_table("benchmark_runs", recreate="always") as batch:
            batch.alter_column("deployment_id", existing_type=sa.Uuid(), nullable=True)
            batch.add_column(sa.Column("capability_deployment_id", sa.Uuid(), nullable=True))
            batch.add_column(sa.Column("target_snapshot", sa.JSON(), nullable=True))
            batch.add_column(sa.Column("actor_subject", sa.String(255), nullable=True))
            batch.add_column(sa.Column("idempotency_key", sa.String(128), nullable=True))
            batch.add_column(sa.Column("request_fingerprint", sa.String(64), nullable=True))
            batch.add_column(sa.Column("failure_code", sa.String(64), nullable=True))
            batch.add_column(sa.Column("cancellation_requested_at", sa.DateTime(timezone=True)))
            batch.add_column(
                sa.Column(
                    "created_at",
                    sa.DateTime(timezone=True),
                    server_default=sa.func.now(),
                    nullable=False,
                )
            )
            batch.add_column(
                sa.Column("generation", sa.Integer(), server_default="1", nullable=False)
            )
            batch.create_foreign_key(
                "fk_benchmark_runs_capability_deployment",
                "capability_deployments",
                ["capability_deployment_id"],
                ["id"],
                ondelete="RESTRICT",
            )
            batch.create_check_constraint(
                "ck_benchmark_runs_operator_identity",
                "(actor_subject IS NULL AND idempotency_key IS NULL AND "
                "request_fingerprint IS NULL AND capability_deployment_id IS NULL) OR "
                "(actor_subject IS NOT NULL AND idempotency_key IS NOT NULL AND "
                "request_fingerprint IS NOT NULL AND capability_deployment_id IS NOT NULL)",
            )
            batch.create_unique_constraint(
                "uq_benchmark_runs_actor_idempotency", ["actor_subject", "idempotency_key"]
            )
    else:
        op.alter_column("benchmark_runs", "deployment_id", existing_type=sa.Uuid(), nullable=True)
        op.add_column(
            "benchmark_runs", sa.Column("capability_deployment_id", sa.Uuid(), nullable=True)
        )
        op.add_column("benchmark_runs", sa.Column("target_snapshot", sa.JSON(), nullable=True))
        op.add_column("benchmark_runs", sa.Column("actor_subject", sa.String(255), nullable=True))
        op.add_column("benchmark_runs", sa.Column("idempotency_key", sa.String(128), nullable=True))
        op.add_column(
            "benchmark_runs", sa.Column("request_fingerprint", sa.String(64), nullable=True)
        )
        op.add_column("benchmark_runs", sa.Column("failure_code", sa.String(64), nullable=True))
        op.add_column(
            "benchmark_runs", sa.Column("cancellation_requested_at", sa.DateTime(timezone=True))
        )
        op.add_column(
            "benchmark_runs",
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
        op.add_column(
            "benchmark_runs",
            sa.Column("generation", sa.Integer(), server_default="1", nullable=False),
        )
        op.create_foreign_key(
            "fk_benchmark_runs_capability_deployment",
            "benchmark_runs",
            "capability_deployments",
            ["capability_deployment_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_check_constraint(
            "ck_benchmark_runs_operator_identity",
            "benchmark_runs",
            "(actor_subject IS NULL AND idempotency_key IS NULL AND "
            "request_fingerprint IS NULL AND capability_deployment_id IS NULL) OR "
            "(actor_subject IS NOT NULL AND idempotency_key IS NOT NULL AND "
            "request_fingerprint IS NOT NULL AND capability_deployment_id IS NOT NULL)",
        )
        op.create_unique_constraint(
            "uq_benchmark_runs_actor_idempotency",
            "benchmark_runs",
            ["actor_subject", "idempotency_key"],
        )
    op.create_index("ix_benchmark_runs_actor_subject", "benchmark_runs", ["actor_subject"])
    op.create_index(
        "ix_benchmark_runs_capability_deployment_completed",
        "benchmark_runs",
        ["capability_deployment_id", "completed_at"],
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("REVOKE DELETE, TRUNCATE ON benchmark_runs FROM modelforge_runtime")
        op.execute("GRANT SELECT, INSERT, UPDATE ON benchmark_runs TO modelforge_runtime")


def downgrade() -> None:
    bind = op.get_bind()
    benchmark_runs = sa.table("benchmark_runs", sa.column("actor_subject", sa.String()))
    operator_history = bind.scalar(
        sa.select(sa.func.count())
        .select_from(benchmark_runs)
        .where(benchmark_runs.c.actor_subject.is_not(None))
    )
    if operator_history:
        raise RuntimeError(
            "Operator benchmark history exists; restore the pre-migration backup instead of deleting it."
        )
    op.drop_index("ix_benchmark_runs_capability_deployment_completed", table_name="benchmark_runs")
    op.drop_index("ix_benchmark_runs_actor_subject", table_name="benchmark_runs")
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("benchmark_runs", recreate="always") as batch:
            batch.drop_constraint("uq_benchmark_runs_actor_idempotency", type_="unique")
            batch.drop_constraint("ck_benchmark_runs_operator_identity", type_="check")
            batch.drop_constraint("fk_benchmark_runs_capability_deployment", type_="foreignkey")
            for column in (
                "generation",
                "created_at",
                "cancellation_requested_at",
                "request_fingerprint",
                "failure_code",
                "idempotency_key",
                "actor_subject",
                "target_snapshot",
                "capability_deployment_id",
            ):
                batch.drop_column(column)
            batch.alter_column("deployment_id", existing_type=sa.Uuid(), nullable=False)
    else:
        op.drop_constraint("uq_benchmark_runs_actor_idempotency", "benchmark_runs", type_="unique")
        op.drop_constraint("ck_benchmark_runs_operator_identity", "benchmark_runs", type_="check")
        op.drop_constraint(
            "fk_benchmark_runs_capability_deployment", "benchmark_runs", type_="foreignkey"
        )
        for column in (
            "generation",
            "created_at",
            "cancellation_requested_at",
            "request_fingerprint",
            "failure_code",
            "idempotency_key",
            "actor_subject",
            "target_snapshot",
            "capability_deployment_id",
        ):
            op.drop_column("benchmark_runs", column)
        op.alter_column("benchmark_runs", "deployment_id", existing_type=sa.Uuid(), nullable=False)
