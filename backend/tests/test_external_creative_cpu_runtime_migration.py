"""Runtime identity on the backported schema.

On the main line, DeepFilterNet runtime and model identity arrived in a separate revision
(20261013_0046) with an upgrade projection for populated 0045 databases. The live backport has
no populated intermediate state: 20260909_0032a creates the completion table with all seven
identity columns at once. These tests pin that shape and its defaults to the ORM model.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Column, MetaData, String, Table, create_engine, inspect, text

from modelforge_api.persistence.models import Base
from modelforge_api.services.recovery_fingerprint import CREATIVE_CPU_TABLES

BACKPORT = (
    Path(__file__).resolve().parents[1]
    / "alembic/versions/20260909_0032a_creative_cpu_backport.py"
)
IDENTITY_COLUMNS = (
    "runtime", "python_version", "pytorch_version", "execution_device",
    "model_id", "model_revision", "model_artifact_sha256",
)


def _migrated():
    engine = create_engine("sqlite://")
    connection = engine.connect()
    metadata = MetaData()
    for name in ("compute_nodes", "projects", "service_clients"):
        Table(name, metadata, Column("id", String(36), primary_key=True))
    metadata.create_all(connection)
    specification = importlib.util.spec_from_file_location("cpu_backport_runtime", BACKPORT)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    module.op = Operations(MigrationContext.configure(connection))  # type: ignore[attr-defined]
    module.upgrade()
    return engine, connection


def test_completion_identity_defaults_to_native_without_python_or_model_claims() -> None:
    engine, connection = _migrated()
    try:
        columns = {
            column["name"]: column
            for column in inspect(connection).get_columns("external_creative_cpu_completions")
        }
        assert set(IDENTITY_COLUMNS) <= set(columns)
        assert columns["runtime"]["nullable"] is False
        assert all(columns[name]["nullable"] for name in IDENTITY_COLUMNS[1:])
        connection.execute(text(
            "INSERT INTO external_creative_cpu_completions (id, allocation_id, request_id, "
            "provider_execution_id, tool, tool_version, command_sha256, started_at, "
            "completed_at, outcome, exit_code, input_sha256, observed_peak_ram_bytes, "
            "evidence_sha256) VALUES ('c', 'a', 'req', 'exec', 'ffmpeg', '8.0.1', :sha, "
            "'2026-11-13 00:00:00', '2026-11-13 00:00:01', 'succeeded', 0, :sha, 1024, :sha)"
        ), {"sha": "1" * 64})
        row = connection.execute(text(
            "SELECT runtime, python_version, pytorch_version, execution_device, model_id, "
            "model_revision, model_artifact_sha256 FROM external_creative_cpu_completions"
        )).one()
        assert tuple(row) == ("native", None, None, None, None, None, None)
    finally:
        connection.close()
        engine.dispose()


def test_backport_columns_match_the_declarative_model_exactly() -> None:
    engine, connection = _migrated()
    try:
        inspector = inspect(connection)
        for name in sorted(CREATIVE_CPU_TABLES):
            migrated = {column["name"]: column for column in inspector.get_columns(name)}
            model = Base.metadata.tables[name]
            assert set(migrated) == set(model.columns.keys()), name
            for column in model.columns:
                # Types are compared on PostgreSQL DDL in test_external_creative_cpu_migration.
                assert migrated[column.name]["nullable"] is column.nullable, (name, column.name)
            model_uniques = {
                constraint.name for constraint in model.constraints
                if constraint.__class__.__name__ == "UniqueConstraint"
            }
            assert model_uniques == {
                item["name"] for item in inspector.get_unique_constraints(name)
            }, name
    finally:
        connection.close()
        engine.dispose()
