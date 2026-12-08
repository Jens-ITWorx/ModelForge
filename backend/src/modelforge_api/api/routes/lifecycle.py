from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Admin, require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.lifecycle_contracts import (
    ApprovalDecision,
    ApprovalPolicyCreate,
    ApprovalPolicyResponse,
    ApprovalRequestCreate,
    ApprovalRequestResponse,
    CanaryObservation,
    CleanupExecutionCreate,
    CleanupPlanCreate,
    CleanupPlanResponse,
    LifecycleEventResponse,
    LifecycleOperationResponse,
    LifecycleSubjectCreate,
    LifecycleSubjectResponse,
    PlanExecutionCreate,
    PromotionPlanCreate,
    PromotionPlanResponse,
    RetentionPolicyCreate,
    RetentionPolicyResponse,
)
from modelforge_api.services.audit import AuditContext
from modelforge_api.services.lifecycle import LifecycleService

router = APIRouter(
    prefix="/api/v1/admin/lifecycle",
    tags=["lifecycle"],
    dependencies=[Depends(require_viewer)],
)


def get_lifecycle_service(
    session: Annotated[Session, Depends(get_session)],
) -> LifecycleService:
    return LifecycleService(session)


Service = Annotated[LifecycleService, Depends(get_lifecycle_service)]


@router.get("/approval-policies", response_model=list[ApprovalPolicyResponse])
def approval_policies(service: Service, _admin: Admin) -> list[ApprovalPolicyResponse]:
    return service.policies()


@router.post(
    "/approval-policies",
    response_model=ApprovalPolicyResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_approval_policy(
    request: ApprovalPolicyCreate, service: Service, _admin: Admin
) -> ApprovalPolicyResponse:
    return service.create_policy(request)


@router.get("/subjects", response_model=list[LifecycleSubjectResponse])
def subjects(service: Service, _admin: Admin) -> list[LifecycleSubjectResponse]:
    return service.subjects()


@router.post(
    "/subjects",
    response_model=LifecycleSubjectResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_subject(
    request: LifecycleSubjectCreate, service: Service, _admin: Admin
) -> LifecycleSubjectResponse:
    return service.create_subject(request)


@router.get("/approval-requests", response_model=list[ApprovalRequestResponse])
def approval_requests(service: Service, _admin: Admin) -> list[ApprovalRequestResponse]:
    return service.approval_requests()


@router.post(
    "/approval-requests",
    response_model=ApprovalRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
def request_approval(
    request: ApprovalRequestCreate, service: Service, _admin: Admin
) -> ApprovalRequestResponse:
    return service.request_approval(request)


@router.get("/approval-requests/{approval_id}", response_model=ApprovalRequestResponse)
def approval_request(
    approval_id: uuid.UUID, service: Service, _admin: Admin
) -> ApprovalRequestResponse:
    return service.approval(approval_id)


@router.post("/approval-requests/{approval_id}/approve", response_model=ApprovalRequestResponse)
def approve_request(
    approval_id: uuid.UUID, request: ApprovalDecision, service: Service, _admin: Admin
) -> ApprovalRequestResponse:
    return service.decide_approval(approval_id, request, "approve")


@router.post("/approval-requests/{approval_id}/reject", response_model=ApprovalRequestResponse)
def reject_request(
    approval_id: uuid.UUID, request: ApprovalDecision, service: Service, _admin: Admin
) -> ApprovalRequestResponse:
    return service.decide_approval(approval_id, request, "reject")


@router.post("/approval-requests/{approval_id}/revoke", response_model=ApprovalRequestResponse)
def revoke_request(
    approval_id: uuid.UUID, request: ApprovalDecision, service: Service, _admin: Admin
) -> ApprovalRequestResponse:
    return service.decide_approval(approval_id, request, "revoke")


@router.get("/promotion-plans", response_model=list[PromotionPlanResponse])
def promotion_plans(service: Service, _admin: Admin) -> list[PromotionPlanResponse]:
    return service.plans()


@router.post(
    "/promotion-plans",
    response_model=PromotionPlanResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_promotion_plan(
    request: PromotionPlanCreate, service: Service, _admin: Admin
) -> PromotionPlanResponse:
    return service.create_plan(request)


@router.get("/promotion-plans/{plan_id}", response_model=PromotionPlanResponse)
def promotion_plan(plan_id: uuid.UUID, service: Service, _admin: Admin) -> PromotionPlanResponse:
    return service.plan(plan_id)


@router.post("/promotion-plans/{plan_id}/approve", response_model=PromotionPlanResponse)
def approve_promotion_plan(
    plan_id: uuid.UUID, request: ApprovalDecision, service: Service, _admin: Admin
) -> PromotionPlanResponse:
    return service.approve_plan(plan_id, request)


@router.post("/promotion-plans/{plan_id}/execute", response_model=LifecycleOperationResponse)
def execute_promotion_plan(
    plan_id: uuid.UUID, request: PlanExecutionCreate, service: Service, _admin: Admin
) -> LifecycleOperationResponse:
    return service.execute_plan(plan_id, request)


@router.get("/operations", response_model=list[LifecycleOperationResponse])
def operations(service: Service, _admin: Admin) -> list[LifecycleOperationResponse]:
    return service.operations()


@router.get("/operations/{operation_id}", response_model=LifecycleOperationResponse)
def operation(
    operation_id: uuid.UUID, service: Service, _admin: Admin
) -> LifecycleOperationResponse:
    return service.operation(operation_id)


@router.post("/operations/{operation_id}/canary", response_model=LifecycleOperationResponse)
def observe_canary(
    operation_id: uuid.UUID, request: CanaryObservation, service: Service, _admin: Admin,
    http_request: Request,
) -> LifecycleOperationResponse:
    return service.observe_canary(operation_id, request, audit_context=AuditContext(
        actor_type="operator", actor_id=_admin.subject,
        correlation_id=http_request.state.correlation_id,
    ))


@router.post("/operations/{operation_id}/commit", response_model=LifecycleOperationResponse)
def commit_operation(
    operation_id: uuid.UUID, request: ApprovalDecision, service: Service, _admin: Admin
) -> LifecycleOperationResponse:
    return service.commit_operation(operation_id, request)


@router.post("/operations/{operation_id}/rollback", response_model=LifecycleOperationResponse)
def rollback_operation(
    operation_id: uuid.UUID, request: ApprovalDecision, service: Service, _admin: Admin
) -> LifecycleOperationResponse:
    return service.rollback_operation(operation_id, request)


@router.post("/reconcile", response_model=dict[str, int])
def reconcile(service: Service, _admin: Admin) -> dict[str, int]:
    return {"reconciled_operations": service.reconcile_incomplete()}


@router.get("/retention-policies", response_model=list[RetentionPolicyResponse])
def retention_policies(service: Service, _admin: Admin) -> list[RetentionPolicyResponse]:
    return service.retention_policies()


@router.post(
    "/retention-policies",
    response_model=RetentionPolicyResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_retention_policy(
    request: RetentionPolicyCreate, service: Service, _admin: Admin
) -> RetentionPolicyResponse:
    return service.create_retention_policy(request)


@router.get("/cleanup-plans", response_model=list[CleanupPlanResponse])
def cleanup_plans(service: Service, _admin: Admin) -> list[CleanupPlanResponse]:
    return service.cleanup_plans()


@router.post(
    "/cleanup-plans",
    response_model=CleanupPlanResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_cleanup_plan(
    request: CleanupPlanCreate, service: Service, _admin: Admin
) -> CleanupPlanResponse:
    return service.create_cleanup_plan(request)


@router.get("/cleanup-plans/{plan_id}", response_model=CleanupPlanResponse)
def cleanup_plan(plan_id: uuid.UUID, service: Service, _admin: Admin) -> CleanupPlanResponse:
    return service.cleanup_plan(plan_id)


@router.post("/cleanup-plans/{plan_id}/execute", response_model=CleanupPlanResponse)
def execute_cleanup_plan(
    plan_id: uuid.UUID, request: CleanupExecutionCreate, service: Service, _admin: Admin
) -> CleanupPlanResponse:
    return service.execute_cleanup(plan_id, request)


@router.get("/events", response_model=list[LifecycleEventResponse])
def lifecycle_events(
    service: Service,
    _admin: Admin,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[LifecycleEventResponse]:
    return service.events(limit)
