"""Main-line 0046 after the live backport: add runtime identity only where it is missing.

Revision ID: 20261013_0046
Revises: 20261012_0045

This is the exact replacement proposed for the main line's
``backend/alembic/versions/20261013_0046_creative_cpu_runtime_identity.py``. Databases that
arrive through ``20260909_0032a`` already have all seven columns, so nothing is added twice.
A database that ran the original main-line 0045 but not 0046 still receives the columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261013_0046"
down_revision: str | None = "20261012_0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "external_creative_cpu_completions"
COLUMNS: tuple[tuple[str, int], ...] = (
    ("runtime", 32),
    ("python_version", 64),
    ("pytorch_version", 64),
    ("execution_device", 16),
    ("model_id", 128),
    ("model_revision", 128),
    ("model_artifact_sha256", 64),
)


def upgrade() -> None:
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns(TABLE)}
    for name, size in COLUMNS:
        if name in existing:
            continue
        if name == "runtime":
            op.add_column(
                TABLE, sa.Column(name, sa.String(size), server_default="native", nullable=False)
            )
        else:
            op.add_column(TABLE, sa.Column(name, sa.String(size)))


def downgrade() -> None:
    # 20260909_0032a owns the final completion shape, including these columns.
    pass
