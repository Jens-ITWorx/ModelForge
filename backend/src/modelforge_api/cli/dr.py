"""Operator disaster-recovery CLI.

Restoring over a live database is an operator action with a runbook behind it, not a remote API
call, so the destructive half of recovery lives here. Every subcommand takes typed arguments and
runs fixed operations: there is no pass-through shell, and no argument reaches a shell.

    python -m modelforge_api.cli.dr create-backup --backup-id m15-rehearsal-a --reason "..."
    python -m modelforge_api.cli.dr verify-backup --backup-id m15-rehearsal-a
    python -m modelforge_api.cli.dr plan-restore --backup-id m15-rehearsal-a --target-url ...
    python -m modelforge_api.cli.dr validate-restore --plan-id <uuid>
    python -m modelforge_api.cli.dr run-restore --plan-id <uuid> --reason "..."
    python -m modelforge_api.cli.dr readiness
    python -m modelforge_api.cli.dr bundle --backup-id m15-rehearsal-a
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.db import build_engine
from modelforge_api.domain.recovery import (
    POINT_IN_TIME_SUPPORT,
    BackupSetCreate,
    RestoreAdvanceRequest,
    RestoreMode,
    RestorePlanCreate,
    redact_database_url,
)
from modelforge_api.persistence.models import BackupSet
from modelforge_api.services.recovery import RecoveryError, RecoveryService
from modelforge_api.settings import get_settings


def _service(session: Session) -> RecoveryService:
    return RecoveryService(session, get_settings(), "operator", "dr-cli")


def _emit(payload: Any) -> None:
    print(json.dumps(payload, indent=2, default=str))


def _backup_by_id(session: Session, backup_id: str) -> BackupSet:
    record = session.scalar(select(BackupSet).where(BackupSet.backup_id == backup_id))
    if record is None:
        raise RecoveryError(404, "backup_not_found", f"no backup set named {backup_id}")
    return record


def _cmd_create_backup(session: Session, args: argparse.Namespace) -> int:
    service = _service(session)
    service.ensure_defaults()
    response = service.create_backup(
        BackupSetCreate(
            backup_id=args.backup_id,
            reason=args.reason,
            milestone=args.milestone,
            legal_hold=args.legal_hold,
            created_by=args.actor,
        )
    )
    _emit(json.loads(response.model_dump_json()))
    return 0 if response.state.value in {"CREATED", "VERIFIED"} else 1


def _cmd_verify_backup(session: Session, args: argparse.Namespace) -> int:
    service = _service(session)
    record = _backup_by_id(session, args.backup_id)
    response = service.verify_backup(record.id)
    _emit(
        {
            "backup_id": response.backup_id,
            "state": response.state.value,
            "restore_eligible": response.restore_eligible,
            "manifest_sha256": response.manifest_sha256,
            "failure_code": response.failure_code,
            "failure_reason": response.failure_reason,
            "verification": response.verification_details.get("verification", {}),
        }
    )
    return 0 if response.restore_eligible else 1


def _cmd_list_backups(session: Session, args: argparse.Namespace) -> int:
    service = _service(session)
    _emit(
        [
            {
                "backup_id": item.backup_id,
                "state": item.state.value,
                "restore_eligible": item.restore_eligible,
                "schema_revision": item.schema_revision,
                "payload_bytes": item.payload_bytes,
                "encrypted": item.encrypted,
                "verified_at": item.verified_at,
                "expires_at": item.expires_at,
            }
            for item in service.backups(args.limit)
        ]
    )
    return 0


def _cmd_plan_restore(session: Session, args: argparse.Namespace) -> int:
    service = _service(session)
    record = _backup_by_id(session, args.backup_id)
    response = service.create_restore_plan(
        RestorePlanCreate(
            backup_set_id=record.id,
            mode=RestoreMode(args.mode),
            target_environment=args.target_environment,
            target_label=args.target_label,
            database_destination=args.target_url,
            artifact_strategy=args.artifact_strategy,
            secret_strategy=args.secret_strategy,
            node_strategy=args.node_strategy,
            reason=args.reason,
            created_by=args.actor,
        )
    )
    _emit(json.loads(response.model_dump_json()))
    return 0


def _cmd_validate_restore(session: Session, args: argparse.Namespace) -> int:
    service = _service(session)
    response = service.preflight(uuid.UUID(args.plan_id))
    _emit(
        {
            "plan_id": str(response.id),
            "backup_id": response.backup_id,
            "state": response.state.value,
            "destination": response.database_destination_redacted,
            "preflight": response.preflight,
        }
    )
    return 0 if response.preflight.get("status") == "PASS" else 1


def _cmd_run_restore(session: Session, args: argparse.Namespace) -> int:
    service = _service(session)
    plan_id = uuid.UUID(args.plan_id)
    request = RestoreAdvanceRequest(actor=args.actor, reason=args.reason)
    operation = service.start_restore(plan_id, request)
    operation = service.advance_restore(operation.id, request)
    _emit(
        {
            "operation_id": str(operation.id),
            "backup_id": operation.backup_id,
            "state": operation.state.value,
            "attempt": operation.attempt,
            "phase_durations": operation.phase_durations,
            "rto_seconds": operation.rto_seconds,
            "rpo_seconds": operation.rpo_seconds,
            "validation": operation.validation_result,
            "fingerprint_diff": operation.fingerprint_diff,
            "failure_code": operation.failure_code,
            "failure_reason": operation.failure_reason,
        }
    )
    return 0 if operation.state.value == "READY" else 1


def _cmd_readiness(session: Session, _args: argparse.Namespace) -> int:
    service = _service(session)
    dashboard = service.dashboard()
    _emit(json.loads(dashboard.model_dump_json()))
    return 0 if not dashboard.unprotected_assets and not dashboard.stale_backup else 1


def _cmd_bundle(session: Session, args: argparse.Namespace) -> int:
    """Print the bounded DR bundle manifest: what an operator needs to rebuild from nothing."""

    service = _service(session)
    record = _backup_by_id(session, args.backup_id)
    backup = service.backup(record.id)
    settings = get_settings()
    _emit(
        {
            "modelforge": {
                "version": backup.modelforge_version,
                "commit": backup.modelforge_commit,
                "reference": backup.environment_fingerprint.get("source_reference"),
                "repository": record.source_repository,
            },
            "database_backup": {
                "backup_id": backup.backup_id,
                "state": backup.state.value,
                "restore_eligible": backup.restore_eligible,
                "destination_root": backup.destination_root,
                "manifest": backup.manifest_relative_path,
                "manifest_sha256": backup.manifest_sha256,
                "payload_bytes": backup.payload_bytes,
                "schema_revision": backup.schema_revision,
                "database_identity": backup.database_identity,
                "point_in_time_support": POINT_IN_TIME_SUPPORT,
            },
            "encryption": {
                "encrypted": backup.encrypted,
                "algorithm": backup.encryption_algorithm,
                "key_id": backup.encryption_key_id,
                "key_requirement": (
                    "MODELFORGE_BACKUP_ENCRYPTION_KEY must be supplied by the operator; it is "
                    "never written into a backup"
                ),
            },
            "host_configuration": {
                "backup_root": str(settings.backup_root),
                "artifact_root": settings.artifact_root,
                "quarantine_root": settings.quarantine_root,
                "config_root": str(settings.config_root),
                "database_url": redact_database_url(settings.database_url),
            },
            "artifact_recovery_plan": [
                {
                    "object": entry.object_name,
                    "type": entry.logical_asset_type,
                    "sha256": entry.sha256,
                    "size_bytes": entry.size_bytes,
                }
                for entry in backup.entries
            ],
            "node_enrollment": (
                "Issue a fresh enrollment token through /api/v1/admin/node-enrollments and "
                "revoke any credential believed lost; hardware identity is persisted so a "
                "recovered node keeps its node id."
            ),
            "external_dependencies": [
                item.asset_key
                for item in service.readiness()
                if item.readiness.value == "EXTERNAL_DEPENDENCY"
            ],
            "runbooks": [
                "docs/operations/RUNBOOK_FULL_DR.md",
                "docs/operations/RUNBOOK_DATABASE_RESTORE.md",
                "docs/operations/RUNBOOK_CONTROL_PLANE_LOSS.md",
                "docs/operations/RUNBOOK_NODE_LOSS.md",
                "docs/operations/RUNBOOK_ARTIFACT_LOSS.md",
                "docs/operations/RUNBOOK_BACKUP_FAILURE.md",
            ],
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="modelforge-dr", description="ModelForge disaster-recovery operator commands"
    )
    parser.add_argument("--database-url", default=None, help="override the control-plane database")
    subparsers = parser.add_subparsers(dest="command", required=True)

    create = subparsers.add_parser("create-backup", help="create a new backup set")
    create.add_argument("--backup-id", required=True)
    create.add_argument("--reason", required=True)
    create.add_argument("--milestone", default=None)
    create.add_argument("--legal-hold", action="store_true")
    create.add_argument("--actor", default="operator")
    create.set_defaults(handler=_cmd_create_backup)

    verify = subparsers.add_parser("verify-backup", help="verify a backup set end to end")
    verify.add_argument("--backup-id", required=True)
    verify.set_defaults(handler=_cmd_verify_backup)

    listing = subparsers.add_parser("list-backups", help="list journaled backup sets")
    listing.add_argument("--limit", type=int, default=25)
    listing.set_defaults(handler=_cmd_list_backups)

    plan = subparsers.add_parser("plan-restore", help="create a restore plan")
    plan.add_argument("--backup-id", required=True)
    plan.add_argument("--target-url", required=True)
    plan.add_argument("--target-label", required=True)
    plan.add_argument(
        "--mode", choices=[item.value for item in RestoreMode], default=RestoreMode.VALIDATION.value
    )
    plan.add_argument(
        "--target-environment", choices=["ISOLATED", "STAGING", "PRODUCTION"], default="ISOLATED"
    )
    plan.add_argument(
        "--artifact-strategy",
        choices=["NONE", "MANIFEST_ONLY", "REHYDRATE_MISSING", "RESTORE_LOCAL"],
        default="MANIFEST_ONLY",
    )
    plan.add_argument(
        "--secret-strategy", choices=["ROTATE", "RESTORE_HASHES", "MANUAL"], default="RESTORE_HASHES"
    )
    plan.add_argument(
        "--node-strategy", choices=["REUSE_CREDENTIAL", "RE_ENROLL", "NONE"], default="NONE"
    )
    plan.add_argument("--reason", required=True)
    plan.add_argument("--actor", default="operator")
    plan.set_defaults(handler=_cmd_plan_restore)

    validate = subparsers.add_parser("validate-restore", help="run the restore preflight")
    validate.add_argument("--plan-id", required=True)
    validate.set_defaults(handler=_cmd_validate_restore)

    run = subparsers.add_parser("run-restore", help="execute a restore plan to completion")
    run.add_argument("--plan-id", required=True)
    run.add_argument("--reason", required=True)
    run.add_argument("--actor", default="operator")
    run.set_defaults(handler=_cmd_run_restore)

    readiness = subparsers.add_parser("readiness", help="print recovery readiness")
    readiness.set_defaults(handler=_cmd_readiness)

    bundle = subparsers.add_parser("bundle", help="print the operator DR bundle manifest")
    bundle.add_argument("--backup-id", required=True)
    bundle.set_defaults(handler=_cmd_bundle)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    engine = build_engine(args.database_url)
    try:
        with Session(engine) as session:
            handler = args.handler
            return int(handler(session, args))
    except RecoveryError as error:
        _emit({"error": {"code": error.code, "message": error.message, "details": error.details}})
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":  # pragma: no cover - operator entry point
    sys.exit(main())
