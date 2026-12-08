"""M4 bounded runtime log reference.

Revision ID: 20260825_0007
Revises: 20260825_0006
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260825_0007"
down_revision: str | None = "20260825_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("runtime_probes", sa.Column("logs_reference", sa.String(512)))
    op.execute(
        "UPDATE runtime_probes SET logs_reference = "
        "'runtime-worker://historical-probe/' || CAST(id AS VARCHAR)"
    )


def downgrade() -> None:
    op.drop_column("runtime_probes", "logs_reference")
