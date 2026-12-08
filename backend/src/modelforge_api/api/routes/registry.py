from __future__ import annotations

import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import require_admin, require_operator, require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.registry import (
    ArtifactCreate,
    ArtifactResponse,
    CapacityDecision,
    DerivedArtifactCreate,
    DerivedArtifactResponse,
    ModelCreate,
    ModelResponse,
    ModelUpdate,
    Page,
    RevisionCreate,
    RevisionResponse,
    StorageRootCreate,
    StorageRootObservation,
    StorageRootResponse,
    StorageRootUpdate,
    VerifyResponse,
)
from modelforge_api.services.registry import RegistryService

router = APIRouter(
    prefix="/api/v1", tags=["model-registry"], dependencies=[Depends(require_viewer)]
)


def get_registry_service(session: Annotated[Session, Depends(get_session)]) -> RegistryService:
    return RegistryService(session)


Service = Annotated[RegistryService, Depends(get_registry_service)]


def page_values[T: BaseModel](items: list[T], page: int, page_size: int) -> Page[T]:
    total = len(items)
    start = (page - 1) * page_size
    return Page(
        items=items[start : start + page_size],
        page=page,
        page_size=page_size,
        total=total,
        pages=math.ceil(total / page_size) if total else 0,
    )


@router.get("/models", response_model=Page[ModelResponse])
def list_models(
    service: Service,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    search: str | None = None,
    lifecycle: str | None = None,
    source_type: str | None = None,
) -> Page[ModelResponse]:
    return service.list_models(
        page=page,
        page_size=page_size,
        search=search,
        lifecycle=lifecycle,
        source_type=source_type,
    )


@router.post(
    "/models",
    response_model=ModelResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_operator)],
)
def create_model(request: ModelCreate, service: Service) -> ModelResponse:
    return service.create_model(request)


@router.get("/models/{model_id}", response_model=ModelResponse)
def get_model(model_id: uuid.UUID, service: Service) -> ModelResponse:
    return service.get_model(model_id)


@router.patch(
    "/models/{model_id}",
    response_model=ModelResponse,
    dependencies=[Depends(require_operator)],
)
def update_model(model_id: uuid.UUID, request: ModelUpdate, service: Service) -> ModelResponse:
    return service.update_model(model_id, request)


@router.post(
    "/models/{model_id}/deprecate",
    response_model=ModelResponse,
    dependencies=[Depends(require_admin)],
)
def deprecate_model(model_id: uuid.UUID, service: Service) -> ModelResponse:
    return service.deprecate_model(model_id)


@router.post(
    "/models/{model_id}/archive",
    response_model=ModelResponse,
    dependencies=[Depends(require_admin)],
)
def archive_model(model_id: uuid.UUID, service: Service) -> ModelResponse:
    return service.archive_model(model_id)


@router.delete(
    "/models/{model_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
def delete_model(model_id: uuid.UUID, service: Service) -> Response:
    service.delete("model", model_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/models/{model_id}/revisions", response_model=Page[RevisionResponse])
def list_revisions(
    model_id: uuid.UUID,
    service: Service,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[RevisionResponse]:
    return page_values(service.revisions(model_id), page, page_size)


@router.post(
    "/models/{model_id}/revisions",
    response_model=RevisionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_operator)],
)
def create_revision(
    model_id: uuid.UUID, request: RevisionCreate, service: Service
) -> RevisionResponse:
    return service.create_revision(model_id, request)


@router.delete(
    "/revisions/{revision_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
def delete_revision(revision_id: uuid.UUID, service: Service) -> Response:
    service.delete("model_revision", revision_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/revisions/{revision_id}/artifacts", response_model=Page[ArtifactResponse])
def list_artifacts(
    revision_id: uuid.UUID,
    service: Service,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[ArtifactResponse]:
    return page_values(service.artifacts(revision_id), page, page_size)


@router.post(
    "/revisions/{revision_id}/artifacts",
    response_model=ArtifactResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_operator)],
)
def create_artifact(
    revision_id: uuid.UUID, request: ArtifactCreate, service: Service
) -> ArtifactResponse:
    return service.create_artifact(revision_id, request)


@router.delete(
    "/artifacts/{artifact_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
def delete_artifact(artifact_id: uuid.UUID, service: Service) -> Response:
    service.delete("model_artifact", artifact_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/artifacts/{artifact_id}/verify",
    response_model=VerifyResponse,
    dependencies=[Depends(require_operator)],
)
def verify_artifact(
    artifact_id: uuid.UUID, location_id: uuid.UUID, service: Service
) -> VerifyResponse:
    return service.verify_artifact(artifact_id, location_id)


@router.get(
    "/revisions/{revision_id}/derived-artifacts", response_model=Page[DerivedArtifactResponse]
)
def list_derived_artifacts(
    revision_id: uuid.UUID,
    service: Service,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[DerivedArtifactResponse]:
    return page_values(service.derived(revision_id), page, page_size)


@router.post(
    "/derived-artifacts",
    response_model=DerivedArtifactResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_operator)],
)
def create_derived_artifact(
    request: DerivedArtifactCreate, service: Service
) -> DerivedArtifactResponse:
    return service.create_derived(request)


@router.delete(
    "/derived-artifacts/{artifact_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
def delete_derived_artifact(artifact_id: uuid.UUID, service: Service) -> Response:
    service.delete("derived_artifact", artifact_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/storage-roots", response_model=list[StorageRootResponse])
def list_storage_roots(
    service: Service, node_id: uuid.UUID | None = None
) -> list[StorageRootResponse]:
    return service.storage_roots(node_id)


@router.post(
    "/storage-roots",
    response_model=StorageRootResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
def create_storage_root(request: StorageRootCreate, service: Service) -> StorageRootResponse:
    return service.create_storage_root(request)


@router.patch(
    "/storage-roots/{root_id}",
    response_model=StorageRootResponse,
    dependencies=[Depends(require_admin)],
)
def update_storage_root(
    root_id: uuid.UUID, request: StorageRootUpdate, service: Service
) -> StorageRootResponse:
    return service.update_storage_root(root_id, request)


@router.post(
    "/storage-roots/{root_id}/observations",
    response_model=StorageRootResponse,
    dependencies=[Depends(require_operator)],
)
def observe_storage_root(
    root_id: uuid.UUID, request: StorageRootObservation, service: Service
) -> StorageRootResponse:
    return service.observe_storage_root(root_id, request)


@router.get(
    "/storage-roots/{root_id}/capacity",
    response_model=CapacityDecision,
    dependencies=[Depends(require_operator)],
)
def check_capacity(root_id: uuid.UUID, requested_bytes: int, service: Service) -> CapacityDecision:
    return service.check_capacity(root_id, requested_bytes)


@router.delete(
    "/storage-roots/{root_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
def delete_storage_root(root_id: uuid.UUID, service: Service) -> Response:
    service.delete("storage_root", root_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
