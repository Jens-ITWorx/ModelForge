from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import require_admin, require_operator, require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.acquisition import (
    ArtifactJobResponse,
    ArtifactSetResponse,
    DiscoveryCandidate,
    DiscoverySearchRequest,
    DownloadPlanCreate,
    DownloadPlanResponse,
    UpstreamRefreshRequest,
    UpstreamSnapshotResponse,
)
from modelforge_api.services.acquisition import AcquisitionService
from modelforge_api.services.secret_slots import SecretAwareHuggingFaceProvider
from modelforge_api.settings import Settings, get_settings

router = APIRouter(
    prefix="/api/v1",
    tags=["artifact-acquisition"],
    dependencies=[Depends(require_viewer)],
)


def get_acquisition_service(
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AcquisitionService:
    provider = SecretAwareHuggingFaceProvider(session, settings)
    return AcquisitionService(session, settings, provider, credential_configured=provider.credential_configured)


Service = Annotated[AcquisitionService, Depends(get_acquisition_service)]


@router.post(
    "/discovery/search",
    response_model=list[DiscoveryCandidate],
    dependencies=[Depends(require_operator)],
)
def search(request: DiscoverySearchRequest, service: Service) -> list[DiscoveryCandidate]:
    return service.search(request)


@router.post(
    "/models/{model_id}/refresh-upstream",
    response_model=UpstreamSnapshotResponse,
    dependencies=[Depends(require_operator)],
)
def refresh_upstream(
    model_id: uuid.UUID, request: UpstreamRefreshRequest, service: Service
) -> UpstreamSnapshotResponse:
    return service.refresh_model(model_id, request.revision)


@router.get("/models/{model_id}/upstream", response_model=UpstreamSnapshotResponse)
def model_upstream(model_id: uuid.UUID, service: Service) -> UpstreamSnapshotResponse:
    return service.latest_snapshot(model_id)


@router.get("/revisions/{revision_id}/artifact-sets", response_model=list[ArtifactSetResponse])
def artifact_sets(revision_id: uuid.UUID, service: Service) -> list[ArtifactSetResponse]:
    return service.artifact_sets(revision_id)


@router.post(
    "/download-plans",
    response_model=DownloadPlanResponse,
    status_code=201,
    dependencies=[Depends(require_operator)],
)
def create_download_plan(request: DownloadPlanCreate, service: Service) -> DownloadPlanResponse:
    return service.create_plan(request)


@router.get("/download-plans/{plan_id}", response_model=DownloadPlanResponse)
def download_plan(plan_id: uuid.UUID, service: Service) -> DownloadPlanResponse:
    return service.plan_response(plan_id)


@router.post(
    "/download-plans/{plan_id}/approve",
    response_model=DownloadPlanResponse,
    dependencies=[Depends(require_admin)],
)
def approve_download_plan(plan_id: uuid.UUID, service: Service) -> DownloadPlanResponse:
    return service.approve_plan(plan_id)


@router.post(
    "/download-plans/{plan_id}/execute",
    response_model=ArtifactJobResponse,
    dependencies=[Depends(require_operator)],
)
def execute_download_plan(plan_id: uuid.UUID, service: Service) -> ArtifactJobResponse:
    return service.execute_plan(plan_id)


@router.get("/artifact-jobs", response_model=list[ArtifactJobResponse])
def artifact_jobs(
    service: Service, limit: Annotated[int, Query(ge=1, le=100)] = 100
) -> list[ArtifactJobResponse]:
    return service.jobs()[:limit]


@router.get("/artifact-jobs/{job_id}", response_model=ArtifactJobResponse)
def artifact_job(job_id: uuid.UUID, service: Service) -> ArtifactJobResponse:
    return service.job(job_id)


@router.post(
    "/artifact-jobs/{job_id}/cancel",
    response_model=ArtifactJobResponse,
    dependencies=[Depends(require_operator)],
)
def cancel_artifact_job(job_id: uuid.UUID, service: Service) -> ArtifactJobResponse:
    return service.cancel(job_id)


@router.post(
    "/artifact-jobs/{job_id}/retry",
    response_model=ArtifactJobResponse,
    dependencies=[Depends(require_operator)],
)
def retry_artifact_job(job_id: uuid.UUID, service: Service) -> ArtifactJobResponse:
    return service.retry(job_id)
