"""Separate operator planning from designated project-consumer execution reports."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Principal, require_operator, require_viewer
from modelforge_api.api.routes.serving import (
    Service as Serving,
)
from modelforge_api.api.routes.serving import (
    authenticate_rag_embedding_client,
)
from modelforge_api.db import get_session
from modelforge_api.domain.selected_model_comparison import (
    ComparisonCancel,
    ComparisonClaim,
    ComparisonCreate,
    ComparisonFinish,
    ComparisonList,
    ComparisonProgress,
    ComparisonResponse,
    ComparisonResult,
)
from modelforge_api.persistence.models import ServiceClient
from modelforge_api.services.audit import AuditContext
from modelforge_api.services.selected_model_comparison import SelectedModelComparisonService

router = APIRouter(prefix="/api/v1/selected-model-comparisons", tags=["selected-model-comparisons"])
Client = Annotated[ServiceClient, Depends(authenticate_rag_embedding_client)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=10000)]


def operator_service(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_viewer)],
) -> SelectedModelComparisonService:
    return SelectedModelComparisonService(session, audit_context=AuditContext(
        "operator", principal.subject, getattr(request.state, "correlation_id", None),
    ))


def consumer_service(request: Request, response: Response, serving: Serving, client: Client) -> SelectedModelComparisonService:
    response.headers["Cache-Control"] = "no-store"
    return SelectedModelComparisonService(serving.session, audit_context=AuditContext(
        "service_client", str(client.id), getattr(request.state, "correlation_id", None),
    ))


OperatorService = Annotated[SelectedModelComparisonService, Depends(operator_service)]
ConsumerService = Annotated[SelectedModelComparisonService, Depends(consumer_service)]


@router.get("", response_model=ComparisonList, dependencies=[Depends(require_viewer)])
def history(service: OperatorService, project_binding_id: UUID | None = None,
            limit: Limit = 50, offset: Offset = 0) -> ComparisonList:
    return service.list(project_binding_id=project_binding_id, limit=limit, offset=offset)


@router.post("", response_model=ComparisonResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_operator)])
def create(body: ComparisonCreate, service: OperatorService) -> ComparisonResponse:
    return service.create(body)


@router.get("/assigned", response_model=ComparisonList)
def assigned(service: ConsumerService, client: Client, limit: Limit = 50) -> ComparisonList:
    return service.assigned(client, limit=limit)


@router.get("/{comparison_id}", response_model=ComparisonResponse, dependencies=[Depends(require_viewer)])
def detail(comparison_id: UUID, service: OperatorService) -> ComparisonResponse:
    return service.get(comparison_id)


@router.post("/{comparison_id}/cancel", response_model=ComparisonResponse,
             dependencies=[Depends(require_operator)])
def cancel(comparison_id: UUID, body: ComparisonCancel, service: OperatorService) -> ComparisonResponse:
    return service.cancel(comparison_id, body)


@router.post("/{comparison_id}/claim", response_model=ComparisonClaim)
def claim(comparison_id: UUID, service: ConsumerService, client: Client) -> ComparisonClaim:
    return service.claim(comparison_id, client)


@router.post("/{comparison_id}/progress", response_model=ComparisonResponse)
def progress(comparison_id: UUID, body: ComparisonProgress, service: ConsumerService,
             client: Client) -> ComparisonResponse:
    return service.progress(comparison_id, body, client)


@router.post("/{comparison_id}/result", response_model=ComparisonResponse)
def result(comparison_id: UUID, body: ComparisonResult, service: ConsumerService,
           client: Client) -> ComparisonResponse:
    return service.result(comparison_id, body, client)


@router.post("/{comparison_id}/finish", response_model=ComparisonResponse)
def finish(comparison_id: UUID, body: ComparisonFinish, service: ConsumerService,
           client: Client) -> ComparisonResponse:
    return service.finish(comparison_id, body, client)
