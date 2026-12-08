"""Operator-only recovery API.

Backup creation, verification and restore *planning* are safe control-plane operations. Restore
*execution* is deliberately restricted: it can only run against an isolated destination that is
not this control plane's own database, and replacing a production database stays an operator
runbook/CLI action rather than a remote call.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Admin, require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.recovery import (
    ArtifactRecoveryCreate,
    ArtifactRecoveryResponse,
    BackupCapacityEstimate,
    BackupSetCreate,
    BackupSetResponse,
    RecoveryAssetResponse,
    RecoveryDashboard,
    RecoveryPolicyCreate,
    RecoveryPolicyResponse,
    RecoveryRetentionPreview,
    RestoreAdvanceRequest,
    RestoreOperationEventResponse,
    RestoreOperationResponse,
    RestorePlanCreate,
    RestorePlanResponse,
)
from modelforge_api.services.recovery import RecoveryService
from modelforge_api.settings import Settings, get_settings

router = APIRouter(
    prefix="/api/v1/admin/recovery",
    tags=["recovery"],
    dependencies=[Depends(require_viewer)],
)


def get_service(
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RecoveryService:
    return RecoveryService(session, settings)


Service = Annotated[RecoveryService, Depends(get_service)]


@router.get("/dashboard", response_model=RecoveryDashboard)
def dashboard(service: Service, _admin: Admin) -> RecoveryDashboard:
    return service.dashboard()


@router.get("/policies", response_model=list[RecoveryPolicyResponse])
def policies(service: Service, _admin: Admin) -> list[RecoveryPolicyResponse]:
    return service.policies()


@router.post(
    "/policies",
    response_model=RecoveryPolicyResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_policy(
    request: RecoveryPolicyCreate, service: Service, _admin: Admin
) -> RecoveryPolicyResponse:
    return service.create_policy(request)


@router.get("/assets", response_model=list[RecoveryAssetResponse])
def assets(service: Service, _admin: Admin) -> list[RecoveryAssetResponse]:
    return service.assets()


@router.get("/capacity", response_model=BackupCapacityEstimate)
def capacity(service: Service, _admin: Admin) -> BackupCapacityEstimate:
    return service.estimate_capacity()


@router.get("/backups", response_model=list[BackupSetResponse])
def backups(
    service: Service, _admin: Admin, limit: int = Query(default=100, ge=1, le=1000)
) -> list[BackupSetResponse]:
    return service.backups(limit)


@router.post(
    "/backups", response_model=BackupSetResponse, status_code=status.HTTP_201_CREATED
)
def create_backup(
    request: BackupSetCreate, service: Service, _admin: Admin
) -> BackupSetResponse:
    return service.create_backup(request)


@router.get("/backups/{backup_set_id}", response_model=BackupSetResponse)
def backup(backup_set_id: uuid.UUID, service: Service, _admin: Admin) -> BackupSetResponse:
    return service.backup(backup_set_id)


@router.post("/backups/{backup_set_id}/verify", response_model=BackupSetResponse)
def verify_backup(
    backup_set_id: uuid.UUID, service: Service, _admin: Admin
) -> BackupSetResponse:
    return service.verify_backup(backup_set_id)


@router.post("/retention/run", response_model=dict[str, int])
def apply_retention(service: Service, _admin: Admin) -> dict[str, int]:
    return service.apply_retention()


@router.get("/retention/preview", response_model=RecoveryRetentionPreview)
def preview_retention(service: Service, _admin: Admin) -> RecoveryRetentionPreview:
    return service.preview_retention()


@router.get("/restore-plans", response_model=list[RestorePlanResponse])
def restore_plans(
    service: Service, _admin: Admin, limit: int = Query(default=100, ge=1, le=1000)
) -> list[RestorePlanResponse]:
    return service.restore_plans(limit)


@router.post(
    "/restore-plans", response_model=RestorePlanResponse, status_code=status.HTTP_201_CREATED
)
def create_restore_plan(
    request: RestorePlanCreate, service: Service, _admin: Admin
) -> RestorePlanResponse:
    return service.create_restore_plan(request)


@router.get("/restore-plans/{plan_id}", response_model=RestorePlanResponse)
def restore_plan(plan_id: uuid.UUID, service: Service, _admin: Admin) -> RestorePlanResponse:
    return service.restore_plan(plan_id)


@router.post("/restore-plans/{plan_id}/preflight", response_model=RestorePlanResponse)
def preflight(plan_id: uuid.UUID, service: Service, _admin: Admin) -> RestorePlanResponse:
    return service.preflight(plan_id)


@router.post(
    "/restore-plans/{plan_id}/start",
    response_model=RestoreOperationResponse,
    status_code=status.HTTP_201_CREATED,
)
def start_restore(
    plan_id: uuid.UUID,
    request: RestoreAdvanceRequest,
    service: Service,
    _admin: Admin,
) -> RestoreOperationResponse:
    return service.start_restore(plan_id, request)


@router.get("/restore-operations", response_model=list[RestoreOperationResponse])
def restore_operations(
    service: Service, _admin: Admin, limit: int = Query(default=100, ge=1, le=1000)
) -> list[RestoreOperationResponse]:
    return service.restore_operations(limit)


@router.get("/restore-operations/{operation_id}", response_model=RestoreOperationResponse)
def restore_operation(
    operation_id: uuid.UUID, service: Service, _admin: Admin
) -> RestoreOperationResponse:
    return service.restore_operation(operation_id)


@router.post("/restore-operations/{operation_id}/advance", response_model=RestoreOperationResponse)
def advance_restore(
    operation_id: uuid.UUID,
    request: RestoreAdvanceRequest,
    service: Service,
    _admin: Admin,
) -> RestoreOperationResponse:
    return service.advance_restore(operation_id, request)


@router.get(
    "/restore-operations/{operation_id}/events",
    response_model=list[RestoreOperationEventResponse],
)
def restore_events(
    operation_id: uuid.UUID, service: Service, _admin: Admin
) -> list[RestoreOperationEventResponse]:
    return service.restore_events(operation_id)


@router.get("/artifact-recoveries", response_model=list[ArtifactRecoveryResponse])
def artifact_recoveries(
    service: Service, _admin: Admin, limit: int = Query(default=100, ge=1, le=1000)
) -> list[ArtifactRecoveryResponse]:
    return service.artifact_recoveries(limit)


@router.post(
    "/artifact-recoveries",
    response_model=ArtifactRecoveryResponse,
    status_code=status.HTTP_201_CREATED,
)
def plan_artifact_recovery(
    request: ArtifactRecoveryCreate, service: Service, _admin: Admin
) -> ArtifactRecoveryResponse:
    return service.plan_artifact_recovery(request)


@router.get("/fingerprint", response_model=dict[str, Any])
def fingerprint(service: Service, _admin: Admin) -> dict[str, Any]:
    """Bounded semantic fingerprint of the live control plane; contains no secret material."""

    return service.fingerprint()
