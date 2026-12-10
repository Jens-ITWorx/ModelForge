"""Main-line 0045 after the live backport: a merge point that adopts 20260909_0032a.

Revision ID: 20261012_0045
Revises: 20261007_0044, 20260909_0032a

This is the exact replacement proposed for the main line's
``backend/alembic/versions/20261012_0045_external_creative_cpu_coordination.py``. It is kept
here as a test fixture so the live branch can prove the later main-line upgrade path.

Ownership of the CPU schema moves to ``20260909_0032a`` (shipped on the live branch). That
revision is now an ancestor of this one, so Alembic always applies it first on any database
that does not already record it, and records it as applied on any database that already
passed the old 0045. This revision therefore creates nothing; it only proves the tables exist.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261012_0045"
down_revision: str | Sequence[str] | None = ("20261007_0044", "20260909_0032a")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CPU_TABLES = frozenset(
    {
        "external_creative_cpu_pools",
        "external_creative_cpu_resources",
        "external_creative_cpu_allocations",
        "external_creative_cpu_completions",
    }
)


def upgrade() -> None:
    present = set(sa.inspect(op.get_bind()).get_table_names())
    missing = sorted(CPU_TABLES - present)
    if missing:
        raise RuntimeError(
            "20260909_0032a must have created the creative CPU tables before 0045: "
            + ", ".join(missing)
        )


def downgrade() -> None:
    # 20260909_0032a owns these tables; dropping them here would leave that revision recorded
    # as applied while its schema is gone.
    pass
