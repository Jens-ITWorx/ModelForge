from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Principal, require_operator, require_viewer
from modelforge_api.api.routes.acquisition import get_acquisition_service
from modelforge_api.db import get_session
from modelforge_api.domain.model_updates import (
    ModelUpdateMonitorResponse,
    ModelUpdateNoticeResponse,
    ModelWatchCreate,
    ModelWatchResponse,
    ModelWatchUpdate,
)
from modelforge_api.services.acquisition import AcquisitionService
from modelforge_api.services.audit import AuditContext
from modelforge_api.services.model_updates import ModelUpdateService
from modelforge_api.settings import Settings, get_settings

router = APIRouter(prefix="/api/v1/model-updates", tags=["model-updates"],
                   dependencies=[Depends(require_viewer)])


def get_model_update_service(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    acquisition: Annotated[AcquisitionService, Depends(get_acquisition_service)],
    principal: Annotated[Principal, Depends(require_viewer)],
) -> ModelUpdateService:
    context = AuditContext("operator", principal.subject,
                           getattr(request.state, "correlation_id", None))
    return ModelUpdateService(session, acquisition, context)


Service = Annotated[ModelUpdateService, Depends(get_model_update_service)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=10000)]


@router.get("/monitor", response_model=ModelUpdateMonitorResponse)
def monitor(settings: Annotated[Settings, Depends(get_settings)]) -> ModelUpdateMonitorResponse:
    return ModelUpdateMonitorResponse(
        enabled=settings.env == "production" and settings.model_update_monitor_enabled,
        check_interval_seconds=settings.model_update_check_interval_seconds,
    )


@router.get("/watches", response_model=list[ModelWatchResponse])
def watches(service: Service, limit: Limit = 50, offset: Offset = 0) -> list[ModelWatchResponse]:
    return service.watches(limit, offset)


@router.post("/watches", response_model=ModelWatchResponse, dependencies=[Depends(require_operator)])
def create(request: ModelWatchCreate, service: Service) -> ModelWatchResponse:
    return service.create(request)


@router.post("/watches/{watch_id}/check", response_model=ModelWatchResponse,
             dependencies=[Depends(require_operator)])
def check(watch_id: UUID, service: Service) -> ModelWatchResponse:
    return service.check(watch_id)


@router.patch("/watches/{watch_id}", response_model=ModelWatchResponse,
              dependencies=[Depends(require_operator)])
def change(watch_id: UUID, request: ModelWatchUpdate, service: Service) -> ModelWatchResponse:
    return service.change(watch_id, request)


@router.get("/notices", response_model=list[ModelUpdateNoticeResponse])
def notices(service: Service, limit: Limit = 50, offset: Offset = 0) -> list[ModelUpdateNoticeResponse]:
    return service.notices(limit, offset)


@router.post("/notices/{notice_id}/dismiss", response_model=ModelUpdateNoticeResponse,
             dependencies=[Depends(require_operator)])
def dismiss(notice_id: UUID, service: Service) -> ModelUpdateNoticeResponse:
    return service.dismiss(notice_id)
