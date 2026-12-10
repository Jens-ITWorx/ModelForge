"""Persist exact DeepFilterNet CPU runtime and model completion identity.

Revision ID: 20261013_0046
Revises: 20261012_0045
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261013_0046"
down_revision: str | None = "20261012_0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("external_creative_cpu_completions", sa.Column(
        "runtime", sa.String(32), server_default="native", nullable=False,
    ))
    for name, size in (
        ("python_version", 64), ("pytorch_version", 64), ("execution_device", 16),
        ("model_id", 128), ("model_revision", 128), ("model_artifact_sha256", 64),
    ):
        op.add_column("external_creative_cpu_completions", sa.Column(name, sa.String(size)))


def downgrade() -> None:
    connection = op.get_bind()
    nondefault = connection.scalar(sa.text(
        "SELECT count(*) FROM external_creative_cpu_completions "
        "WHERE runtime <> 'native' OR python_version IS NOT NULL "
        "OR pytorch_version IS NOT NULL OR execution_device IS NOT NULL "
        "OR model_id IS NOT NULL OR model_revision IS NOT NULL "
        "OR model_artifact_sha256 IS NOT NULL"
    ))
    if nondefault:
        raise RuntimeError("downgrade would discard CPU runtime identity evidence")
    for name in (
        "model_artifact_sha256", "model_revision", "model_id", "execution_device",
        "pytorch_version", "python_version", "runtime",
    ):
        op.drop_column("external_creative_cpu_completions", name)
