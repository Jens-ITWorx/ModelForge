"""Managed personal identities with recovery-cleared credential admission.

Revision ID: 20260908_0027
Revises: 20260908_0026
"""
import sqlalchemy as sa

from alembic import op

revision = "20260908_0027"
down_revision = "20260908_0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("managed_operator_state",
        sa.Column("singleton_id", sa.Integer(), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.CheckConstraint("singleton_id = 1", name="ck_managed_operator_singleton"),
        sa.CheckConstraint("revision >= 0", name="ck_managed_operator_revision"))
    op.execute("INSERT INTO managed_operator_state (singleton_id, revision) VALUES (1, 0)")
    op.create_table("managed_operator_identities",
        sa.Column("slug", sa.String(63), primary_key=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('viewer','operator','admin')", name="ck_managed_operator_role"),
        sa.CheckConstraint("version >= 1", name="ck_managed_operator_version"))
    op.create_table("managed_operator_credentials",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("identity_slug", sa.String(63), sa.ForeignKey("managed_operator_identities.slug", ondelete="RESTRICT"), nullable=False),
        sa.Column("token_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("superseded_at", sa.DateTime(timezone=True)),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_managed_operator_credentials_identity_slug", "managed_operator_credentials", ["identity_slug"])
    op.create_index("uq_managed_operator_current", "managed_operator_credentials", ["identity_slug"], unique=True,
        postgresql_where=sa.text("revoked_at IS NULL AND superseded_at IS NULL"),
        sqlite_where=sa.text("revoked_at IS NULL AND superseded_at IS NULL"))
    op.create_table("managed_operator_credential_activations",
        sa.Column("credential_id", sa.Uuid(), sa.ForeignKey("managed_operator_credentials.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=False))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("GRANT SELECT, INSERT, UPDATE ON managed_operator_state, managed_operator_identities, managed_operator_credentials TO modelforge_runtime")
        op.execute("GRANT SELECT, INSERT, DELETE ON managed_operator_credential_activations TO modelforge_runtime")
        op.execute("REVOKE DELETE, TRUNCATE ON managed_operator_state, managed_operator_identities, managed_operator_credentials FROM modelforge_runtime")


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT revision FROM managed_operator_state WHERE singleton_id = 1")).scalar_one() != 0 or connection.execute(sa.text("SELECT count(*) FROM managed_operator_identities")).scalar_one():
        raise RuntimeError("Managed identity history exists; recover the pre-migration backup instead.")
    op.drop_table("managed_operator_credential_activations")
    op.drop_table("managed_operator_credentials")
    op.drop_table("managed_operator_identities")
    op.drop_table("managed_operator_state")
