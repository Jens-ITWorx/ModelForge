"""Encrypted HF control-plane secret history and recovery-cleared admission.

Revision ID: 20260908_0028
Revises: 20260908_0027
"""
import sqlalchemy as sa

from alembic import op

revision = "20260908_0028"
down_revision = "20260908_0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("platform_secret_state",
        sa.Column("singleton_id", sa.Integer(), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("initialized", sa.Boolean(), nullable=False),
        sa.CheckConstraint("singleton_id = 1", name="ck_secret_state_singleton"),
        sa.CheckConstraint("revision >= 0", name="ck_secret_state_revision"))
    op.execute("INSERT INTO platform_secret_state (singleton_id, revision, initialized) VALUES (1, 0, false)")
    op.create_table("platform_secret_versions",
        sa.Column("version", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("key_id", sa.String(64), nullable=False),
        sa.Column("secret_ciphertext", sa.Text(), nullable=False),
        sa.Column("secret_nonce", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("version > 0", name="ck_secret_version_positive"))
    op.create_table("platform_secret_tests",
        sa.Column("version", sa.Integer(), sa.ForeignKey("platform_secret_versions.version", ondelete="RESTRICT"), primary_key=True),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("tested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("code", sa.String(64), nullable=False))
    op.create_table("platform_secret_activations",
        sa.Column("singleton_id", sa.Integer(), primary_key=True),
        sa.Column("version", sa.Integer(), sa.ForeignKey("platform_secret_versions.version", ondelete="RESTRICT"), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("singleton_id = 1", name="ck_secret_activation_singleton"))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("REVOKE ALL ON platform_secret_state, platform_secret_versions, platform_secret_tests, platform_secret_activations FROM modelforge_runtime")
        op.execute("GRANT SELECT, UPDATE ON platform_secret_state TO modelforge_runtime")
        op.execute("GRANT SELECT, INSERT ON platform_secret_versions TO modelforge_runtime")
        op.execute("GRANT UPDATE (revoked_at) ON platform_secret_versions TO modelforge_runtime")
        op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON platform_secret_tests, platform_secret_activations TO modelforge_runtime")


def downgrade() -> None:
    connection = op.get_bind()
    state = connection.execute(sa.text("SELECT revision, initialized FROM platform_secret_state WHERE singleton_id=1")).one()
    if state.revision != 0 or state.initialized or connection.scalar(sa.text("SELECT count(*) FROM platform_secret_versions")):
        raise RuntimeError("Secret slot history exists; recover the pre-migration backup instead.")
    for table in ("platform_secret_activations", "platform_secret_tests", "platform_secret_versions", "platform_secret_state"):
        op.drop_table(table)
