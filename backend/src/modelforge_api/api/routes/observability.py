from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Admin, require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.alert_notifications import (
    NotificationDeliveryResponse,
    NotificationTestResponse,
)
from modelforge_api.domain.observability import (
    ActiveSchedulerLeaseInventoryResponse,
    AlertAction,
    AlertHistoryResponse,
    AlertResponse,
    AlertRuleCreate,
    AlertRuleResponse,
    CapacitySnapshotResponse,
    IncidentResponse,
    MaintenanceWindowCreate,
    MaintenanceWindowResponse,
    OperationsOverview,
    SLIDefinitionResponse,
    SLOEvaluationResponse,
    SLOPolicyCreate,
    SLOPolicyResponse,
    TrendResponse,
    metrics,
)
from modelforge_api.domain.self_check import SelfCheckReport
from modelforge_api.persistence.models import (
    AlertHistoryEvent,
    IncidentTimelineEvent,
    OperationalIncident,
)
from modelforge_api.services.alert_notifications import AlertNotificationService
from modelforge_api.services.manifest_registry import ManifestRegistry, get_manifest_registry
from modelforge_api.services.observability import ObservabilityService
from modelforge_api.services.self_check import run_self_check
from modelforge_api.settings import Settings, get_settings

router = APIRouter(tags=["operations"], dependencies=[Depends(require_viewer)])


def get_service(session: Annotated[Session, Depends(get_session)]) -> ObservabilityService:
    return ObservabilityService(session)


Service = Annotated[ObservabilityService, Depends(get_service)]


@router.get("/metrics", response_class=Response)
def prometheus_metrics(service: Service, _admin: Admin) -> Response:
    """Admin-isolated Prometheus exposition; process metrics survive DB failure."""
    try:
        content = service.prometheus()
        metrics.gauge("modelforge_observability_degraded", {}, 0)
    except SQLAlchemyError:
        service.session.rollback()
        metrics.gauge("modelforge_observability_degraded", {}, 1)
        content = metrics.render()
    return Response(content=content, media_type="text/plain; version=0.0.4; charset=utf-8")


@router.get("/api/v1/admin/operations/overview", response_model=OperationsOverview)
def overview(service: Service, _admin: Admin) -> OperationsOverview:
    return service.overview()


@router.get("/api/v1/admin/operations/self-check", response_model=SelfCheckReport)
def self_check(
    _admin: Admin,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    registry: Annotated[ManifestRegistry, Depends(get_manifest_registry)],
) -> SelfCheckReport:
    """Run passive diagnostics only; no repair, write probe, or external action is performed."""

    return run_self_check(session, settings, registry)


@router.get(
    "/api/v1/admin/operations/notification-deliveries",
    response_model=list[NotificationDeliveryResponse],
)
def notification_deliveries(
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    _admin: Admin,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[NotificationDeliveryResponse]:
    return AlertNotificationService(session, settings).deliveries(limit)


@router.post(
    "/api/v1/admin/operations/notifications/test",
    response_model=NotificationTestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def queue_notification_test(
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    principal: Admin,
    request: Request,
) -> NotificationTestResponse:
    return AlertNotificationService(session, settings).queue_test(
        principal, getattr(request.state, "correlation_id", None)
    )


@router.get(
    "/api/v1/admin/operations/slis", response_model=list[SLIDefinitionResponse]
)
def sli_definitions(service: Service, _admin: Admin) -> list[SLIDefinitionResponse]:
    return service.definitions()


@router.get(
    "/api/v1/admin/operations/slo-policies", response_model=list[SLOPolicyResponse]
)
def slo_policies(service: Service, _admin: Admin) -> list[SLOPolicyResponse]:
    return service.policies()


@router.post(
    "/api/v1/admin/operations/slo-policies",
    response_model=SLOPolicyResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_slo_policy(
    request: SLOPolicyCreate, service: Service, _admin: Admin
) -> SLOPolicyResponse:
    return service.create_policy(request)


@router.get(
    "/api/v1/admin/operations/slo-evaluations", response_model=list[SLOEvaluationResponse]
)
def slo_evaluations(
    service: Service, _admin: Admin, limit: int = Query(default=100, ge=1, le=1000)
) -> list[SLOEvaluationResponse]:
    return service.evaluations(limit)


@router.post(
    "/api/v1/admin/operations/slo-evaluations/run",
    response_model=list[SLOEvaluationResponse],
)
def evaluate_slos(service: Service, _admin: Admin) -> list[SLOEvaluationResponse]:
    return service.evaluate_slos()


@router.get(
    "/api/v1/admin/operations/alert-rules", response_model=list[AlertRuleResponse]
)
def alert_rules(service: Service, _admin: Admin) -> list[AlertRuleResponse]:
    return service.rules()


@router.post(
    "/api/v1/admin/operations/alert-rules",
    response_model=AlertRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_alert_rule(
    request: AlertRuleCreate, service: Service, _admin: Admin
) -> AlertRuleResponse:
    return service.create_rule(request)


@router.get("/api/v1/admin/operations/alerts", response_model=list[AlertResponse])
def alerts(
    service: Service, _admin: Admin, limit: int = Query(default=200, ge=1, le=1000)
) -> list[AlertResponse]:
    return service.alerts(limit)


@router.post("/api/v1/admin/operations/alerts/evaluate", response_model=list[AlertResponse])
def evaluate_alerts(service: Service, _admin: Admin) -> list[AlertResponse]:
    return service.evaluate_alerts()


@router.post(
    "/api/v1/admin/operations/alerts/{alert_id}/acknowledge", response_model=AlertResponse
)
def acknowledge_alert(
    alert_id: uuid.UUID, request: AlertAction, service: Service, _admin: Admin
) -> AlertResponse:
    return service.acknowledge(alert_id, request)


@router.get(
    "/api/v1/admin/operations/alerts/{alert_id}/history",
    response_model=list[AlertHistoryResponse],
)
def alert_history(
    alert_id: uuid.UUID, service: Service, _admin: Admin
) -> list[AlertHistoryResponse]:
    rows = service.session.scalars(
        select(AlertHistoryEvent)
        .where(AlertHistoryEvent.alert_id == alert_id)
        .order_by(AlertHistoryEvent.occurred_at)
    )
    return [AlertHistoryResponse.model_validate(item) for item in rows]


@router.get(
    "/api/v1/admin/operations/maintenance-windows",
    response_model=list[MaintenanceWindowResponse],
)
def maintenance_windows(service: Service, _admin: Admin) -> list[MaintenanceWindowResponse]:
    return service.maintenance_windows()


@router.post(
    "/api/v1/admin/operations/maintenance-windows",
    response_model=MaintenanceWindowResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_maintenance_window(
    request: MaintenanceWindowCreate, service: Service, _admin: Admin
) -> MaintenanceWindowResponse:
    return service.create_maintenance_window(request)


@router.get("/api/v1/admin/operations/capacity", response_model=list[CapacitySnapshotResponse])
def capacity(
    service: Service, _admin: Admin, limit: int = Query(default=500, ge=1, le=5000)
) -> list[CapacitySnapshotResponse]:
    return service.capacity(limit)


@router.get(
    "/api/v1/admin/operations/active-leases",
    response_model=ActiveSchedulerLeaseInventoryResponse,
)
def active_scheduler_leases(
    service: Service,
    _admin: Admin,
    limit: int = Query(default=100, ge=1, le=500),
    sort_by: Literal["expires_at", "created_at", "priority"] = Query(default="expires_at"),
    order: Literal["asc", "desc"] = Query(default="asc"),
) -> ActiveSchedulerLeaseInventoryResponse:
    return service.active_scheduler_leases(limit=limit, sort_by=sort_by, order=order)


@router.post(
    "/api/v1/admin/operations/capacity/collect", response_model=list[CapacitySnapshotResponse]
)
def collect_capacity(service: Service, _admin: Admin) -> list[CapacitySnapshotResponse]:
    return service.collect_capacity()


@router.get("/api/v1/admin/operations/capacity/{node_id}/trend", response_model=TrendResponse)
def capacity_trend(
    node_id: uuid.UUID,
    service: Service,
    _admin: Admin,
    hours: int = Query(default=24, ge=1, le=2160),
) -> TrendResponse:
    return service.capacity_trend(node_id, hours)


@router.post("/api/v1/admin/operations/retention/run", response_model=dict[str, int])
def apply_retention(service: Service, _admin: Admin) -> dict[str, int]:
    return service.apply_retention()


@router.get("/api/v1/admin/operations/incidents", response_model=list[IncidentResponse])
def incidents(
    service: Service,
    _admin: Admin,
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[IncidentResponse]:
    if limit is None and offset:
        raise HTTPException(status_code=422, detail="offset requires limit")
    statement = select(OperationalIncident).order_by(
        OperationalIncident.last_seen_at.desc(), OperationalIncident.id
    )
    if limit is not None:
        statement = statement.offset(offset).limit(limit)
    rows = service.session.scalars(statement)
    return [IncidentResponse.model_validate(item) for item in rows]


@router.get("/api/v1/admin/operations/incidents/{incident_id}/timeline")
def incident_timeline(
    incident_id: uuid.UUID, service: Service, _admin: Admin
) -> list[dict[str, Any]]:
    rows = service.session.scalars(
        select(IncidentTimelineEvent)
        .where(IncidentTimelineEvent.incident_id == incident_id)
        .order_by(IncidentTimelineEvent.occurred_at)
    )
    return [
        {
            "id": str(item.id),
            "alert_id": str(item.alert_id) if item.alert_id else None,
            "event_type": item.event_type,
            "relation": item.relation,
            "summary": item.summary,
            "occurred_at": item.occurred_at,
        }
        for item in rows
    ]
