from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from alembic import command
from modelforge_api.services.recovery import RecoveryService
from modelforge_api.services.recovery_postgres import PostgresToolError, parse_target
from modelforge_api.services.startup_validation import (
    AUDIT_RUNTIME_BOUNDARY_SQL,
    audit_runtime_boundary_violations,
)
from modelforge_api.settings import Settings
from tests.test_managed_identities_postgres import (
    IdentityDatabase,
    ManagedPostgresTools,
    identity_database,
)

__all__ = ["identity_database"]


def _runtime_acl(engine: Engine) -> set[tuple[str, ...]]:
    """Compare relation, column and default privileges to a freshly migrated database."""
    with engine.connect() as connection:
        rows = connection.execute(text("""
            select 'relation', c.relname, '', a.privilege_type
            from pg_class c join pg_namespace n on c.relnamespace=n.oid
            cross join lateral aclexplode(c.relacl) a
            where n.nspname='public' and a.grantee='modelforge_runtime'::regrole
            union all
            select 'column', c.relname, col.attname, a.privilege_type
            from pg_attribute col join pg_class c on col.attrelid=c.oid
            join pg_namespace n on n.oid=c.relnamespace
            cross join lateral aclexplode(col.attacl) a
            where n.nspname='public' and a.grantee='modelforge_runtime'::regrole
            union all
            select 'default', d.defaclobjtype::text, '', a.privilege_type
            from pg_default_acl d join pg_namespace n on n.oid=d.defaclnamespace
            cross join lateral aclexplode(d.defaclacl) a
            where n.nspname='public' and d.defaclrole='modelforge'::regrole
              and a.grantee='modelforge_runtime'::regrole
        """))
        return {tuple(row) for row in rows}


@pytest.mark.parametrize("revision", ["20260909_0032a", "20261118_0040"])
def test_runtime_acl_survives_role_neutral_archive(
    identity_database: IdentityDatabase, tmp_path: Path, revision: str,
) -> None:
    database = identity_database
    command.upgrade(database.migration(), "20260830_0024")
    command.upgrade(database.migration(), revision)
    archive = tmp_path / "recovery.dump"
    database.archive(archive, without_privileges=True)
    database.archive(archive, restore=True, without_privileges=True)
    owner = database.restored_owner.render_as_string(hide_password=False)
    target = parse_target(owner)
    tools = ManagedPostgresTools(base_environment=dict(os.environ))
    source_acl = _runtime_acl(database.runtime)
    assert source_acl != _runtime_acl(database.restored_runtime)

    # A rollback restore keeps its original schema. At head also exercise the normal
    # journal's post-migration path, including resumption after pg_restore already finished.
    tools.restore_runtime_privileges(target, revision)
    if revision == "20261118_0040":
        with Session(database.runtime) as session:
            recovery = RecoveryService(session, Settings(
                _env_file=None, env="test",
                alembic_directory=Path(__file__).resolve().parents[1] / "alembic",
            ))
            recovery.engine = tools
            assert recovery._migrate_destination(SimpleNamespace(database_destination=owner)) == revision
    tools.verify_runtime_privileges(target)
    assert _runtime_acl(database.restored_runtime) == source_acl
    with database.restored_runtime.connect() as connection:
        assert connection.scalar(text("select version_num from alembic_version")) == revision
        assert connection.scalar(text("select count(*) from models")) == 0
        facts = connection.execute(text(AUDIT_RUNTIME_BOUNDARY_SQL)).mappings().one()
        assert not audit_runtime_boundary_violations(facts)

    # If an archive has lost a required protection trigger, roll back the entire grant
    # operation, including ordinary catalog read access. Never repair a corrupted audit chain.
    owner_engine = create_engine(database.restored_owner)
    try:
        with owner_engine.begin() as connection:
            connection.exec_driver_sql("revoke select on models from modelforge_runtime")
            connection.exec_driver_sql(
                "alter table audit_events disable trigger trg_modelforge_audit_events_owner"
            )
        with pytest.raises(PostgresToolError, match="all four protected"):
            tools.restore_runtime_privileges(target, revision)
        with database.restored_runtime.connect() as connection:
            assert not connection.scalar(text("select has_table_privilege('models', 'select')"))
    finally:
        owner_engine.dispose()

