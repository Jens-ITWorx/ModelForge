"""Backport creative.cpu.resource@1 coordination onto the live 0032 schema baseline.

Revision ID: 20260909_0032a
Revises: 20260909_0032

This single revision creates exactly the schema that the main line creates in two steps:
``20261012_0045_external_creative_cpu_coordination`` (pools, resources, allocations,
completions) followed by ``20261013_0046_creative_cpu_runtime_identity`` (seven runtime and
model identity columns on completions, appended in the same order). It touches no GPU table.

The identifier deliberately sorts between ``20260909_0032`` and ``20260909_0033`` so every
date-ordered comparison (``release.schema_compatibility``, fingerprint schema gates) places it
after the live baseline and before every main-line revision. Forward compatibility with the
main line is described in ``docs/quality/CREATIVE_CPU_BACKPORT.md``: the main line adopts this
revision as an additional parent of 0045, and 0045/0046 become guarded no-ops, so a later
upgrade never creates these tables twice.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260909_0032a"
down_revision: str | None = "20260909_0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "external_creative_cpu_pools",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("compute_node_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=32), nullable=False),
        sa.Column("approved", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("allocatable_cpu_millicores", sa.BigInteger(), nullable=False),
        sa.Column("allocatable_ram_bytes", sa.BigInteger(), nullable=False),
        sa.Column("max_ttl_seconds", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "allocatable_cpu_millicores > 0", name="ck_external_creative_cpu_pool_cpu_positive"
        ),
        sa.CheckConstraint(
            "allocatable_ram_bytes > 0", name="ck_external_creative_cpu_pool_ram_positive"
        ),
        sa.CheckConstraint(
            "max_ttl_seconds >= 30 AND max_ttl_seconds <= 3600",
            name="ck_external_creative_cpu_pool_ttl",
        ),
        sa.ForeignKeyConstraint(["compute_node_id"], ["compute_nodes.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "compute_node_id", "environment", name="uq_external_creative_cpu_pool_node_env"
        ),
    )
    op.create_index(
        "ix_external_creative_cpu_pools_compute_node_id",
        "external_creative_cpu_pools",
        ["compute_node_id"],
    )
    op.create_table(
        "external_creative_cpu_resources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("pool_id", sa.Uuid(), nullable=False),
        sa.Column("resource_ref", sa.String(length=255), nullable=False),
        sa.Column("workload", sa.String(length=32), nullable=False),
        sa.Column("provider_resource_id", sa.String(length=128), nullable=False),
        sa.Column("approved", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["pool_id"], ["external_creative_cpu_pools.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "resource_ref",
            "workload",
            "provider_resource_id",
            name="uq_external_creative_cpu_resource_binding",
        ),
    )
    op.create_index(
        "ix_external_creative_cpu_resources_pool_id",
        "external_creative_cpu_resources",
        ["pool_id"],
    )
    op.create_index(
        "ix_external_creative_cpu_resources_project_id",
        "external_creative_cpu_resources",
        ["project_id"],
    )
    op.create_index(
        "ix_external_creative_cpu_resources_project",
        "external_creative_cpu_resources",
        ["project_id", "approved"],
    )
    op.create_table(
        "external_creative_cpu_allocations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("service_client_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("pool_id", sa.Uuid(), nullable=False),
        sa.Column("resource_id", sa.Uuid(), nullable=False),
        sa.Column("compute_node_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_sha256", sa.String(length=64), nullable=False),
        sa.Column("installation_id", sa.String(length=120), nullable=False),
        sa.Column("provider_execution_id", sa.String(length=128), nullable=False),
        sa.Column("workload", sa.String(length=32), nullable=False),
        sa.Column("resource_ref", sa.String(length=255), nullable=False),
        sa.Column("provider_resource_id", sa.String(length=128), nullable=False),
        sa.Column("requested_cpu_millicores", sa.BigInteger(), nullable=False),
        sa.Column("requested_ram_bytes", sa.BigInteger(), nullable=False),
        sa.Column("priority", sa.String(length=32), nullable=False),
        sa.Column("ttl_seconds", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("decision_code", sa.String(length=64), nullable=False),
        sa.Column("decision_evidence", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("uncertain_at", sa.DateTime(timezone=True)),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "requested_cpu_millicores > 0", name="ck_external_creative_cpu_request_cpu_positive"
        ),
        sa.CheckConstraint(
            "requested_ram_bytes > 0", name="ck_external_creative_cpu_request_ram_positive"
        ),
        sa.CheckConstraint(
            "ttl_seconds >= 30 AND ttl_seconds <= 3600",
            name="ck_external_creative_cpu_request_ttl",
        ),
        sa.ForeignKeyConstraint(["compute_node_id"], ["compute_nodes.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["pool_id"], ["external_creative_cpu_pools.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["resource_id"], ["external_creative_cpu_resources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["service_client_id"], ["service_clients.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "service_client_id",
            "idempotency_key",
            name="uq_external_creative_cpu_allocation_idempotency",
        ),
        sa.UniqueConstraint(
            "service_client_id",
            "provider_execution_id",
            name="uq_external_creative_cpu_provider_execution",
        ),
    )
    for column in (
        "service_client_id",
        "project_id",
        "pool_id",
        "resource_id",
        "compute_node_id",
        "request_id",
        "state",
        "expires_at",
    ):
        op.create_index(
            f"ix_external_creative_cpu_allocations_{column}",
            "external_creative_cpu_allocations",
            [column],
        )
    op.create_table(
        "external_creative_cpu_completions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("allocation_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("provider_execution_id", sa.String(length=128), nullable=False),
        sa.Column("tool", sa.String(length=32), nullable=False),
        sa.Column("tool_version", sa.String(length=128), nullable=False),
        sa.Column("command_sha256", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("exit_code", sa.Integer(), nullable=False),
        sa.Column("input_sha256", sa.String(length=64), nullable=False),
        sa.Column("output_sha256", sa.String(length=64)),
        sa.Column("observed_peak_ram_bytes", sa.BigInteger(), nullable=False),
        sa.Column("evidence_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        # Main-line 20261013_0046 appends these seven columns in exactly this order.
        sa.Column("runtime", sa.String(32), server_default="native", nullable=False),
        sa.Column("python_version", sa.String(64)),
        sa.Column("pytorch_version", sa.String(64)),
        sa.Column("execution_device", sa.String(16)),
        sa.Column("model_id", sa.String(128)),
        sa.Column("model_revision", sa.String(128)),
        sa.Column("model_artifact_sha256", sa.String(64)),
        sa.CheckConstraint(
            "observed_peak_ram_bytes > 0", name="ck_external_creative_cpu_peak_ram_positive"
        ),
        sa.ForeignKeyConstraint(
            ["allocation_id"], ["external_creative_cpu_allocations.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "allocation_id", name="uq_external_creative_cpu_completion_allocation"
        ),
    )
    op.create_index(
        "ix_external_creative_cpu_completions_allocation_id",
        "external_creative_cpu_completions",
        ["allocation_id"],
    )


def downgrade() -> None:
    # Allocations and completions are durable receipts. A rollback must never discard them
    # silently; restore the verified pre-upgrade pg_dump instead when receipts exist.
    connection = op.get_bind()
    receipts = connection.scalar(
        sa.text(
            "SELECT (SELECT count(*) FROM external_creative_cpu_allocations) "
            "+ (SELECT count(*) FROM external_creative_cpu_completions)"
        )
    )
    if receipts:
        raise RuntimeError(
            "downgrade would discard creative CPU allocation or completion receipts; "
            "restore the verified pre-upgrade database dump instead"
        )
    op.drop_index(
        "ix_external_creative_cpu_completions_allocation_id",
        table_name="external_creative_cpu_completions",
    )
    op.drop_table("external_creative_cpu_completions")
    for column in reversed(
        (
            "service_client_id",
            "project_id",
            "pool_id",
            "resource_id",
            "compute_node_id",
            "request_id",
            "state",
            "expires_at",
        )
    ):
        op.drop_index(
            f"ix_external_creative_cpu_allocations_{column}",
            table_name="external_creative_cpu_allocations",
        )
    op.drop_table("external_creative_cpu_allocations")
    op.drop_index(
        "ix_external_creative_cpu_resources_project",
        table_name="external_creative_cpu_resources",
    )
    op.drop_index(
        "ix_external_creative_cpu_resources_project_id",
        table_name="external_creative_cpu_resources",
    )
    op.drop_index(
        "ix_external_creative_cpu_resources_pool_id",
        table_name="external_creative_cpu_resources",
    )
    op.drop_table("external_creative_cpu_resources")
    op.drop_index(
        "ix_external_creative_cpu_pools_compute_node_id",
        table_name="external_creative_cpu_pools",
    )
    op.drop_table("external_creative_cpu_pools")
