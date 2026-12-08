from __future__ import annotations

import shutil
import stat
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import redis
import yaml  # type: ignore[import-untyped]
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from modelforge_api import __version__
from modelforge_api.domain.configuration_reference import SETTING_DOCS
from modelforge_api.domain.operator_identity import parse_operator_identities
from modelforge_api.domain.recovery import BackupState
from modelforge_api.domain.release import Compatibility, build_identity, schema_compatibility
from modelforge_api.domain.self_check import (
    SelfCheckActionCode,
    SelfCheckKey,
    SelfCheckNextAction,
    SelfCheckOverall,
    SelfCheckReport,
    SelfCheckResult,
    SelfCheckStatus,
)
from modelforge_api.persistence.models import (
    Accelerator,
    AcceleratorTelemetryLatest,
    BackupSet,
    CapabilityDeployment,
    ComputeNode,
    ManagedOperatorCredential,
    ManagedOperatorCredentialActivation,
    ManagedOperatorIdentity,
    SchedulerPolicyRevision,
)
from modelforge_api.services.manifest_registry import ManifestRegistry
from modelforge_api.settings import Settings

_NEXT_ACTIONS: dict[SelfCheckKey, tuple[SelfCheckActionCode, str]] = {
    SelfCheckKey.API: (
        SelfCheckActionCode.REVIEW_API_IDENTITY,
        "Confirm the API service and version against the intended deployment.",
    ),
    SelfCheckKey.DATABASE: (
        SelfCheckActionCode.CHECK_DATABASE,
        "Review database reachability and schema compatibility.",
    ),
    SelfCheckKey.REDIS: (
        SelfCheckActionCode.CHECK_REDIS,
        "Review Redis availability and its configured connection.",
    ),
    SelfCheckKey.MANIFESTS: (
        SelfCheckActionCode.REVIEW_MANIFESTS,
        "Review the authoritative manifest files and their deployment mount.",
    ),
    SelfCheckKey.STORAGE: (
        SelfCheckActionCode.REVIEW_STORAGE,
        "Review storage root availability and capacity evidence.",
    ),
    SelfCheckKey.NODES: (
        SelfCheckActionCode.REVIEW_NODE_FRESHNESS,
        "Review node heartbeat freshness and enrollment state.",
    ),
    SelfCheckKey.SCHEDULER: (
        SelfCheckActionCode.REVIEW_SCHEDULER_INPUTS,
        "Review scheduler policy and registered accelerator inputs.",
    ),
    SelfCheckKey.DEPLOYMENTS: (
        SelfCheckActionCode.REVIEW_DEPLOYMENTS,
        "Review stable production deployment records.",
    ),
    SelfCheckKey.BACKUP: (
        SelfCheckActionCode.VERIFY_BACKUP_PAYLOAD,
        "Review the latest verified backup and its retained payload.",
    ),
    SelfCheckKey.CREDENTIALS: (
        SelfCheckActionCode.REVIEW_CREDENTIALS,
        "Review credential source and expiry metadata without exposing secrets.",
    ),
    SelfCheckKey.CONFIGURATION: (
        SelfCheckActionCode.COMPLETE_CONFIGURATION,
        "Complete documented production-required settings.",
    ),
    SelfCheckKey.RELEASE: (
        SelfCheckActionCode.VERIFY_RELEASE_IDENTITY,
        "Verify the source commit and image digest for this release.",
    ),
}


def _result(
    key: str,
    label: str,
    status: SelfCheckStatus,
    summary: str,
    *,
    detail: str | None = None,
    evidence: dict[str, Any] | None = None,
) -> SelfCheckResult:
    check_key = SelfCheckKey(key)
    action_code, action_summary = _NEXT_ACTIONS[check_key]
    return SelfCheckResult(
        key=check_key,
        label=label,
        status=status,
        summary=summary,
        detail=detail,
        evidence=evidence or {},
        next_action=SelfCheckNextAction(
            code=(
                SelfCheckActionCode.NONE_REQUIRED
                if status is SelfCheckStatus.PASS
                else action_code
            ),
            summary=(
                "No operator follow-up is indicated by this check."
                if status is SelfCheckStatus.PASS
                else action_summary
            ),
        ),
    )


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _rollback_failed_read(session: Session) -> None:
    """Clear a failed read transaction so later independent checks can still report truth."""

    with suppress(Exception):
        session.rollback()


def _database_check(session: Session) -> SelfCheckResult:
    try:
        session.execute(text("SELECT 1")).scalar_one()
        revision = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
        compatibility = schema_compatibility(revision)
    except Exception as exc:  # noqa: BLE001 - self-check turns dependency failures into typed state
        _rollback_failed_read(session)
        return _result(
            "database",
            "PostgreSQL and schema",
            SelfCheckStatus.UNKNOWN,
            "Database or schema identity could not be read",
            detail=type(exc).__name__,
        )
    if compatibility is not Compatibility.COMPATIBLE:
        return _result(
            "database",
            "PostgreSQL and schema",
            SelfCheckStatus.FAIL,
            f"Schema {revision or '(none)'} is {compatibility.value}",
            evidence={"schema_revision": revision, "compatibility": compatibility.value},
        )
    return _result(
        "database",
        "PostgreSQL and schema",
        SelfCheckStatus.PASS,
        f"Schema {revision} is compatible",
        evidence={"schema_revision": revision, "compatibility": compatibility.value},
    )


def _api_check(settings: Settings) -> SelfCheckResult:
    service_name = settings.service_name.strip()
    if not service_name or not __version__:
        return _result(
            "api",
            "API identity",
            SelfCheckStatus.UNKNOWN,
            "API service identity could not be established",
        )
    return _result(
        "api",
        "API identity",
        SelfCheckStatus.PASS,
        "API service identity is available",
        evidence={"service_name": service_name, "version": __version__},
    )


def _redis_check(settings: Settings) -> SelfCheckResult:
    client: redis.Redis | None = None
    try:
        client = redis.Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
        pong = bool(client.ping())
    except Exception as exc:  # noqa: BLE001 - dependency health must be reported, not raised
        return _result(
            "redis",
            "Redis",
            SelfCheckStatus.FAIL,
            "Redis did not answer the read-only health probe",
            detail=type(exc).__name__,
        )
    finally:
        if client is not None:
            with suppress(Exception):
                client.close()
    return _result(
        "redis",
        "Redis",
        SelfCheckStatus.PASS if pong else SelfCheckStatus.FAIL,
        "Redis answered PING" if pong else "Redis PING returned a non-success response",
    )


def _manifest_check(registry: ManifestRegistry) -> SelfCheckResult:
    try:
        candidates = registry.candidates()
        policies = registry.policies()
        counts = {
            "capabilities": len(registry.capabilities()),
            "projects": len(registry.projects()),
            "candidates": len(candidates.candidates),
            "benchmarks": len(registry.benchmarks()),
            "policy_sections": len(policies.model_dump()),
        }
    except (FileNotFoundError, TypeError, ValueError, yaml.YAMLError) as exc:
        return _result(
            "manifests",
            "Authoritative manifests",
            SelfCheckStatus.FAIL,
            "One or more authoritative manifests could not be loaded",
            detail=type(exc).__name__,
        )
    except Exception as exc:  # noqa: BLE001 - an unreadable manifest state is not evidence of health
        return _result(
            "manifests",
            "Authoritative manifests",
            SelfCheckStatus.UNKNOWN,
            "Authoritative manifest state could not be inspected",
            detail=type(exc).__name__,
        )
    return _result(
        "manifests",
        "Authoritative manifests",
        SelfCheckStatus.PASS,
        "All manifest classes loaded successfully",
        evidence=counts,
    )


def _storage_check(settings: Settings) -> SelfCheckResult:
    roots = {
        "artifact_root": Path(settings.artifact_root),
        "quarantine_root": Path(settings.quarantine_root),
        "backup_root": Path(settings.backup_root),
    }
    evidence: dict[str, Any] = {}
    invalid: list[str] = []
    path_unknown: list[str] = []
    capacity_unknown: list[str] = []
    for key, path in roots.items():
        entry: dict[str, Any] = {
            "path": str(path),
            "writability": "not_probed_read_only",
        }
        try:
            path_stat = path.stat()
        except (FileNotFoundError, NotADirectoryError):
            entry.update({"exists": False, "is_directory": False})
            invalid.append(key)
        except OSError as exc:
            entry.update(
                {"exists": None, "is_directory": None, "stat_error": type(exc).__name__}
            )
            path_unknown.append(key)
        else:
            is_directory = stat.S_ISDIR(path_stat.st_mode)
            entry.update({"exists": True, "is_directory": is_directory})
            if not is_directory:
                invalid.append(key)
            else:
                try:
                    usage = shutil.disk_usage(path)
                    entry.update(
                        {
                            "capacity_bytes": usage.total,
                            "free_bytes": usage.free,
                            "used_bytes": usage.used,
                        }
                    )
                except OSError as exc:
                    entry["capacity_error"] = type(exc).__name__
                    capacity_unknown.append(key)
        evidence[key] = entry
    if invalid:
        return _result(
            "storage",
            "Storage roots",
            SelfCheckStatus.FAIL,
            "One or more configured storage roots are unavailable",
            detail=", ".join(invalid),
            evidence=evidence,
        )
    if path_unknown or capacity_unknown:
        return _result(
            "storage",
            "Storage roots",
            SelfCheckStatus.UNKNOWN,
            "Storage root status or capacity could not be read for every root",
            detail=(
                "Writability is intentionally not probed by this read-only workflow; "
                "metadata unavailable for "
                f"{', '.join(path_unknown + capacity_unknown)}"
            ),
            evidence=evidence,
        )
    return _result(
        "storage",
        "Storage roots",
        SelfCheckStatus.PASS,
        "Configured storage roots exist and capacity was inspected without writes",
        detail="Writability is intentionally not probed by this read-only workflow",
        evidence=evidence,
    )


def _node_check(session: Session, settings: Settings, now: datetime) -> SelfCheckResult:
    try:
        rows = list(
            session.execute(
                select(ComputeNode.id, ComputeNode.display_name, ComputeNode.last_heartbeat_at).where(
                    ComputeNode.decommissioned_at.is_(None)
                )
            )
        )
    except Exception as exc:  # noqa: BLE001
        _rollback_failed_read(session)
        return _result(
            "nodes",
            "Compute node freshness",
            SelfCheckStatus.UNKNOWN,
            "Compute node freshness could not be evaluated",
            detail=type(exc).__name__,
        )
    if not rows:
        return _result(
            "nodes",
            "Compute node freshness",
            SelfCheckStatus.WARN,
            "No active compute nodes are enrolled",
            evidence={"active_nodes": 0},
        )

    stale: list[str] = []
    offline: list[str] = []
    unknown: list[str] = []
    ages: dict[str, float | None] = {}
    for row in rows:
        name = str(row.display_name)
        heartbeat = row.last_heartbeat_at
        if heartbeat is None:
            unknown.append(name)
            ages[name] = None
            continue
        age = max(0.0, (now - _aware(heartbeat)).total_seconds())
        ages[name] = round(age, 3)
        if age > settings.node_offline_after_seconds:
            offline.append(name)
        elif age > settings.node_stale_after_seconds:
            stale.append(name)

    evidence = {
        "active_nodes": len(rows),
        "stale_nodes": stale,
        "offline_nodes": offline,
        "heartbeat_unknown": unknown,
        "heartbeat_age_seconds": ages,
        "stale_after_seconds": settings.node_stale_after_seconds,
        "offline_after_seconds": settings.node_offline_after_seconds,
    }
    if len(offline) == len(rows):
        return _result(
            "nodes",
            "Compute node freshness",
            SelfCheckStatus.FAIL,
            "All active compute nodes are offline",
            evidence=evidence,
        )
    if unknown:
        return _result(
            "nodes",
            "Compute node freshness",
            SelfCheckStatus.UNKNOWN,
            "At least one active compute node has no heartbeat evidence",
            evidence=evidence,
        )
    if stale or offline:
        return _result(
            "nodes",
            "Compute node freshness",
            SelfCheckStatus.WARN,
            "At least one compute node is stale, offline, or has no heartbeat",
            evidence=evidence,
        )
    return _result(
        "nodes",
        "Compute node freshness",
        SelfCheckStatus.PASS,
        "All active compute nodes have fresh heartbeats",
        evidence=evidence,
    )


def _scheduler_check(session: Session, settings: Settings, now: datetime) -> SelfCheckResult:
    try:
        active_accelerators = int(
            session.scalar(
                select(func.count(Accelerator.id)).where(Accelerator.status == "active")
            )
            or 0
        )
        telemetry_missing = int(
            session.scalar(
                select(func.count(Accelerator.id))
                .select_from(Accelerator)
                .outerjoin(AcceleratorTelemetryLatest)
                .where(
                    Accelerator.status == "active",
                    AcceleratorTelemetryLatest.accelerator_id.is_(None),
                )
            )
            or 0
        )
        telemetry_stale = int(
            session.scalar(
                select(func.count(Accelerator.id))
                .join(AcceleratorTelemetryLatest)
                .where(
                    Accelerator.status == "active",
                    AcceleratorTelemetryLatest.observed_at
                    < now - timedelta(seconds=settings.scheduler_telemetry_stale_seconds),
                )
            )
            or 0
        )
        capacity_unknown = int(
            session.scalar(
                select(func.count(Accelerator.id)).where(
                    Accelerator.status == "active",
                    Accelerator.total_vram_bytes.is_(None),
                )
            )
            or 0
        )
        active_policies = list(
            session.execute(
                select(SchedulerPolicyRevision.revision).where(
                    SchedulerPolicyRevision.active.is_(True)
                ).limit(2)
            )
        )
    except Exception as exc:  # noqa: BLE001 - scheduler readiness is unknown when inputs cannot be read
        _rollback_failed_read(session)
        return _result(
            "scheduler",
            "Scheduler inputs",
            SelfCheckStatus.UNKNOWN,
            "Scheduler policy or accelerator inputs could not be read",
            detail=type(exc).__name__,
        )

    evidence: dict[str, Any] = {
        "active_accelerators": active_accelerators,
        "telemetry_missing": telemetry_missing,
        "telemetry_stale": telemetry_stale,
        "capacity_unknown": capacity_unknown,
        "active_policy_revisions": len(active_policies),
        "deployment_queue_limit": settings.scheduler_global_queue_limit,
        "telemetry_stale_after_seconds": settings.scheduler_telemetry_stale_seconds,
    }
    if active_accelerators == 0:
        return _result(
            "scheduler",
            "Scheduler inputs",
            SelfCheckStatus.UNKNOWN,
            "Scheduler readiness cannot be inferred without active accelerator inputs",
            evidence=evidence,
        )
    if telemetry_missing or telemetry_stale or capacity_unknown:
        return _result(
            "scheduler",
            "Scheduler inputs",
            SelfCheckStatus.UNKNOWN,
            "Scheduler inputs lack fresh telemetry or known accelerator capacity",
            evidence=evidence,
        )
    if len(active_policies) > 1:
        return _result(
            "scheduler",
            "Scheduler inputs",
            SelfCheckStatus.UNKNOWN,
            "Multiple active scheduler policies make the effective policy ambiguous",
            evidence=evidence,
        )
    if not active_policies:
        evidence["policy_source"] = "validated_deployment_settings"
        return _result(
            "scheduler",
            "Scheduler inputs",
            SelfCheckStatus.WARN,
            "Scheduler has accelerator inputs and is using deployment policy defaults",
            evidence=evidence,
        )
    evidence["policy_revision"] = str(active_policies[0][0])
    evidence["policy_source"] = "persisted"
    return _result(
        "scheduler",
        "Scheduler inputs",
        SelfCheckStatus.PASS,
        "Scheduler has active accelerator inputs and one persisted policy",
        evidence=evidence,
    )


def _deployment_check(session: Session) -> SelfCheckResult:
    try:
        production_count = int(
            session.scalar(
                select(func.count(CapabilityDeployment.id)).where(
                    CapabilityDeployment.status == "stable",
                    CapabilityDeployment.production.is_(True),
                )
            )
            or 0
        )
    except Exception as exc:  # noqa: BLE001
        _rollback_failed_read(session)
        return _result(
            "deployments",
            "Production capability deployments",
            SelfCheckStatus.UNKNOWN,
            "Production deployment state could not be read",
            detail=type(exc).__name__,
        )
    if production_count == 0:
        return _result(
            "deployments",
            "Production capability deployments",
            SelfCheckStatus.WARN,
            "No stable production capability deployment is active",
            evidence={"stable_production_deployments": 0},
        )
    return _result(
        "deployments",
        "Production capability deployments",
        SelfCheckStatus.PASS,
        f"{production_count} stable production deployment(s) are recorded",
        evidence={"stable_production_deployments": production_count},
    )


def _backup_check(session: Session, settings: Settings, now: datetime) -> SelfCheckResult:
    try:
        latest = session.execute(
            select(BackupSet.backup_id, BackupSet.verified_at)
            .where(
                BackupSet.state == BackupState.VERIFIED.value,
                BackupSet.verified_at.is_not(None),
            )
            .order_by(BackupSet.verified_at.desc())
            .limit(1)
        ).one_or_none()
    except Exception as exc:  # noqa: BLE001
        _rollback_failed_read(session)
        return _result(
            "backup",
            "Verified backup freshness",
            SelfCheckStatus.UNKNOWN,
            "Backup freshness could not be read",
            detail=type(exc).__name__,
        )
    if latest is None or latest.verified_at is None:
        return _result(
            "backup",
            "Verified backup freshness",
            SelfCheckStatus.WARN,
            "No verified backup is recorded",
            evidence={"verified_backup": False},
        )
    age = max(0.0, (now - _aware(latest.verified_at)).total_seconds())
    stale = age > settings.backup_stale_after_seconds
    return _result(
        "backup",
        "Verified backup freshness",
        SelfCheckStatus.WARN if stale else SelfCheckStatus.PASS,
        "Newest verified backup is stale" if stale else "Newest verified backup is within policy age",
        evidence={
            "backup_id": latest.backup_id,
            "age_seconds": round(age, 3),
            "stale_after_seconds": settings.backup_stale_after_seconds,
        },
    )


def _credentials_check(
    session: Session, settings: Settings, now: datetime
) -> SelfCheckResult:
    document = settings.operator_identities
    try:
        deployment_identities = (
            parse_operator_identities(document.get_secret_value())
            if document is not None and document.get_secret_value()
            else ()
        )
    except ValueError as exc:
        return _result(
            "credentials",
            "Operator credential metadata",
            SelfCheckStatus.UNKNOWN,
            "Deployment operator credential metadata could not be parsed",
            detail=type(exc).__name__,
        )

    deployment_roles = {role: 0 for role in ("viewer", "operator", "admin")}
    deployment_expired = 0
    deployment_expiring = 0
    expiring_before = now + timedelta(days=7)
    deployment_admins = 0
    for identity in deployment_identities:
        deployment_roles[identity.role] += 1
        expires_at = _aware(identity.expires_at)
        if expires_at <= now:
            deployment_expired += 1
        elif expires_at <= expiring_before:
            deployment_expiring += 1
        if identity.role == "admin" and expires_at > now:
            deployment_admins += 1

    try:
        enabled_rows = list(
            session.execute(
                select(ManagedOperatorIdentity.role, func.count(ManagedOperatorIdentity.slug))
                .where(ManagedOperatorIdentity.enabled.is_(True))
                .group_by(ManagedOperatorIdentity.role)
            )
        )
        usable_managed = int(
            session.scalar(
                select(func.count(ManagedOperatorCredential.id))
                .join(ManagedOperatorIdentity)
                .join(ManagedOperatorCredentialActivation)
                .where(
                    ManagedOperatorIdentity.enabled.is_(True),
                    ManagedOperatorCredential.revoked_at.is_(None),
                    ManagedOperatorCredential.superseded_at.is_(None),
                    ManagedOperatorCredential.expires_at > now,
                )
            )
            or 0
        )
        usable_managed_admins = int(
            session.scalar(
                select(func.count(ManagedOperatorCredential.id))
                .join(ManagedOperatorIdentity)
                .join(ManagedOperatorCredentialActivation)
                .where(
                    ManagedOperatorIdentity.enabled.is_(True),
                    ManagedOperatorIdentity.role == "admin",
                    ManagedOperatorCredential.revoked_at.is_(None),
                    ManagedOperatorCredential.superseded_at.is_(None),
                    ManagedOperatorCredential.expires_at > now,
                )
            )
            or 0
        )
        managed_expired = int(
            session.scalar(
                select(func.count(ManagedOperatorCredential.id))
                .join(ManagedOperatorIdentity)
                .where(
                    ManagedOperatorIdentity.enabled.is_(True),
                    ManagedOperatorCredential.revoked_at.is_(None),
                    ManagedOperatorCredential.superseded_at.is_(None),
                    ManagedOperatorCredential.expires_at <= now,
                )
            )
            or 0
        )
        managed_expiring = int(
            session.scalar(
                select(func.count(ManagedOperatorCredential.id))
                .join(ManagedOperatorIdentity)
                .where(
                    ManagedOperatorIdentity.enabled.is_(True),
                    ManagedOperatorCredential.revoked_at.is_(None),
                    ManagedOperatorCredential.superseded_at.is_(None),
                    ManagedOperatorCredential.expires_at > now,
                    ManagedOperatorCredential.expires_at <= expiring_before,
                )
            )
            or 0
        )
    except Exception as exc:  # noqa: BLE001 - credential store state is unknown when unreadable
        _rollback_failed_read(session)
        return _result(
            "credentials",
            "Operator credential metadata",
            SelfCheckStatus.UNKNOWN,
            "Managed operator credential metadata could not be read",
            detail=type(exc).__name__,
            evidence={
                "deployment_identity_count": len(deployment_identities),
                "deployment_roles": deployment_roles,
                "deployment_expired_identities": deployment_expired,
                "deployment_expiring_within_7_days": deployment_expiring,
            },
        )

    managed_roles = {str(role): int(count) for role, count in enabled_rows}
    legacy_admin_configured = _legacy_admin_token_configured(settings.operator_api_key)
    password_session_configured = (
        legacy_admin_configured and _configured(settings.operator_password_hash)
    )
    sources: list[str] = []
    if legacy_admin_configured:
        sources.append("legacy_operator_api_key")
    if deployment_identities:
        sources.append("deployment_operator_identities")
    if managed_roles:
        sources.append("managed_operator_identities")
    if password_session_configured:
        sources.append("operator_password_session")
    administrator_available = bool(
        legacy_admin_configured or deployment_admins or usable_managed_admins
    )
    evidence = {
        "configured_sources": sources,
        "deployment_identity_count": len(deployment_identities),
        "deployment_roles": deployment_roles,
        "deployment_expired_identities": deployment_expired,
        "deployment_expiring_within_7_days": deployment_expiring,
        "managed_enabled_identities_by_role": managed_roles,
        "managed_usable_credentials": usable_managed,
        "managed_usable_admin_credentials": usable_managed_admins,
        "managed_expired_credentials": managed_expired,
        "managed_expiring_within_7_days": managed_expiring,
        "operator_password_session_configured": password_session_configured,
        "administrator_metadata_present": administrator_available,
    }
    if not sources:
        return _result(
            "credentials",
            "Operator credential metadata",
            SelfCheckStatus.FAIL,
            "No operator credential source is configured",
            evidence=evidence,
        )
    if not administrator_available:
        return _result(
            "credentials",
            "Operator credential metadata",
            SelfCheckStatus.FAIL,
            "No usable administrator credential is represented in available metadata",
            evidence=evidence,
        )
    if deployment_expired or deployment_expiring or managed_expired or managed_expiring:
        return _result(
            "credentials",
            "Operator credential metadata",
            SelfCheckStatus.WARN,
            "One or more deployment operator credentials are expired or nearing expiry",
            evidence=evidence,
        )
    return _result(
        "credentials",
        "Operator credential metadata",
        SelfCheckStatus.PASS,
        "Credential source and administrator metadata are available",
        evidence=evidence,
    )


def _configured(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, SecretStr):
        return bool(value.get_secret_value())
    if isinstance(value, str):
        return bool(value)
    return True


def _legacy_admin_token_configured(value: object) -> bool:
    if not isinstance(value, SecretStr):
        return False
    token = value.get_secret_value()
    return bool(
        token
        and len(token) <= 512
        and not token.startswith(("mfopm_", "mfop_", "mfsvc_", "mfnode_", "mfenroll_"))
    )


def _configuration_check(settings: Settings) -> SelfCheckResult:
    if settings.env != "production":
        return _result(
            "configuration",
            "Required production configuration",
            SelfCheckStatus.PASS,
            "Production-only required-setting gate is not applicable in this environment",
            evidence={"environment": settings.env},
        )
    missing = [
        key
        for key, documentation in SETTING_DOCS.items()
        if documentation.required_in_production and not _configured(getattr(settings, key))
    ]
    if missing:
        return _result(
            "configuration",
            "Required production configuration",
            SelfCheckStatus.FAIL,
            "Required production configuration is incomplete",
            evidence={"missing_settings": sorted(missing), "environment": settings.env},
        )
    return _result(
        "configuration",
        "Required production configuration",
        SelfCheckStatus.PASS,
        "All documented production-required settings are configured",
        evidence={"environment": settings.env, "missing_settings": []},
    )


def _release_check(settings: Settings) -> SelfCheckResult:
    identity = build_identity(
        source_commit=settings.build_commit,
        built_at=settings.build_timestamp,
        image_digest=settings.build_image_digest,
    )
    missing = [
        name
        for name, value in {
            "source_commit": identity.source_commit,
            "image_digest": identity.image_digest,
        }.items()
        if not value
    ]
    status = (
        SelfCheckStatus.FAIL
        if settings.env == "production" and missing
        else SelfCheckStatus.WARN
        if missing
        else SelfCheckStatus.PASS
    )
    return _result(
        "release",
        "Release identity",
        status,
        "Release provenance is complete" if not missing else "Release provenance is incomplete",
        evidence={
            "version": identity.version,
            "channel": identity.channel,
            "source_commit": identity.source_commit,
            "image_digest": identity.image_digest,
            "missing_identity_fields": missing,
        },
    )


def run_self_check(
    session: Session,
    settings: Settings,
    registry: ManifestRegistry,
    *,
    now: datetime | None = None,
) -> SelfCheckReport:
    observed_at = _aware(now or datetime.now(UTC))
    checks = [
        _api_check(settings),
        _database_check(session),
        _redis_check(settings),
        _manifest_check(registry),
        _storage_check(settings),
        _node_check(session, settings, observed_at),
        _scheduler_check(session, settings, observed_at),
        _deployment_check(session),
        _backup_check(session, settings, observed_at),
        _credentials_check(session, settings, observed_at),
        _configuration_check(settings),
        _release_check(settings),
    ]
    if any(check.status is SelfCheckStatus.FAIL for check in checks):
        overall = SelfCheckOverall.UNHEALTHY
    elif any(check.status in {SelfCheckStatus.WARN, SelfCheckStatus.UNKNOWN} for check in checks):
        overall = SelfCheckOverall.DEGRADED
    else:
        overall = SelfCheckOverall.HEALTHY
    return SelfCheckReport(observed_at=observed_at, overall=overall, checks=checks)
