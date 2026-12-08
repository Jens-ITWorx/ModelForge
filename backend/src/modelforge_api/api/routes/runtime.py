from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import require_admin, require_operator, require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.runtime import (
    CompatibilityAssessmentCreate,
    CompatibilityAssessmentResponse,
    DeploymentCandidateResponse,
    ExecutionApprovalCreate,
    ExecutionApprovalResponse,
    RuntimeEnvironmentCreate,
    RuntimeEnvironmentResponse,
    RuntimeProbeCreate,
    RuntimeProbeResponse,
    RuntimeProfileCreate,
    RuntimeProfileResponse,
)
from modelforge_api.services.runtime import RuntimeService
from modelforge_api.settings import Settings, get_settings

router = APIRouter(
    prefix="/api/v1", tags=["runtime-plane"], dependencies=[Depends(require_viewer)]
)


def get_runtime_service(
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RuntimeService:
    return RuntimeService(session, settings)


Service = Annotated[RuntimeService, Depends(get_runtime_service)]


@router.post(
    "/runtime-environments",
    response_model=RuntimeEnvironmentResponse,
    status_code=201,
    dependencies=[Depends(require_operator)],
)
def create_environment(
    request: RuntimeEnvironmentCreate, service: Service
) -> RuntimeEnvironmentResponse:
    return service.create_environment(request)


@router.get("/runtime-environments", response_model=list[RuntimeEnvironmentResponse])
def environments(service: Service) -> list[RuntimeEnvironmentResponse]:
    return service.environments()


@router.get("/runtime-environments/{environment_id}", response_model=RuntimeEnvironmentResponse)
def environment(environment_id: uuid.UUID, service: Service) -> RuntimeEnvironmentResponse:
    return service.environment(environment_id)


@router.post(
    "/runtime-profiles",
    response_model=RuntimeProfileResponse,
    status_code=201,
    dependencies=[Depends(require_operator)],
)
def create_profile(request: RuntimeProfileCreate, service: Service) -> RuntimeProfileResponse:
    return service.create_profile(request)


@router.get("/runtime-profiles", response_model=list[RuntimeProfileResponse])
def profiles(service: Service) -> list[RuntimeProfileResponse]:
    return service.profiles()


@router.get("/runtime-profiles/{profile_id}", response_model=RuntimeProfileResponse)
def profile(profile_id: uuid.UUID, service: Service) -> RuntimeProfileResponse:
    return service.profile(profile_id)


@router.post(
    "/artifact-sets/{artifact_set_id}/compatibility-assessments",
    response_model=CompatibilityAssessmentResponse,
    status_code=201,
    dependencies=[Depends(require_operator)],
)
def assess(
    artifact_set_id: uuid.UUID,
    request: CompatibilityAssessmentCreate,
    service: Service,
) -> CompatibilityAssessmentResponse:
    profile = service.repo.profile(request.runtime_profile_id)
    if not profile or profile.artifact_set_id != artifact_set_id:
        from modelforge_api.services.registry import RegistryConflict

        raise RegistryConflict("runtime profile belongs to another artifact set")
    return service.assess(request)


@router.get("/compatibility-assessments", response_model=list[CompatibilityAssessmentResponse])
def assessments(
    service: Service,
    artifact_set_id: Annotated[uuid.UUID | None, Query()] = None,
    model_id: Annotated[uuid.UUID | None, Query()] = None,
    compute_node_id: Annotated[uuid.UUID | None, Query()] = None,
    runtime_profile_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
) -> list[CompatibilityAssessmentResponse]:
    return service.assessments(
        artifact_set_id=artifact_set_id,
        model_id=model_id,
        compute_node_id=compute_node_id,
        runtime_profile_id=runtime_profile_id,
        status=status,
    )


@router.get(
    "/compatibility-assessments/{assessment_id}",
    response_model=CompatibilityAssessmentResponse,
)
def assessment(assessment_id: uuid.UUID, service: Service) -> CompatibilityAssessmentResponse:
    return service.assessment(assessment_id)


@router.post(
    "/artifact-sets/{artifact_set_id}/execution-approvals",
    response_model=ExecutionApprovalResponse,
    status_code=201,
    dependencies=[Depends(require_admin)],
)
def approve_execution(
    artifact_set_id: uuid.UUID,
    request: ExecutionApprovalCreate,
    service: Service,
) -> ExecutionApprovalResponse:
    return service.approve(artifact_set_id, request)


@router.get("/execution-approvals", response_model=list[ExecutionApprovalResponse])
def approvals(
    service: Service,
    artifact_set_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[ExecutionApprovalResponse]:
    return service.approvals(artifact_set_id)


@router.post(
    "/runtime-probes",
    response_model=RuntimeProbeResponse,
    status_code=201,
    dependencies=[Depends(require_operator)],
)
def create_probe(request: RuntimeProbeCreate, service: Service) -> RuntimeProbeResponse:
    return service.create_probe(request)


@router.get("/runtime-probes", response_model=list[RuntimeProbeResponse])
def probes(service: Service) -> list[RuntimeProbeResponse]:
    return service.probes()


@router.get("/runtime-probes/{probe_id}", response_model=RuntimeProbeResponse)
def probe(probe_id: uuid.UUID, service: Service) -> RuntimeProbeResponse:
    return service.probe(probe_id)


@router.post(
    "/runtime-probes/{probe_id}/cancel",
    response_model=RuntimeProbeResponse,
    dependencies=[Depends(require_operator)],
)
def cancel_probe(probe_id: uuid.UUID, service: Service) -> RuntimeProbeResponse:
    return service.cancel(probe_id)


@router.get("/deployment-candidates", response_model=list[DeploymentCandidateResponse])
def deployment_candidates(service: Service) -> list[DeploymentCandidateResponse]:
    return service.candidates()


@router.get("/deployment-candidates/{candidate_id}", response_model=DeploymentCandidateResponse)
def deployment_candidate(candidate_id: uuid.UUID, service: Service) -> DeploymentCandidateResponse:
    return service.candidate(candidate_id)
