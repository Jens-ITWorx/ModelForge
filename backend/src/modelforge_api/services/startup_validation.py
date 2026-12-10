"""Fail-fast configuration and compatibility validation.

A control plane that starts against a schema it does not understand, or in production with a
development secret, is worse than one that refuses to start: it looks healthy while writing state
nobody can trust. Everything here is checked before the first request is served, and every failure
is typed and names the setting at fault.

The rules are deliberately asymmetric. Development is permissive because that is what development
is for; production is strict, and a production process is never allowed to fall back to a
development default silently.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from sqlalchemy import Engine, text

from modelforge_api.domain.operator_identity import parse_operator_identities
from modelforge_api.domain.release import (
    MINIMUM_POSTGRES_MAJOR,
    Compatibility,
    schema_compatibility,
    upgrade_required,
)
from modelforge_api.settings import Settings

#: Credentials that ship in the development compose file. A production process using one of these
#: is not configured, it is unconfigured, and saying so at startup costs nothing.
DEVELOPMENT_CREDENTIALS = frozenset({"modelforge", "postgres", "password", "changeme", "admin"})

MINIMUM_OPERATOR_KEY_LENGTH = 32
AUDIT_RUNTIME_ROLE = "modelforge_runtime"
AUDIT_OWNER_ROLE = "modelforge"

_AUDIT_ROLE_CATALOG = """
with append_function as (
    select procedure.oid, procedure.proowner, procedure.prosecdef,
           procedure.prosrc,
           coalesce(pg_catalog.array_to_string(procedure.proconfig, ','), '') as proconfig
    from pg_catalog.pg_proc as procedure
    where procedure.oid = pg_catalog.to_regprocedure(
        'modelforge_audit.append_event_v2(uuid,timestamptz,text,text,text,text,text,text,text,jsonb,bigint,bigint,text,text,bigint,bigint,text)'
    )
      and procedure.prokind = 'f'
), guard_function as (
    select procedure.oid, procedure.proowner, procedure.prosecdef,
           procedure.prosrc,
           coalesce(pg_catalog.array_to_string(procedure.proconfig, ','), '') as proconfig
    from pg_catalog.pg_proc as procedure
    join pg_catalog.pg_namespace as namespace on namespace.oid = procedure.pronamespace
    where namespace.nspname = 'modelforge_audit'
      and procedure.proname = 'enforce_owner_mutation'
      and pg_catalog.pg_get_function_identity_arguments(procedure.oid) = ''
      and procedure.prokind = 'f'
)
select role.rolname as current_role,
       {session_role} as session_role,
       role.rolsuper as current_role_superuser,
       role.rolcreaterole as current_role_createrole,
       role.rolcreatedb as current_role_createdb,
       role.rolreplication as current_role_replication,
       role.rolbypassrls as current_role_bypassrls,
       role.rolinherit as current_role_inherit,
       pg_catalog.pg_has_role(role.rolname, 'modelforge', 'member') as owner_member,
       (select count(*) from pg_catalog.pg_auth_members as membership
        join pg_catalog.pg_roles as member on member.oid = membership.member
        where member.rolname = role.rolname) as runtime_membership_count,
       (select count(*) from pg_catalog.pg_class as relation
        join pg_catalog.pg_namespace as namespace on namespace.oid = relation.relnamespace
        where namespace.nspname = 'public'
          and relation.relname in ('audit_events', 'audit_chain_heads')
          and pg_catalog.pg_get_userbyid(relation.relowner) = 'modelforge') as owner_table_count,
       (select count(*) from pg_catalog.pg_class as relation
        join pg_catalog.pg_namespace as namespace on namespace.oid = relation.relnamespace
        where namespace.nspname = 'public'
          and relation.relname in ('audit_events', 'audit_chain_heads')
          and pg_catalog.pg_get_userbyid(relation.relowner) = role.rolname) as runtime_owned_table_count,
       pg_catalog.pg_get_userbyid(database.datdba) = role.rolname as runtime_owns_database,
       pg_catalog.pg_get_userbyid(public_schema.nspowner) = role.rolname as runtime_owns_public_schema,
       pg_catalog.has_table_privilege(role.rolname, 'public.audit_events', 'SELECT')
         and pg_catalog.has_table_privilege(role.rolname, 'public.audit_chain_heads', 'SELECT')
         as audit_select,
       pg_catalog.has_table_privilege(
           role.rolname, 'public.audit_events',
           'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'
       ) or pg_catalog.has_table_privilege(
           role.rolname, 'public.audit_chain_heads',
           'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'
       ) as forbidden_audit_table_privilege,
       pg_catalog.has_schema_privilege(role.rolname, 'public', 'CREATE')
         or pg_catalog.has_schema_privilege(role.rolname, 'modelforge_audit', 'CREATE')
         as forbidden_schema_create,
       pg_catalog.has_database_privilege(role.rolname, pg_catalog.current_database(), 'CREATE,TEMP')
         as forbidden_database_privilege,
       (select count(*) = 1 from append_function) as append_exists,
       coalesce((select pg_catalog.pg_get_userbyid(proowner) = 'modelforge'
                 from append_function), false) as append_owner,
       coalesce((select prosecdef from append_function), false) as append_security_definer,
       coalesce((select proconfig = 'search_path=pg_catalog' from append_function), false)
         as append_fixed_search_path,
       coalesce((select pg_catalog.encode(
                    pg_catalog.sha256(pg_catalog.convert_to(prosrc, 'UTF8')), 'hex'
                 ) = 'c9154911f1b1b70f77fe2642de156c98358cd0423f0c3e2a75bc4f1ee4409a86'
                 from append_function), false)
         as append_body_exact,
       coalesce((select pg_catalog.has_function_privilege(role.rolname, oid, 'EXECUTE')
                 from append_function), false) as runtime_append_execute,
       coalesce((select exists (
           select 1
           from pg_catalog.aclexplode(
               coalesce(procedure.proacl, pg_catalog.acldefault('f', procedure.proowner))
           ) as acl
           where acl.grantee = 0 and acl.privilege_type = 'EXECUTE'
       ) from pg_catalog.pg_proc as procedure
       where procedure.oid = (select oid from append_function)), true) as public_append_execute,
       (select count(*) = 1 from guard_function) as guard_exists,
       coalesce((select pg_catalog.pg_get_userbyid(proowner) = 'modelforge'
                 from guard_function), false) as guard_owner,
       coalesce((select not prosecdef from guard_function), false) as guard_security_invoker,
       coalesce((select proconfig = 'search_path=pg_catalog' from guard_function), false)
         as guard_fixed_search_path,
       coalesce((select pg_catalog.encode(
                    pg_catalog.sha256(pg_catalog.convert_to(prosrc, 'UTF8')), 'hex'
                 ) = '8af5fc31f3b2c729445baaae902eccd9cb3d70b257d0a19e6399f538ee43c6bf'
                 from guard_function), false)
         as guard_body_exact,
       coalesce((select not pg_catalog.has_function_privilege(role.rolname, oid, 'EXECUTE')
                 from guard_function), false) as runtime_cannot_execute_guard,
       (select count(*) from pg_catalog.pg_trigger as trigger
        join pg_catalog.pg_class as relation on relation.oid = trigger.tgrelid
        join pg_catalog.pg_namespace as namespace on namespace.oid = relation.relnamespace
        join pg_catalog.pg_proc as procedure on procedure.oid = trigger.tgfoid
        join pg_catalog.pg_namespace as function_namespace
          on function_namespace.oid = procedure.pronamespace
        where not trigger.tgisinternal and trigger.tgenabled = 'O'
          and namespace.nspname = 'public'
          and trigger.tgqual is null and trigger.tgnargs = 0
          and ((relation.relname = 'audit_events'
                and trigger.tgname = 'trg_modelforge_audit_events_owner'
                and trigger.tgtype = 31)
            or (relation.relname = 'audit_events'
                and trigger.tgname = 'trg_modelforge_audit_events_truncate_owner'
                and trigger.tgtype = 34)
            or (relation.relname = 'audit_chain_heads'
                and trigger.tgname = 'trg_modelforge_audit_head_owner'
                and trigger.tgtype = 31)
            or (relation.relname = 'audit_chain_heads'
                and trigger.tgname = 'trg_modelforge_audit_head_truncate_owner'
                and trigger.tgtype = 34))
          and function_namespace.nspname = 'modelforge_audit'
          and procedure.proname = 'enforce_owner_mutation') as protected_trigger_count,
       (select count(*) from pg_catalog.pg_proc as procedure
        join pg_catalog.pg_namespace as namespace on namespace.oid = procedure.pronamespace
        where namespace.nspname not in ('pg_catalog', 'information_schema')
          and procedure.oid <> coalesce((select oid from append_function), 0)
          and pg_catalog.has_function_privilege(role.rolname, procedure.oid, 'EXECUTE'))
         as unexpected_function_execute_count
from pg_catalog.pg_roles as role
join pg_catalog.pg_database as database on database.datname = pg_catalog.current_database()
join pg_catalog.pg_namespace as public_schema on public_schema.nspname = 'public'
where role.rolname = {role}
"""

# Startup must check the authenticated caller. Restore checks the catalog for the provisioned
# runtime role as the isolated database owner before committing any grants.
AUDIT_RUNTIME_BOUNDARY_SQL = _AUDIT_ROLE_CATALOG.format(role="current_user", session_role="session_user")
RESTORED_RUNTIME_BOUNDARY_SQL = _AUDIT_ROLE_CATALOG.format(
    role="'modelforge_runtime'", session_role="role.rolname",
)



class StartupFailureCode(StrEnum):
    MISSING_REQUIRED_SETTING = "MISSING_REQUIRED_SETTING"
    INSECURE_PRODUCTION_SETTING = "INSECURE_PRODUCTION_SETTING"
    INVALID_URL = "INVALID_URL"
    INVALID_STORAGE_ROOT = "INVALID_STORAGE_ROOT"
    INCOMPATIBLE_DATABASE = "INCOMPATIBLE_DATABASE"
    IMPOSSIBLE_POLICY = "IMPOSSIBLE_POLICY"


@dataclass(frozen=True, slots=True)
class StartupProblem:
    code: StartupFailureCode
    setting: str
    message: str

    def __str__(self) -> str:
        return f"[{self.code}] {self.setting}: {self.message}"


class StartupValidationError(RuntimeError):
    """Raised when configuration cannot support a correct start."""

    def __init__(self, problems: list[StartupProblem]) -> None:
        self.problems = problems
        detail = "\n".join(f"  - {problem}" for problem in problems)
        super().__init__(
            f"ModelForge refused to start: {len(problems)} configuration "
            f"problem(s) must be resolved.\n{detail}"
        )


@dataclass
class ValidationReport:
    problems: list[StartupProblem] = field(default_factory=list)
    warnings: list[StartupProblem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def fail(self, code: StartupFailureCode, setting: str, message: str) -> None:
        self.problems.append(StartupProblem(code, setting, message))

    def warn(self, code: StartupFailureCode, setting: str, message: str) -> None:
        self.warnings.append(StartupProblem(code, setting, message))


def audit_runtime_boundary_violations(facts: Mapping[str, Any]) -> list[str]:
    """Validate the catalog facts required of the production runtime connection."""

    violations: list[str] = []

    def integer_fact(key: str) -> int:
        try:
            return int(facts.get(key, -1))
        except (TypeError, ValueError):
            return -1

    if facts.get("current_role") != AUDIT_RUNTIME_ROLE:
        violations.append("current database role is not modelforge_runtime")
    if facts.get("session_role") != AUDIT_RUNTIME_ROLE:
        violations.append("authenticated database session role is not modelforge_runtime")
    for key in (
        "current_role_superuser",
        "current_role_createrole",
        "current_role_createdb",
        "current_role_replication",
        "current_role_bypassrls",
        "current_role_inherit",
        "owner_member",
        "runtime_owns_database",
        "runtime_owns_public_schema",
        "forbidden_audit_table_privilege",
        "forbidden_schema_create",
        "forbidden_database_privilege",
        "public_append_execute",
    ):
        if facts.get(key) is not False:
            violations.append(f"catalog policy {key} must be false")
    for key in (
        "audit_select",
        "append_exists",
        "append_owner",
        "append_security_definer",
        "append_fixed_search_path",
        "append_body_exact",
        "runtime_append_execute",
        "guard_exists",
        "guard_owner",
        "guard_security_invoker",
        "guard_fixed_search_path",
        "guard_body_exact",
        "runtime_cannot_execute_guard",
    ):
        if facts.get(key) is not True:
            violations.append(f"catalog policy {key} must be true")
    if integer_fact("owner_table_count") != 2:
        violations.append("modelforge must own both protected audit tables")
    if integer_fact("runtime_owned_table_count") != 0:
        violations.append("the runtime role must own no protected audit table")
    if integer_fact("runtime_membership_count") != 0:
        violations.append("the runtime role must have no SET ROLE-capable memberships")
    if integer_fact("protected_trigger_count") != 4:
        violations.append("all four protected audit mutation/truncate triggers must be enabled")
    if integer_fact("unexpected_function_execute_count") != 0:
        violations.append(
            "runtime can execute a non-system function other than canonical audit append"
        )
    return violations


def _validate_url(report: ValidationReport, setting: str, value: str, schemes: set[str]) -> None:
    parsed = urlparse(value)
    if parsed.scheme.split("+")[0] not in schemes:
        report.fail(
            StartupFailureCode.INVALID_URL,
            setting,
            f"expected one of {sorted(schemes)}, got {parsed.scheme or '(none)'!r}",
        )
        return
    if not parsed.hostname:
        report.fail(StartupFailureCode.INVALID_URL, setting, "no host in the URL")


def _validate_writable_root(report: ValidationReport, setting: str, value: Path) -> None:
    """A storage root must exist and be writable, or the first write is the one that finds out."""

    if not value.exists():
        report.fail(
            StartupFailureCode.INVALID_STORAGE_ROOT, setting, f"{value} does not exist"
        )
        return
    if not value.is_dir():
        report.fail(
            StartupFailureCode.INVALID_STORAGE_ROOT, setting, f"{value} is not a directory"
        )
        return
    probe = value / ".modelforge-write-probe"
    try:
        probe.touch()
        probe.unlink()
    except OSError as error:
        report.fail(
            StartupFailureCode.INVALID_STORAGE_ROOT, setting, f"{value} is not writable: {error}"
        )


def validate_settings(settings: Settings, *, check_storage: bool = True) -> ValidationReport:
    """Everything checkable without touching the database."""

    report = ValidationReport()
    production = settings.env == "production"

    _validate_url(report, "MODELFORGE_DATABASE_URL", settings.database_url, {"postgresql"})
    _validate_url(report, "MODELFORGE_REDIS_URL", settings.redis_url, {"redis", "rediss"})

    if settings.operator_password_hash is not None:
        if (settings.operator_api_key is None
                or len(settings.operator_api_key.get_secret_value()) < MINIMUM_OPERATOR_KEY_LENGTH):
            report.fail(
                StartupFailureCode.MISSING_REQUIRED_SETTING,
                "MODELFORGE_OPERATOR_API_KEY",
                "password login requires a separate bootstrap key of at least 32 characters for session signing",
            )
        from modelforge_api.services.operator_password import parse_password_hash

        try:
            parse_password_hash(settings.operator_password_hash.get_secret_value())
        except ValueError:
            report.fail(
                StartupFailureCode.INSECURE_PRODUCTION_SETTING,
                "MODELFORGE_OPERATOR_PASSWORD_HASH",
                "must be a canonical salted scrypt password verifier from operator_password.py",
            )

    if settings.operator_api_key is None or not settings.operator_api_key.get_secret_value():
        document = settings.operator_identities
        named_admin = document is not None and bool(document.get_secret_value()) and any(
            identity.role == "admin" and identity.expires_at > datetime.now(UTC)
            for identity in parse_operator_identities(document.get_secret_value())
        )
        if production and not named_admin:
            report.fail(
                StartupFailureCode.MISSING_REQUIRED_SETTING,
                "MODELFORGE_OPERATOR_API_KEY",
                "production requires an operator API key or an unexpired named administrator",
            )
    else:
        secret = settings.operator_api_key.get_secret_value()
        if secret.startswith(("mfop_", "mfopm_", "mfsvc_", "mfnode_", "mfenroll_")):
            report.fail(
                StartupFailureCode.INSECURE_PRODUCTION_SETTING,
                "MODELFORGE_OPERATOR_API_KEY",
                "reserved personal/machine key namespaces cannot be used as bootstrap credentials",
            )
        if production and len(secret) < MINIMUM_OPERATOR_KEY_LENGTH:
            report.fail(
                StartupFailureCode.INSECURE_PRODUCTION_SETTING,
                "MODELFORGE_OPERATOR_API_KEY",
                f"must be at least {MINIMUM_OPERATOR_KEY_LENGTH} characters in production",
            )
        if production and secret.lower() in DEVELOPMENT_CREDENTIALS:
            report.fail(
                StartupFailureCode.INSECURE_PRODUCTION_SETTING,
                "MODELFORGE_OPERATOR_API_KEY",
                "this is a well-known development value and cannot be used in production",
            )

    if production:
        parsed = urlparse(settings.database_url)
        if unquote(parsed.username or "") != AUDIT_RUNTIME_ROLE:
            report.fail(
                StartupFailureCode.INSECURE_PRODUCTION_SETTING,
                "MODELFORGE_DATABASE_URL",
                "production API connections must use the non-owner modelforge_runtime role",
            )
        if not parsed.password:
            report.fail(
                StartupFailureCode.MISSING_REQUIRED_SETTING,
                "MODELFORGE_DATABASE_URL",
                "the production runtime database URL must contain its externally supplied secret",
            )
        if (parsed.password or "").lower() in DEVELOPMENT_CREDENTIALS:
            report.fail(
                StartupFailureCode.INSECURE_PRODUCTION_SETTING,
                "MODELFORGE_DATABASE_URL",
                "the database password is a well-known development value",
            )
        if settings.migration_database_url is not None:
            report.fail(
                StartupFailureCode.INSECURE_PRODUCTION_SETTING,
                "MODELFORGE_MIGRATION_DATABASE_URL",
                "the migration/owner credential must not be present in the API process",
            )
        if settings.allow_remote_code:
            report.fail(
                StartupFailureCode.INSECURE_PRODUCTION_SETTING,
                "MODELFORGE_ALLOW_REMOTE_CODE",
                "executing remote model code is never permitted in production",
            )
        if settings.backup_encryption_key is None:
            report.fail(
                StartupFailureCode.MISSING_REQUIRED_SETTING,
                "MODELFORGE_BACKUP_ENCRYPTION_KEY",
                "production backups are encrypted; without a key no backup can be produced",
            )
        if "*" in settings.cors_origin_list:
            report.fail(
                StartupFailureCode.INSECURE_PRODUCTION_SETTING,
                "MODELFORGE_CORS_ORIGINS",
                "a wildcard origin with credentialed requests is not permitted in production",
            )
        if settings.restore_allow_production_target:
            report.warn(
                StartupFailureCode.INSECURE_PRODUCTION_SETTING,
                "MODELFORGE_RESTORE_ALLOW_PRODUCTION_TARGET",
                "restores may overwrite the live database; keep this off outside a rehearsal",
            )

    if check_storage:
        for setting, value in (
            ("MODELFORGE_ARTIFACT_ROOT", Path(settings.artifact_root)),
            ("MODELFORGE_QUARANTINE_ROOT", Path(settings.quarantine_root)),
            ("MODELFORGE_BACKUP_ROOT", settings.backup_root),
        ):
            _validate_writable_root(report, setting, value)

    # A reserve that consumes the whole device leaves nothing schedulable, which presents as
    # "no eligible node" forever rather than as the misconfiguration it is.
    if settings.scheduler_safety_reserve_percentage >= 0.5:
        report.fail(
            StartupFailureCode.IMPOSSIBLE_POLICY,
            "MODELFORGE_SCHEDULER_SAFETY_RESERVE_PERCENTAGE",
            "reserving half of every accelerator leaves no schedulable capacity",
        )
    if settings.node_offline_after_seconds <= settings.node_stale_after_seconds:
        report.fail(
            StartupFailureCode.IMPOSSIBLE_POLICY,
            "MODELFORGE_NODE_OFFLINE_AFTER_SECONDS",
            "a node cannot become offline before it becomes stale",
        )
    if settings.gateway_queue_timeout_seconds >= settings.gateway_request_timeout_seconds:
        report.fail(
            StartupFailureCode.IMPOSSIBLE_POLICY,
            "MODELFORGE_GATEWAY_QUEUE_TIMEOUT_SECONDS",
            "a request that times out before its queue wait can never be served",
        )
    return report


def validate_database(
    engine: Engine,
    report: ValidationReport,
    *,
    require_audit_boundary: bool = False,
) -> ValidationReport:
    """Schema revision and server version, read from the database rather than assumed."""

    with engine.connect() as connection:
        server_version = int(connection.exec_driver_sql("show server_version_num").scalar_one())
        revision = connection.execute(
            text("select version_num from alembic_version")
        ).scalar_one_or_none()
        boundary_facts = (
            dict(connection.execute(text(AUDIT_RUNTIME_BOUNDARY_SQL)).mappings().one())
            if require_audit_boundary
            else None
        )

    major = server_version // 10000
    if major < MINIMUM_POSTGRES_MAJOR:
        report.fail(
            StartupFailureCode.INCOMPATIBLE_DATABASE,
            "PostgreSQL",
            f"server major version {major} is below the supported minimum "
            f"{MINIMUM_POSTGRES_MAJOR}",
        )

    compatibility = schema_compatibility(revision)
    if compatibility is not Compatibility.COMPATIBLE:
        report.fail(
            StartupFailureCode.INCOMPATIBLE_DATABASE,
            "alembic_version",
            f"schema revision {revision or '(none)'} is {compatibility}; "
            f"{upgrade_required(compatibility)}",
        )
    if boundary_facts is not None:
        boundary_violations = audit_runtime_boundary_violations(boundary_facts)
        if boundary_violations:
            report.fail(
                StartupFailureCode.INCOMPATIBLE_DATABASE,
                "PostgreSQL audit runtime boundary",
                "; ".join(boundary_violations),
            )
    return report


def validate_startup(settings: Settings, engine: Engine | None = None) -> ValidationReport:
    report = validate_settings(settings)
    if engine is not None:
        try:
            validate_database(
                engine,
                report,
                require_audit_boundary=settings.env == "production",
            )
        except Exception as error:  # noqa: BLE001 - any failure to read the schema is fatal
            report.fail(
                StartupFailureCode.INCOMPATIBLE_DATABASE,
                "alembic_version",
                f"the schema revision could not be read: {type(error).__name__}",
            )
    return report


def enforce_startup(settings: Settings, engine: Engine | None = None) -> ValidationReport:
    """Validate and refuse to continue when production configuration cannot support a correct run.

    Outside production the same problems are reported but do not stop the process: a developer with
    no backup key should still be able to run the API, and finding out at startup rather than at
    first use is the point.
    """

    report = validate_startup(settings, engine)
    if report.problems and settings.env == "production":
        raise StartupValidationError(report.problems)
    return report
