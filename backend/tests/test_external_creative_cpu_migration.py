"""The live-baseline CPU backport migration (20260909_0032a) and its main-line forward path.

Three properties are proven here:

* The backport is the single head after the live 0032 baseline and creates exactly the schema
  that the main line builds with 20261012_0045 followed by 20261013_0046 (verbatim copies of
  those two files live in ``tests/fixtures/creative_cpu_mainline/original``).
* On PostgreSQL at the live 0032 schema it upgrades and downgrades cleanly, never altering any
  other table (GPU coordination tables included), and refuses to discard CPU receipts.
* On the reunited main line, ``20261118_0040`` joins 0032a with the RC chain 0033..0039. A
  production database at 0032a reaches that head without creating the CPU tables twice, a fresh
  install creates them once, and downgrading to the RC parent removes only the 0032a branch.
  The proposed 0045/0046 replacements in ``tests/fixtures/creative_cpu_mainline`` remain as
  reference for ``work/creative-cpu-resource``, which must treat 0032a as already applied.
"""

from __future__ import annotations

import importlib
import importlib.util
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import (
    Column,
    MetaData,
    String,
    Table,
    create_engine,
    create_mock_engine,
    inspect,
    text,
)
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable, DropTable

from alembic import command
from modelforge_api.domain.release import TARGET_SCHEMA_REVISION
from modelforge_api.persistence.models import Base, ComputeNode
from tests.test_managed_identities_postgres import IdentityDatabase, identity_database

__all__ = ["identity_database"]

ROOT = Path(__file__).resolve().parents[1]
ALEMBIC = ROOT / "alembic"
VERSIONS = ALEMBIC / "versions"
BACKPORT = VERSIONS / "20260909_0032a_creative_cpu_backport.py"
MAINLINE = Path(__file__).resolve().parent / "fixtures" / "creative_cpu_mainline"
ORIGINAL_0045 = MAINLINE / "original" / "20261012_0045_external_creative_cpu_coordination.py"
ORIGINAL_0046 = MAINLINE / "original" / "20261013_0046_creative_cpu_runtime_identity.py"
LIVE_BASELINE = "20260909_0032"
NODE_ID = uuid.UUID("00000000-0000-0000-0000-0000000000c1")
BACKPORT_REVISION = "20260909_0032a"
CPU_TABLES = frozenset(
    {
        "external_creative_cpu_pools",
        "external_creative_cpu_resources",
        "external_creative_cpu_allocations",
        "external_creative_cpu_completions",
    }
)
MERGE_REVISION = "20261118_0040"
RC_PARENT = "20260924_0039"


def _load(path: Path, name: str) -> ModuleType:
    specification = importlib.util.spec_from_file_location(name, path)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def _apply(connection: Connection, *paths: Path, downgrade: bool = False) -> None:
    for index, path in enumerate(paths):
        module = _load(path, f"cpu_migration_{index}_{path.stem}")
        module.op = Operations(MigrationContext.configure(connection))  # type: ignore[attr-defined]
        (module.downgrade if downgrade else module.upgrade)()


def _minimal_parents(connection: Connection) -> None:
    metadata = MetaData()
    for name in ("compute_nodes", "projects", "service_clients"):
        Table(name, metadata, Column("id", String(36), primary_key=True))
    metadata.create_all(connection)


def _default(value: Any) -> str | None:
    return None if value is None else str(value)


def _reflect(connection: Connection, tables: frozenset[str] | set[str]) -> dict[str, Any]:
    """A dialect-native, order-preserving description of each table's full DDL contract."""

    inspector = inspect(connection)
    result: dict[str, Any] = {}
    for name in sorted(tables):
        result[name] = {
            "columns": [
                (column["name"], str(column["type"]), column["nullable"],
                 _default(column.get("default")))
                for column in inspector.get_columns(name)
            ],
            "primary_key": inspector.get_pk_constraint(name)["constrained_columns"],
            "foreign_keys": sorted(
                (tuple(fk["constrained_columns"]), fk["referred_table"],
                 tuple(fk["referred_columns"]), (fk.get("options") or {}).get("ondelete"))
                for fk in inspector.get_foreign_keys(name)
            ),
            "unique": sorted(
                (item["name"], tuple(item["column_names"]))
                for item in inspector.get_unique_constraints(name)
            ),
            "checks": sorted(
                (item["name"], " ".join(str(item["sqltext"]).split()))
                for item in inspector.get_check_constraints(name)
            ),
            "indexes": sorted(
                (item["name"], tuple(str(column) for column in item["column_names"]),
                 bool(item["unique"]))
                for item in inspector.get_indexes(name)
                if not item.get("duplicates_constraint")
            ),
        }
    return result


# --------------------------------------------------------------------------- graph and DDL


def test_backport_follows_the_live_baseline_and_joins_the_rc_line_at_the_merge_head() -> None:
    config = Config()
    config.set_main_option("script_location", str(ALEMBIC))
    graph = ScriptDirectory.from_config(config)
    assert graph.get_heads() == [MERGE_REVISION]
    assert graph.get_revision(BACKPORT_REVISION).down_revision == LIVE_BASELINE
    assert set(graph.get_revision(MERGE_REVISION).down_revision) == {RC_PARENT, BACKPORT_REVISION}
    assert TARGET_SCHEMA_REVISION == MERGE_REVISION
    # Date-ordered comparisons place it after the live baseline, before every RC-line step.
    assert LIVE_BASELINE < BACKPORT_REVISION < "20260909_0033"
    source = BACKPORT.read_text("utf-8")
    for gpu_table in (
        "external_creative_allocations", "serving_gpu_leases", "residency_allocations",
        "scheduler_accelerator_states", "gpu_leases", "accelerators",
    ):
        assert f'"{gpu_table}"' not in source


def test_m0_reconstruction_removes_future_cpu_dependants_before_historical_parents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise real PostgreSQL DDL generation with its CPU FK drop dependency rule."""
    live_tables: set[str] = set()
    cpu_tables = {name for name in Base.metadata.tables if name.startswith("external_creative_cpu_")}
    assert cpu_tables == CPU_TABLES

    def enforce_cpu_dependencies(statement: Any, *_args: Any, **_kwargs: Any) -> None:
        if isinstance(statement, CreateTable):
            live_tables.add(statement.element.name)
        elif isinstance(statement, DropTable):
            parent = statement.element.name
            for child in cpu_tables & live_tables:
                references = {
                    foreign_key.target_fullname.split(".")[0]
                    for foreign_key in Base.metadata.tables[child].foreign_keys
                }
                if parent in references:
                    raise RuntimeError(f"Cannot drop {parent}: future CPU table {child} depends on it")
            live_tables.discard(parent)

    engine = create_mock_engine("postgresql://", enforce_cpu_dependencies)  # type: ignore[arg-type]
    module = _load(VERSIONS / "20260824_0001_m0_foundation.py", "m0_cpu_dependency_regression")
    monkeypatch.setattr(module, "op", Operations(MigrationContext.configure(engine)))
    module.upgrade()
    assert cpu_tables.isdisjoint(live_tables)


def test_backport_creates_exactly_the_mainline_0045_plus_0046_schema() -> None:
    backport = create_engine("sqlite://")
    mainline = create_engine("sqlite://")
    with backport.begin() as connection:
        _minimal_parents(connection)
        _apply(connection, BACKPORT)
        produced = _reflect(connection, CPU_TABLES)
    with mainline.begin() as connection:
        _minimal_parents(connection)
        _apply(connection, ORIGINAL_0045, ORIGINAL_0046)
        expected = _reflect(connection, CPU_TABLES)
    assert produced == expected
    completion_columns = [column[0] for column in produced["external_creative_cpu_completions"]["columns"]]
    assert completion_columns[-7:] == [
        "runtime", "python_version", "pytorch_version", "execution_device",
        "model_id", "model_revision", "model_artifact_sha256",
    ]
    backport.dispose()
    mainline.dispose()


def test_backport_downgrade_removes_only_cpu_tables_and_refuses_to_discard_receipts() -> None:
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        _minimal_parents(connection)
        _apply(connection, BACKPORT)
        assert set(inspect(connection).get_table_names()) >= CPU_TABLES
        _apply(connection, BACKPORT, downgrade=True)
        assert set(inspect(connection).get_table_names()) == {
            "compute_nodes", "projects", "service_clients",
        }
        _apply(connection, BACKPORT)
        connection.execute(text(
            "INSERT INTO external_creative_cpu_allocations (id, service_client_id, project_id, "
            "pool_id, resource_id, compute_node_id, request_id, idempotency_key, request_sha256, "
            "installation_id, provider_execution_id, workload, resource_ref, provider_resource_id, "
            "requested_cpu_millicores, requested_ram_bytes, priority, ttl_seconds, state, "
            "decision_code, decision_evidence) VALUES ('a', 's', 'p', 'pool', 'r', 'n', 'req', "
            "'key', 'sha', 'install', 'exec', 'audio_enhancement', 'ref', 'res', 1000, 1024, "
            "'interactive', 60, 'released', 'CPU_ALLOCATION_RELEASED', '{}')"
        ))
        with pytest.raises(RuntimeError, match="discard creative CPU"):
            _apply(connection, BACKPORT, downgrade=True)
        assert set(inspect(connection).get_table_names()) >= CPU_TABLES
    engine.dispose()


# --------------------------------------------------------------------------- PostgreSQL


def _owner_engine(url: URL) -> Engine:
    return create_engine(url)


def _config(url: URL, script_location: Path = ALEMBIC) -> Config:
    config = Config()
    config.set_main_option("script_location", str(script_location))
    config.set_main_option(
        "sqlalchemy.url", url.render_as_string(hide_password=False).replace("%", "%%")
    )
    return config


def _version(engine: Engine) -> list[str]:
    with engine.connect() as connection:
        return sorted(connection.scalars(text("SELECT version_num FROM alembic_version")))


def _tables(engine: Engine) -> set[str]:
    with engine.connect() as connection:
        return set(inspect(connection).get_table_names()) - {"alembic_version"}


def test_postgres_live_0032_upgrade_and_downgrade_round_trip(
    identity_database: IdentityDatabase,
) -> None:
    database = identity_database
    config = database.migration()
    command.upgrade(config, LIVE_BASELINE)
    owner = _owner_engine(database.owner)
    reference = _owner_engine(database.restored_owner)
    try:
        baseline_tables = _tables(owner)
        assert not CPU_TABLES & baseline_tables
        assert "external_creative_allocations" in baseline_tables
        with owner.connect() as connection:
            baseline = _reflect(connection, baseline_tables)

        command.upgrade(config, BACKPORT_REVISION)
        assert _version(owner) == [BACKPORT_REVISION]
        assert _tables(owner) == baseline_tables | CPU_TABLES
        with owner.connect() as connection:
            # Every pre-existing table, GPU coordination included, is byte-for-byte unchanged.
            assert _reflect(connection, baseline_tables) == baseline
            backported = _reflect(connection, CPU_TABLES)

        # The same comparison on PostgreSQL DDL: main-line 0045 then 0046 on a 0032 database.
        command.upgrade(database.migration(restored=True), LIVE_BASELINE)
        with reference.begin() as connection:
            _apply(connection, ORIGINAL_0045, ORIGINAL_0046)
        with reference.connect() as connection:
            assert _reflect(connection, CPU_TABLES) == backported

        command.downgrade(config, LIVE_BASELINE)
        assert _version(owner) == [LIVE_BASELINE]
        assert _tables(owner) == baseline_tables
        with owner.connect() as connection:
            assert _reflect(connection, baseline_tables) == baseline

        command.upgrade(config, BACKPORT_REVISION)
        assert _version(owner) == [BACKPORT_REVISION]
    finally:
        owner.dispose()
        reference.dispose()


def test_postgres_production_database_reaches_the_merge_head_without_creating_cpu_twice(
    identity_database: IdentityDatabase,
) -> None:
    database = identity_database
    owner = _owner_engine(database.owner)
    fresh = _owner_engine(database.restored_owner)
    try:
        # 1. Production today: live 0032 -> 0032a, with an operator-approved CPU pool.
        command.upgrade(database.migration(), BACKPORT_REVISION)
        assert _version(owner) == [BACKPORT_REVISION]
        with Session(owner) as session:
            session.add(ComputeNode(id=NODE_ID, key="cpu-node", hostname="cpu-node"))
            session.commit()
        with owner.begin() as connection:
            connection.execute(text(
                "INSERT INTO external_creative_cpu_pools (id, compute_node_id, environment, "
                "approved, allocatable_cpu_millicores, allocatable_ram_bytes, max_ttl_seconds) "
                "VALUES ('00000000-0000-0000-0000-0000000000a1', "
                "'00000000-0000-0000-0000-0000000000c1', 'lab', true, 4000, 1073741824, 600)"
            ))
        with owner.connect() as connection:
            live_cpu = _reflect(connection, CPU_TABLES)

        # 2. The same database follows the reunited line: RC 0033..0039, then the merge head.
        command.upgrade(database.migration(), "head")
        assert _version(owner) == [MERGE_REVISION]
        with owner.connect() as connection:
            assert _reflect(connection, CPU_TABLES) == live_cpu
            assert connection.scalar(text(
                "SELECT count(*) FROM external_creative_cpu_pools WHERE approved"
            )) == 1

        # 3. A fresh install of the reunited line runs 0032a exactly once.
        command.upgrade(database.migration(restored=True), "head")
        assert _version(fresh) == [MERGE_REVISION]
        with fresh.connect() as connection:
            assert _reflect(connection, CPU_TABLES) == live_cpu

        # 4. Downgrading to the RC parent unapplies only the merge: both parent heads remain and
        #    the CPU tables stay. Rolling a database back to the live line is a backup restore,
        #    not an Alembic downgrade.
        command.downgrade(database.migration(restored=True), RC_PARENT)
        assert _version(fresh) == sorted([BACKPORT_REVISION, RC_PARENT])
        assert _tables(fresh) >= CPU_TABLES
    finally:
        owner.dispose()
        fresh.dispose()
