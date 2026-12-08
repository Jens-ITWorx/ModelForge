"""External creative GPU coordination.

Revision ID: 20260909_0029
Revises: 20260908_0028
"""

import sqlalchemy as sa

from alembic import op

revision = "20260909_0029"
down_revision = "20260908_0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "external_creative_allocations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("service_client_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("accelerator_id", sa.Uuid()),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("workload", sa.String(16), nullable=False),
        sa.Column("resource_ref", sa.String(255), nullable=False),
        sa.Column("provider_resource_id", sa.String(128), nullable=False),
        sa.Column("required_vram_bytes", sa.BigInteger(), nullable=False),
        sa.Column("priority", sa.String(32), nullable=False),
        sa.Column("ttl_seconds", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("decision_code", sa.String(64), nullable=False),
        sa.Column("decision_evidence", sa.JSON(), nullable=False),
        sa.Column("required_actions", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("uncertain_at", sa.DateTime(timezone=True)),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("required_vram_bytes > 0", name="ck_external_creative_vram_positive"),
        sa.CheckConstraint("ttl_seconds >= 30 AND ttl_seconds <= 3600", name="ck_external_creative_ttl"),
        sa.ForeignKeyConstraint(["service_client_id"], ["service_clients.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["accelerator_id"], ["accelerators.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("service_client_id", "idempotency_key", name="uq_external_creative_idempotency"),
    )
    for column in ("service_client_id", "project_id", "accelerator_id", "request_id", "state", "expires_at"):
        op.create_index(f"ix_external_creative_allocations_{column}", "external_creative_allocations", [column])


def downgrade() -> None:
    op.drop_table("external_creative_allocations")
