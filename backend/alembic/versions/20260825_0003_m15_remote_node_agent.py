"""M1.5 remote compute node agent.

Revision ID: 20260825_0003
Revises: 20260824_0002
"""

import sqlalchemy as sa

from alembic import op

revision = "20260825_0003"
down_revision = "20260824_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for column in (
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("role", sa.String(64)),
        sa.Column("labels", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("production_eligible", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("lab_eligible", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("benchmark_eligible", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "observation_source",
            sa.String(32),
            nullable=False,
            server_default="local_control_plane",
        ),
        sa.Column("liveness_state", sa.String(32), nullable=False, server_default="offline"),
        sa.Column("agent_protocol_version", sa.Integer()),
        sa.Column("agent_capabilities", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("agent_started_at", sa.DateTime(timezone=True)),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("last_inventory_received_at", sa.DateTime(timezone=True)),
        sa.Column("last_inventory_observed_at", sa.DateTime(timezone=True)),
        sa.Column("last_telemetry_received_at", sa.DateTime(timezone=True)),
        sa.Column("last_telemetry_observed_at", sa.DateTime(timezone=True)),
        sa.Column("last_connection_error", sa.Text()),
        sa.Column("inventory_sequence", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("telemetry_sequence", sa.BigInteger(), nullable=False, server_default="0"),
    ):
        op.add_column("compute_nodes", column)

    for table in (
        "host_telemetry_latest",
        "accelerator_telemetry_latest",
        "storage_volume_states",
    ):
        op.add_column(table, sa.Column("received_at", sa.DateTime(timezone=True)))
    for column in (
        sa.Column("observation_sequence", sa.BigInteger()),
        sa.Column("observed_at", sa.DateTime(timezone=True)),
        sa.Column("received_at", sa.DateTime(timezone=True)),
    ):
        op.add_column("hardware_inventory_runs", column)

    op.create_table(
        "node_enrollments",
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("scope", sa.String(64), nullable=False),
        sa.Column("requested_metadata", sa.JSON(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "enrolled_node_id",
            sa.Uuid(),
            sa.ForeignKey("compute_nodes.id", ondelete="SET NULL"),
        ),
        sa.Column("id", sa.Uuid(), primary_key=True),
    )
    op.create_index("ix_node_enrollments_expires_at", "node_enrollments", ["expires_at"])
    op.create_index(
        "ix_node_enrollments_enrolled_node_id", "node_enrollments", ["enrolled_node_id"]
    )
    op.create_table(
        "node_credentials",
        sa.Column(
            "compute_node_id",
            sa.Uuid(),
            sa.ForeignKey("compute_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("secret_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("scope", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("id", sa.Uuid(), primary_key=True),
    )
    op.create_index("ix_node_credentials_compute_node_id", "node_credentials", ["compute_node_id"])
    op.create_index(
        "uq_active_node_credential",
        "node_credentials",
        ["compute_node_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
        sqlite_where=sa.text("revoked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("node_credentials")
    op.drop_table("node_enrollments")
    for column in ("received_at", "observed_at", "observation_sequence"):
        op.drop_column("hardware_inventory_runs", column)
    for table in (
        "storage_volume_states",
        "accelerator_telemetry_latest",
        "host_telemetry_latest",
    ):
        op.drop_column(table, "received_at")
    for column in (
        "telemetry_sequence",
        "inventory_sequence",
        "last_connection_error",
        "last_telemetry_observed_at",
        "last_telemetry_received_at",
        "last_inventory_observed_at",
        "last_inventory_received_at",
        "last_heartbeat_at",
        "agent_started_at",
        "agent_capabilities",
        "agent_protocol_version",
        "liveness_state",
        "observation_source",
        "benchmark_eligible",
        "lab_eligible",
        "production_eligible",
        "labels",
        "role",
        "enabled",
    ):
        op.drop_column("compute_nodes", column)
