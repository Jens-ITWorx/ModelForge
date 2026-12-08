from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from modelforge_api.api.authorization import Operator, Viewer
from modelforge_api.api.routes.serving import Service as Serving
from modelforge_api.domain.model_changes import (
    ModelChangeCandidateLink,
    ModelChangeCreate,
    ModelChangeEvidenceLink,
    ModelChangeList,
    ModelChangeReject,
    ModelChangeResponse,
)
from modelforge_api.domain.projects import (
    ProjectCreate,
    ProjectRequirementCreate,
    ProjectWorkspaceResponse,
)
from modelforge_api.services.audit import AuditContext, AuditWriter
from modelforge_api.services.model_changes import ModelChangeError, ModelChangeService
from modelforge_api.services.projects import ProjectService

router = APIRouter(prefix="/api/v1/project-workspace", tags=["project-onboarding"])


def get_project_service(serving: Serving, principal: Viewer, request: Request) -> ProjectService:
    serving.audit = AuditWriter(serving.session, context=AuditContext(
        "operator", principal.subject, request.state.correlation_id,
    ))
    return ProjectService(serving)


def get_model_change_service(
    serving: Serving, principal: Viewer, request: Request
) -> ModelChangeService:
    return ModelChangeService(
        serving.session,
        AuditContext("operator", principal.subject, request.state.correlation_id),
    )


Service = Annotated[ProjectService, Depends(get_project_service)]
ChangeService = Annotated[ModelChangeService, Depends(get_model_change_service)]


def _change_error(exc: ModelChangeError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("", response_model=list[ProjectWorkspaceResponse])
def projects(
    service: Service,
    _viewer: Viewer,
    limit: int | None = Query(default=None, ge=1, le=200),
    after_key: str | None = Query(default=None, min_length=1, max_length=128),
) -> list[ProjectWorkspaceResponse]:
    if after_key is not None and limit is None:
        raise HTTPException(status_code=422, detail="after_key requires limit")
    return service.list(limit=limit, after_key=after_key)


@router.post("", response_model=ProjectWorkspaceResponse, status_code=201)
def create_project(body: ProjectCreate, service: Service, _operator: Operator) -> ProjectWorkspaceResponse:
    return service.create(body)


@router.get("/changes", response_model=ModelChangeList)
def model_changes(
    service: ChangeService,
    _viewer: Viewer,
    project_key: str | None = None,
    status: str | None = None,
    project_binding_id: UUID | None = None,
    open_only: bool = False,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ModelChangeList:
    try:
        return service.list(
            project_key=project_key,
            status=status,
            project_binding_id=project_binding_id,
            open_only=open_only,
            limit=limit,
            offset=offset,
        )
    except ModelChangeError as exc:
        raise _change_error(exc) from exc


@router.post("/changes", response_model=ModelChangeResponse, status_code=201)
def create_model_change(
    body: ModelChangeCreate, service: ChangeService, _operator: Operator
) -> ModelChangeResponse:
    try:
        return service.create(body)
    except ModelChangeError as exc:
        raise _change_error(exc) from exc


@router.get("/changes/{case_id}", response_model=ModelChangeResponse)
def model_change(case_id: UUID, service: ChangeService, _viewer: Viewer) -> ModelChangeResponse:
    try:
        return service.get(case_id)
    except ModelChangeError as exc:
        raise _change_error(exc) from exc


@router.put("/changes/{case_id}/candidate", response_model=ModelChangeResponse)
def link_model_change_candidate(
    case_id: UUID,
    body: ModelChangeCandidateLink,
    service: ChangeService,
    _operator: Operator,
) -> ModelChangeResponse:
    try:
        return service.link_candidate(case_id, body)
    except ModelChangeError as exc:
        raise _change_error(exc) from exc


@router.put("/changes/{case_id}/evidence", response_model=ModelChangeResponse)
def link_model_change_evidence(
    case_id: UUID,
    body: ModelChangeEvidenceLink,
    service: ChangeService,
    _operator: Operator,
) -> ModelChangeResponse:
    try:
        return service.link_evidence(case_id, body)
    except ModelChangeError as exc:
        raise _change_error(exc) from exc


@router.post("/changes/{case_id}/refresh", response_model=ModelChangeResponse)
def refresh_model_change(
    case_id: UUID,
    service: ChangeService,
    _operator: Operator,
    expected_version: int = Query(ge=1),
) -> ModelChangeResponse:
    try:
        return service.refresh(case_id, expected_version)
    except ModelChangeError as exc:
        raise _change_error(exc) from exc


@router.post("/changes/{case_id}/reject", response_model=ModelChangeResponse)
def reject_model_change(
    case_id: UUID,
    body: ModelChangeReject,
    service: ChangeService,
    _operator: Operator,
) -> ModelChangeResponse:
    try:
        return service.reject(case_id, body)
    except ModelChangeError as exc:
        raise _change_error(exc) from exc


@router.get("/{key}", response_model=ProjectWorkspaceResponse)
def project(key: str, service: Service, _viewer: Viewer) -> ProjectWorkspaceResponse:
    return service.detail(key)


@router.post("/{key}/requirements", response_model=ProjectWorkspaceResponse, status_code=201)
def bind_project(
    key: str, body: ProjectRequirementCreate, service: Service, _operator: Operator,
) -> ProjectWorkspaceResponse:
    return service.bind(key, body)
