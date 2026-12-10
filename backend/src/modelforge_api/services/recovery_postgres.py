"""PostgreSQL logical backup and restore.

ModelForge uses `pg_dump --format=custom`, a supported online-consistent logical backup: the dump
runs in one repeatable-read snapshot, so concurrent control-plane writes cannot tear it. Copying
a live data directory is never done. Restore uses `pg_restore` into a genuinely separate database.
"""

from __future__ import annotations

import csv
import io
import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse

from sqlalchemy import URL, Connection, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from modelforge_api.services.startup_validation import (
    RESTORED_RUNTIME_BOUNDARY_SQL,
    audit_runtime_boundary_violations,
)

RESTORE_PRIVILEGE_REVISIONS = frozenset({"20260909_0032a", "20261118_0040"})

_CATALOG_READABLE_SQL = """
select pg_catalog.has_table_privilege('modelforge_runtime', 'public.alembic_version', 'SELECT')
   and pg_catalog.has_table_privilege('modelforge_runtime', 'public.models', 'SELECT')
   and pg_catalog.has_table_privilege('modelforge_runtime', 'public.projects', 'SELECT')
   and pg_catalog.has_table_privilege('modelforge_runtime', 'public.capability_deployments', 'SELECT')
"""

_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,62}$")


class PostgresToolError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _require_restored_runtime_access(connection: Connection) -> None:
    facts = connection.execute(text(RESTORED_RUNTIME_BOUNDARY_SQL)).mappings().one()
    violations = audit_runtime_boundary_violations(dict(facts))
    if connection.scalar(text(_CATALOG_READABLE_SQL)) is not True:
        violations.append("runtime role cannot read the restored schema and operator catalog")
    if violations:
        raise PostgresToolError("BACKUP_TOOL_FAILED", "; ".join(violations))


@dataclass(frozen=True)
class PostgresTarget:
    host: str
    port: int
    database: str
    user: str
    password: str | None

    @property
    def redacted(self) -> str:
        return f"postgresql://{self.user}@{self.host}:{self.port}/{self.database}"

    def environment(self, base: dict[str, str]) -> dict[str, str]:
        env = dict(base)
        if self.password:
            env["PGPASSWORD"] = self.password
        env.setdefault("PGCONNECT_TIMEOUT", "15")
        return env

    def connection_arguments(self, *, database: str | None = None) -> list[str]:
        return [
            "--host",
            self.host,
            "--port",
            str(self.port),
            "--username",
            self.user,
            "--dbname",
            database or self.database,
        ]


@contextmanager
def _restore_transaction(target: PostgresTarget) -> Iterator[Connection]:
    engine = create_engine(URL.create(
        "postgresql+psycopg", username=target.user, password=target.password,
        host=target.host, port=target.port, database=target.database,
    ))
    try:
        with engine.begin() as connection:
            yield connection
    except SQLAlchemyError as error:
        raise PostgresToolError(
            "BACKUP_TOOL_FAILED", "could not verify or apply the isolated restore's role contract"
        ) from error
    finally:
        engine.dispose()


def parse_target(database_url: str) -> PostgresTarget:
    parsed = urlparse(database_url)
    if not parsed.scheme.startswith("postgresql"):
        raise PostgresToolError(
            "POSTGRES_VERSION_INCOMPATIBLE", "only PostgreSQL destinations are supported"
        )
    database = parsed.path.lstrip("/")
    if not database or not _SAFE_IDENTIFIER.match(database):
        raise PostgresToolError(
            "DESTINATION_NOT_ISOLATED", f"unsupported database identifier {database!r}"
        )
    if not parsed.hostname:
        raise PostgresToolError("DESTINATION_NOT_ISOLATED", "a database host is required")
    return PostgresTarget(
        host=parsed.hostname,
        port=parsed.port or 5432,
        database=database,
        user=unquote(parsed.username or "postgres"),
        password=unquote(parsed.password) if parsed.password else None,
    )


@dataclass
class CommandResult:
    command: str
    returncode: int
    stdout: str
    stderr: str
    duration_seconds: float


@dataclass
class PostgresEngine:
    pg_dump_path: str = "pg_dump"
    pg_restore_path: str = "pg_restore"
    psql_path: str = "psql"
    timeout_seconds: int = 1800
    base_environment: dict[str, str] = field(default_factory=dict)

    def _run(
        self, argv: list[str], target: PostgresTarget, *, stdin: str | None = None
    ) -> CommandResult:
        import time

        started = time.perf_counter()
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
                argv,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                env=target.environment(self.base_environment),
                input=stdin,
                check=False,
            )
        except FileNotFoundError as error:
            raise PostgresToolError(
                "BACKUP_TOOL_UNAVAILABLE", f"{argv[0]} is not available in this environment"
            ) from error
        except subprocess.TimeoutExpired as error:
            raise PostgresToolError(
                "BACKUP_TOOL_FAILED", f"{argv[0]} exceeded {self.timeout_seconds}s"
            ) from error
        return CommandResult(
            command=Path(argv[0]).name,
            returncode=completed.returncode,
            stdout=completed.stdout or "",
            stderr=_redact(completed.stderr or ""),
            duration_seconds=time.perf_counter() - started,
        )

    def tool_version(self, tool: str) -> str:
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [tool, "--version"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as error:
            raise PostgresToolError(
                "BACKUP_TOOL_UNAVAILABLE", f"{tool} is not available in this environment"
            ) from error
        if completed.returncode != 0:
            raise PostgresToolError("BACKUP_TOOL_FAILED", f"{tool} --version failed")
        return (completed.stdout or "").strip()

    def server_identity(self, target: PostgresTarget) -> dict[str, object]:
        result = self._run(
            [
                self.psql_path,
                *target.connection_arguments(),
                "--no-align",
                "--tuples-only",
                "--no-psqlrc",
                "--command",
                (
                    "select current_setting('server_version_num'), "
                    "current_setting('server_version'), current_database(), "
                    "coalesce((select string_agg(extname || ' ' || extversion, ',' "
                    "order by extname) from pg_extension), '')"
                ),
            ],
            target,
        )
        if result.returncode != 0:
            raise PostgresToolError(
                "BACKUP_TOOL_FAILED", f"psql identity query failed: {result.stderr[:400]}"
            )
        parts = (result.stdout.strip().splitlines() or [""])[0].split("|")
        version_num = int(parts[0]) if parts and parts[0].strip().isdigit() else 0
        extensions = [item for item in (parts[3].split(",") if len(parts) > 3 else []) if item]
        return {
            "server_version_num": version_num,
            "server_version": parts[1] if len(parts) > 1 else "",
            "major_version": version_num // 10_000,
            "database": parts[2] if len(parts) > 2 else target.database,
            "extensions": extensions,
        }

    def alembic_revision(self, target: PostgresTarget) -> str | None:
        result = self._run(
            [
                self.psql_path,
                *target.connection_arguments(),
                "--no-align",
                "--tuples-only",
                "--no-psqlrc",
                "--command",
                "select version_num from alembic_version limit 1",
            ],
            target,
        )
        if result.returncode != 0:
            return None
        value = result.stdout.strip()
        return value or None

    def dump(self, target: PostgresTarget, destination: Path) -> CommandResult:
        """Consistent single-snapshot custom-format dump including schema, data and sequences."""

        argv = [
            self.pg_dump_path,
            *target.connection_arguments(),
            "--format=custom",
            "--compress=6",
            "--no-owner",
            "--no-privileges",
            "--serializable-deferrable",
            "--file",
            str(destination),
        ]
        result = self._run(argv, target)
        if result.returncode != 0:
            destination.unlink(missing_ok=True)
            raise PostgresToolError(
                "BACKUP_TOOL_FAILED", f"pg_dump failed: {result.stderr[:600]}"
            )
        return result

    def table_is_empty(self, target: PostgresTarget) -> bool:
        result = self._run(
            [
                self.psql_path,
                *target.connection_arguments(),
                "--no-align",
                "--tuples-only",
                "--no-psqlrc",
                "--command",
                "select count(*) from information_schema.tables where table_schema='public'",
            ],
            target,
        )
        if result.returncode != 0:
            raise PostgresToolError(
                "DESTINATION_NOT_ISOLATED", f"destination probe failed: {result.stderr[:400]}"
            )
        return result.stdout.strip() in {"0", ""}

    def database_exists(self, target: PostgresTarget) -> bool:
        probe = PostgresTarget(
            host=target.host,
            port=target.port,
            database="postgres",
            user=target.user,
            password=target.password,
        )
        result = self._run(
            [
                self.psql_path,
                *probe.connection_arguments(),
                "--no-align",
                "--tuples-only",
                "--no-psqlrc",
                "--command",
                "select 1 from pg_database where datname = :name".replace(
                    ":name", _quote_literal(target.database)
                ),
            ],
            probe,
        )
        if result.returncode != 0:
            raise PostgresToolError(
                "DESTINATION_NOT_ISOLATED", f"database probe failed: {result.stderr[:400]}"
            )
        return result.stdout.strip() == "1"

    def create_database(self, target: PostgresTarget) -> CommandResult:
        probe = PostgresTarget(
            host=target.host,
            port=target.port,
            database="postgres",
            user=target.user,
            password=target.password,
        )
        result = self._run(
            [
                self.psql_path,
                *probe.connection_arguments(),
                "--no-psqlrc",
                "--command",
                f'create database "{target.database}"',
            ],
            probe,
        )
        if result.returncode != 0:
            raise PostgresToolError(
                "DESTINATION_NOT_ISOLATED",
                f"could not create restore database: {result.stderr[:400]}",
            )
        return result

    def restore(self, target: PostgresTarget, payload: Path) -> CommandResult:
        argv = [
            self.pg_restore_path,
            *target.connection_arguments(),
            "--no-owner",
            "--no-privileges",
            "--exit-on-error",
            "--single-transaction",
            str(payload),
        ]
        result = self._run(argv, target)
        if result.returncode != 0:
            raise PostgresToolError(
                "BACKUP_TOOL_FAILED", f"pg_restore failed: {result.stderr[:600]}"
            )
        return result

    def restore_runtime_privileges(self, target: PostgresTarget, revision: str) -> None:
        """Rebuild only the packaged ACLs; imported archives carry no trusted role grants."""
        if revision not in RESTORE_PRIVILEGE_REVISIONS:
            raise PostgresToolError("SCHEMA_UNKNOWN", "no runtime privilege contract for this schema")
        try:
            policy = Path(__file__).with_name("recovery_runtime_grants.sql").read_text("utf-8")
        except OSError as error:
            raise PostgresToolError("BACKUP_TOOL_UNAVAILABLE", "missing restore privilege policy") from error
        with _restore_transaction(target) as connection:
            revisions = connection.exec_driver_sql(
                "select version_num from public.alembic_version"
            ).scalars().all()
            if revisions != [revision]:
                raise PostgresToolError("SCHEMA_UNKNOWN", "restore privilege schema changed")
            connection.exec_driver_sql(policy, execution_options={"no_parameters": True})
            _require_restored_runtime_access(connection)

    def verify_runtime_privileges(self, target: PostgresTarget) -> None:
        """A resumed restore must prove current access before it can become READY."""
        with _restore_transaction(target) as connection:
            _require_restored_runtime_access(connection)

    def list_dump_contents(self, payload: Path) -> int:
        """`pg_restore --list` proves a custom-format archive is structurally readable."""

        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [self.pg_restore_path, "--list", str(payload)],
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
            )
        except FileNotFoundError as error:
            raise PostgresToolError(
                "BACKUP_TOOL_UNAVAILABLE", "pg_restore is not available in this environment"
            ) from error
        except subprocess.TimeoutExpired as error:
            raise PostgresToolError("BACKUP_TOOL_FAILED", "pg_restore --list timed out") from error
        if completed.returncode != 0:
            raise PostgresToolError(
                "HASH_MISMATCH",
                f"backup payload is not a readable archive: {_redact(completed.stderr)[:400]}",
            )
        return sum(1 for line in (completed.stdout or "").splitlines() if line and line[0] != ";")

    def scalar(self, target: PostgresTarget, sql: str) -> str:
        result = self._run(
            [
                self.psql_path,
                *target.connection_arguments(),
                "--no-align",
                "--tuples-only",
                "--no-psqlrc",
                "--command",
                sql,
            ],
            target,
        )
        if result.returncode != 0:
            raise PostgresToolError("BACKUP_TOOL_FAILED", f"query failed: {result.stderr[:400]}")
        return result.stdout.strip()

    def query_rows(
        self,
        target: PostgresTarget,
        sql: str,
        *,
        max_rows: int = 1000,
    ) -> list[dict[str, str]]:
        """Return one bounded CSV page without delimiter ambiguity in JSON/text fields."""

        if max_rows < 1:
            raise ValueError("max_rows must be positive")
        result = self._run(
            [
                self.psql_path,
                *target.connection_arguments(),
                "--csv",
                "--no-psqlrc",
                "--command",
                sql,
            ],
            target,
        )
        if result.returncode != 0:
            raise PostgresToolError("BACKUP_TOOL_FAILED", f"query failed: {result.stderr[:400]}")
        reader = csv.DictReader(io.StringIO(result.stdout))
        if reader.fieldnames is None:
            return []
        rows = [dict(row) for row in reader]
        if len(rows) > max_rows:
            raise PostgresToolError(
                "BACKUP_TOOL_FAILED",
                f"bounded query returned more than {max_rows} rows",
            )
        return rows


def _quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _redact(text: str) -> str:
    return re.sub(r"(password=)\S+", r"\1***", text)
