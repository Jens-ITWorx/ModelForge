"""Exercise the migration and packaging entry points with disposable inputs."""

from __future__ import annotations

import importlib
import tarfile
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, text

from modelforge_api.domain.release import TARGET_SCHEMA_REVISION
from modelforge_api.settings import Settings

ROOT = Path(__file__).resolve().parents[2]


def test_upgrade_refuses_conflicting_modes_before_contacting_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    upgrade = importlib.import_module("upgrade")
    with pytest.raises(SystemExit) as refused:
        upgrade.main(["--database-url", "unused", "--apply", "--plan"])
    assert refused.value.code == 2


def test_encoded_migration_urls_reach_the_database_selected_by_the_operator(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    # An already-current SQLite fixture exercises real Alembic configuration, without
    # executing any PostgreSQL-specific DDL. The percent sign must survive both Config layers.
    url = f"sqlite:///{(tmp_path / 'local%40db.sqlite').as_posix()}"
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("create table alembic_version (version_num varchar(32))"))
        connection.execute(text("insert into alembic_version values (:head)"),
                           {"head": TARGET_SCHEMA_REVISION})
    engine.dispose()
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    bootstrap = importlib.import_module("bootstrap")
    upgrade = importlib.import_module("upgrade")
    report = bootstrap.BootstrapReport()
    assert bootstrap.migrate(url, report) == TARGET_SCHEMA_REVISION
    assert report.steps[0].outcome == "ALREADY_CURRENT"
    before, after, _ = upgrade.apply_migrations(url)
    assert before == after == TARGET_SCHEMA_REVISION
    with engine.begin() as connection:
        connection.execute(text("update alembic_version set version_num = '20260909_0032a'"))
    with pytest.raises(SystemExit, match="verified-backup"):
        bootstrap.migrate(url, report, fresh_or_current_only=True)
    with engine.connect() as connection:
        assert connection.scalar(text("select version_num from alembic_version")) == "20260909_0032a"
    engine.dispose()


def test_production_bootstrap_routes_each_phase_to_its_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    bootstrap = importlib.import_module("bootstrap")
    runtime = "postgresql+psycopg://modelforge_runtime:disposable%40test@localhost/example"
    owner = "postgresql+psycopg://modelforge:disposable%40owner@localhost/example"
    settings = Settings(
        env="production", database_url=runtime, migration_database_url=SecretStr(owner),
        operator_api_key=SecretStr("synthetic-test-operator-key-with-more-than-32-characters"),
        backup_encryption_key=SecretStr("disposable-key"),
    )
    monkeypatch.setattr(bootstrap, "Settings", lambda: settings)
    phases: list[tuple[str, str]] = []
    for phase in ("wait_for_database", "migrate", "seed", "verify"):
        monkeypatch.setattr(bootstrap, phase,
                            lambda url, *_, name=phase, **_options: phases.append((name, url)))
    assert bootstrap.main([]) == 0
    assert phases == [
        ("wait_for_database", runtime), ("migrate", owner), ("seed", runtime), ("verify", runtime),
    ]
    phases.clear()
    for args in (
        ["--database-url", runtime],
        ["--database-url", runtime, "--migration-database-url", owner.replace("example", "other")],
        ["--database-url", runtime, "--migration-database-url", runtime],
    ):
        with pytest.raises(SystemExit) as refused:
            bootstrap.main(args)
        assert refused.value.code == 2
        assert not phases


def test_packaged_directory_excludes_untracked_local_files_and_requires_missing_inputs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    builder = importlib.import_module("release_build")
    repo = tmp_path / "repo"
    config = repo / "config"
    config.mkdir(parents=True)
    builder.run("git", "init", "--quiet", cwd=repo)
    (config / "defaults.yaml").write_text("key: default", encoding="utf-8")
    builder.run("git", "add", "config/defaults.yaml", cwd=repo)
    (config / ".env.local").write_text("local operator setting", encoding="utf-8")
    monkeypatch.setattr(builder, "ROOT", repo)
    monkeypatch.setattr(builder, "ARTIFACT_PATHS", ("config",))
    output = tmp_path / "output"
    output.mkdir()
    with tarfile.open(builder.package(output, "test")) as archive:
        assert archive.getnames() == ["modelforge-test/config", "modelforge-test/config/defaults.yaml"]
    (config / "defaults.yaml").unlink()
    with pytest.raises(ValueError, match="config/defaults.yaml"):
        builder.package(output, "test")
