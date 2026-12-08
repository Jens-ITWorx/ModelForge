"""Allow explicit audio and film creative workload names.

Revision ID: 20260909_0032
Revises: 20260909_0031
"""

import sqlalchemy as sa

from alembic import op

revision = "20260909_0032"
down_revision = "20260909_0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in (
        "external_creative_allocations",
        "external_creative_resources",
        "external_creative_profile_observations",
    ):
        with op.batch_alter_table(table) as batch:
            batch.alter_column(
                "workload",
                existing_type=sa.String(16),
                type_=sa.String(32),
                existing_nullable=False,
            )


def downgrade() -> None:
    for table in (
        "external_creative_profile_observations",
        "external_creative_resources",
        "external_creative_allocations",
    ):
        with op.batch_alter_table(table) as batch:
            batch.alter_column(
                "workload",
                existing_type=sa.String(32),
                type_=sa.String(16),
                existing_nullable=False,
            )
