"""Admin-only, read-only audit timeline API."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Admin
from modelforge_api.db import get_session
from modelforge_api.domain.audit_timeline import AuditTimelineRequest, AuditTimelineResponse
from modelforge_api.services.audit_timeline import (
    AuditTimelineCursorError,
    AuditTimelineService,
)

router = APIRouter(prefix="/api/v1/admin/audit", tags=["audit"])


def get_service(session: Annotated[Session, Depends(get_session)]) -> AuditTimelineService:
    return AuditTimelineService(session)


Service = Annotated[AuditTimelineService, Depends(get_service)]


@router.get("/events", response_model=AuditTimelineResponse)
def audit_timeline(
    query: Annotated[AuditTimelineRequest, Query()],
    service: Service,
    _admin: Admin,
) -> AuditTimelineResponse:
    try:
        return service.list_events(query)
    except AuditTimelineCursorError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
