from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Admin, require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.capability_evaluation import (
    CapabilityAdvisorResponse,
    CapabilityEvaluationRunCreate,
    CapabilityEvaluationRunResponse,
    CapabilityEvaluationSuiteCreate,
    CapabilityEvaluationSuiteResponse,
)
from modelforge_api.domain.evaluation import (
    AdvisorPolicyResponse,
    AdvisorPolicyUpdate,
    AdvisorRecommendationCreate,
    AdvisorRecommendationDismiss,
    AdvisorRecommendationResponse,
    DiscoveryCandidateAssessmentCreate,
    DiscoveryCandidateAssessmentResponse,
    EmbeddingMigrationCreate,
    EmbeddingMigrationResponse,
    EvaluationCaseDefinitionResponse,
    EvaluationCaseResultResponse,
    EvaluationComparisonCreate,
    EvaluationComparisonResponse,
    EvaluationRunComplete,
    EvaluationRunCreate,
    EvaluationRunResponse,
    EvaluationSuiteCreate,
    EvaluationSuiteResponse,
    MigrationUpdate,
    ModelComparisonCreate,
    ModelComparisonResponse,
    RerankingCaseResultResponse,
    RerankingRunComplete,
    RerankingRunCreate,
    RerankingRunResponse,
    RetrievalCandidatePoolCreate,
    RetrievalCandidatePoolResponse,
    RetrievalPipelineIdentityCreate,
    RetrievalPipelineIdentityResponse,
)
from modelforge_api.services.capability_evaluation import CapabilityEvaluationService
from modelforge_api.services.evaluation import EvaluationService

router = APIRouter(
    prefix="/api/v1",
    tags=["project-evaluation"],
    dependencies=[Depends(require_viewer)],
)


def service(session: Annotated[Session, Depends(get_session)]) -> EvaluationService:
    return EvaluationService(session)


Service = Annotated[EvaluationService, Depends(service)]


def capability_service(
    session: Annotated[Session, Depends(get_session)],
) -> CapabilityEvaluationService:
    return CapabilityEvaluationService(session)


CapabilityService = Annotated[CapabilityEvaluationService, Depends(capability_service)]


@router.get("/capability-advisor", response_model=list[CapabilityAdvisorResponse])
def capability_advisor(svc: CapabilityService) -> list[CapabilityAdvisorResponse]:
    return svc.advisor()


@router.get(
    "/capability-evaluation-suites",
    response_model=list[CapabilityEvaluationSuiteResponse],
)
def capability_suites(svc: CapabilityService) -> list[CapabilityEvaluationSuiteResponse]:
    return svc.suites()


@router.post(
    "/capability-evaluation-suites",
    response_model=CapabilityEvaluationSuiteResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_capability_suite(
    request: CapabilityEvaluationSuiteCreate, svc: CapabilityService, _admin: Admin
) -> CapabilityEvaluationSuiteResponse:
    return svc.create_suite(request)


@router.get(
    "/capability-evaluation-runs",
    response_model=list[CapabilityEvaluationRunResponse],
)
def capability_runs(svc: CapabilityService) -> list[CapabilityEvaluationRunResponse]:
    return svc.runs()


@router.post(
    "/capability-evaluation-runs",
    response_model=CapabilityEvaluationRunResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_capability_run(
    request: CapabilityEvaluationRunCreate, svc: CapabilityService, _admin: Admin
) -> CapabilityEvaluationRunResponse:
    return svc.create_run(request)


@router.get("/evaluation-suites", response_model=list[EvaluationSuiteResponse])
def suites(svc: Service) -> list[EvaluationSuiteResponse]:
    return svc.suites()


@router.post(
    "/evaluation-suites",
    response_model=EvaluationSuiteResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_suite(
    request: EvaluationSuiteCreate, svc: Service, _admin: Admin
) -> EvaluationSuiteResponse:
    return svc.create_suite(request)


@router.get(
    "/evaluation-suites/{suite_id}/revisions/{revision_id}/cases",
    response_model=list[EvaluationCaseDefinitionResponse],
)
def suite_cases(
    suite_id: uuid.UUID, revision_id: uuid.UUID, svc: Service
) -> list[EvaluationCaseDefinitionResponse]:
    return svc.suite_cases(suite_id, revision_id)


@router.get("/evaluation-runs", response_model=list[EvaluationRunResponse])
def runs(svc: Service) -> list[EvaluationRunResponse]:
    return svc.runs()


@router.post(
    "/evaluation-runs", response_model=EvaluationRunResponse, status_code=status.HTTP_201_CREATED
)
def create_run(request: EvaluationRunCreate, svc: Service, _admin: Admin) -> EvaluationRunResponse:
    return svc.create_run(request)


@router.get("/evaluation-runs/{run_id}", response_model=EvaluationRunResponse)
def run(run_id: uuid.UUID, svc: Service) -> EvaluationRunResponse:
    return svc.run(run_id)


@router.post("/evaluation-runs/{run_id}/complete", response_model=EvaluationRunResponse)
def complete_run(
    run_id: uuid.UUID, request: EvaluationRunComplete, svc: Service, _admin: Admin
) -> EvaluationRunResponse:
    return svc.complete_run(run_id, request)


@router.get("/evaluation-runs/{run_id}/cases", response_model=list[EvaluationCaseResultResponse])
def case_results(run_id: uuid.UUID, svc: Service) -> list[EvaluationCaseResultResponse]:
    return svc.case_results(run_id)


@router.post(
    "/retrieval-candidate-pools",
    response_model=RetrievalCandidatePoolResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_candidate_pool(
    request: RetrievalCandidatePoolCreate, svc: Service, _admin: Admin
) -> RetrievalCandidatePoolResponse:
    return svc.create_candidate_pool(request)


@router.get("/retrieval-candidate-pools", response_model=list[RetrievalCandidatePoolResponse])
def candidate_pools(svc: Service) -> list[RetrievalCandidatePoolResponse]:
    return svc.candidate_pools()


@router.post(
    "/retrieval-pipeline-identities",
    response_model=RetrievalPipelineIdentityResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_pipeline_identity(
    request: RetrievalPipelineIdentityCreate, svc: Service, _admin: Admin
) -> RetrievalPipelineIdentityResponse:
    return svc.create_pipeline_identity(request)


@router.get(
    "/retrieval-pipeline-identities", response_model=list[RetrievalPipelineIdentityResponse]
)
def pipeline_identities(svc: Service) -> list[RetrievalPipelineIdentityResponse]:
    return svc.pipeline_identities()


@router.post(
    "/reranking-runs",
    response_model=RerankingRunResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_reranking_run(
    request: RerankingRunCreate, svc: Service, _admin: Admin
) -> RerankingRunResponse:
    return svc.create_reranking_run(request)


@router.get("/reranking-runs", response_model=list[RerankingRunResponse])
def reranking_runs(svc: Service) -> list[RerankingRunResponse]:
    return svc.reranking_runs()


@router.post("/reranking-runs/{run_id}/complete", response_model=RerankingRunResponse)
def complete_reranking_run(
    run_id: uuid.UUID, request: RerankingRunComplete, svc: Service, _admin: Admin
) -> RerankingRunResponse:
    return svc.complete_reranking_run(run_id, request)


@router.get("/reranking-runs/{run_id}/cases", response_model=list[RerankingCaseResultResponse])
def reranking_case_results(run_id: uuid.UUID, svc: Service) -> list[RerankingCaseResultResponse]:
    return svc.reranking_case_results(run_id)


@router.post(
    "/discovery-assessments",
    response_model=DiscoveryCandidateAssessmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_discovery_assessment(
    request: DiscoveryCandidateAssessmentCreate, svc: Service, _admin: Admin
) -> DiscoveryCandidateAssessmentResponse:
    return svc.create_discovery_assessment(request)


@router.get("/discovery-assessments", response_model=list[DiscoveryCandidateAssessmentResponse])
def discovery_assessments(svc: Service) -> list[DiscoveryCandidateAssessmentResponse]:
    return svc.discovery_assessments()


@router.post(
    "/evaluation-comparisons",
    response_model=EvaluationComparisonResponse,
    status_code=status.HTTP_201_CREATED,
)
def compare(
    request: EvaluationComparisonCreate, svc: Service, _admin: Admin
) -> EvaluationComparisonResponse:
    return svc.compare(request)


@router.get("/evaluation-comparisons", response_model=list[EvaluationComparisonResponse])
def comparisons(svc: Service) -> list[EvaluationComparisonResponse]:
    return svc.comparisons()


@router.get("/evaluation-comparisons/{comparison_id}", response_model=EvaluationComparisonResponse)
def comparison(comparison_id: uuid.UUID, svc: Service) -> EvaluationComparisonResponse:
    return svc.comparison(comparison_id)


@router.post(
    "/model-comparisons",
    response_model=ModelComparisonResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_model_comparison(
    request: ModelComparisonCreate, svc: Service, _admin: Admin
) -> ModelComparisonResponse:
    return svc.create_model_comparison(request)


@router.get("/model-comparisons", response_model=list[ModelComparisonResponse])
def model_comparisons(svc: Service) -> list[ModelComparisonResponse]:
    return svc.model_comparisons()


@router.get("/model-comparisons/{comparison_id}", response_model=ModelComparisonResponse)
def model_comparison(comparison_id: uuid.UUID, svc: Service) -> ModelComparisonResponse:
    return svc.model_comparison(comparison_id)


@router.post(
    "/model-comparisons/{comparison_id}/recommendations",
    response_model=AdvisorRecommendationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_recommendation(
    comparison_id: uuid.UUID,
    request: AdvisorRecommendationCreate,
    svc: Service,
    _admin: Admin,
) -> AdvisorRecommendationResponse:
    return svc.recommend(comparison_id, request)


@router.get("/recommendations", response_model=list[AdvisorRecommendationResponse])
def recommendations(svc: Service) -> list[AdvisorRecommendationResponse]:
    return svc.recommendations()


@router.get("/recommendations/{recommendation_id}", response_model=AdvisorRecommendationResponse)
def recommendation(recommendation_id: uuid.UUID, svc: Service) -> AdvisorRecommendationResponse:
    return svc.recommendation(recommendation_id)


@router.post(
    "/recommendations/{recommendation_id}/dismiss",
    response_model=AdvisorRecommendationResponse,
)
def dismiss_recommendation(
    recommendation_id: uuid.UUID,
    request: AdvisorRecommendationDismiss,
    svc: Service,
    _admin: Admin,
) -> AdvisorRecommendationResponse:
    return svc.dismiss_recommendation(recommendation_id, request)


@router.get("/admin/advisor-policies/current", response_model=AdvisorPolicyResponse)
def advisor_policy(svc: Service, _admin: Admin) -> AdvisorPolicyResponse:
    return svc.advisor_policy()


@router.patch("/admin/advisor-policies/current", response_model=AdvisorPolicyResponse)
def update_advisor_policy(
    request: AdvisorPolicyUpdate, svc: Service, _admin: Admin
) -> AdvisorPolicyResponse:
    return svc.update_advisor_policy(request)


@router.get("/embedding-migrations", response_model=list[EmbeddingMigrationResponse])
def migrations(svc: Service) -> list[EmbeddingMigrationResponse]:
    return svc.migrations()


@router.post(
    "/projects/{project_id}/embedding-migrations",
    response_model=EmbeddingMigrationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_migration(
    project_id: uuid.UUID, request: EmbeddingMigrationCreate, svc: Service, _admin: Admin
) -> EmbeddingMigrationResponse:
    return svc.create_migration(project_id, request)


@router.get("/embedding-migrations/{migration_id}", response_model=EmbeddingMigrationResponse)
def migration(migration_id: uuid.UUID, svc: Service) -> EmbeddingMigrationResponse:
    return svc.migration(migration_id)


@router.post(
    "/embedding-migrations/{migration_id}/state", response_model=EmbeddingMigrationResponse
)
def update_migration(
    migration_id: uuid.UUID, request: MigrationUpdate, svc: Service, _admin: Admin
) -> EmbeddingMigrationResponse:
    return svc.update_migration(migration_id, request)


@router.post(
    "/embedding-migrations/{migration_id}/start", response_model=EmbeddingMigrationResponse
)
def start_migration(
    migration_id: uuid.UUID, svc: Service, _admin: Admin
) -> EmbeddingMigrationResponse:
    return svc.start_migration(migration_id)


@router.post(
    "/embedding-migrations/{migration_id}/cancel", response_model=EmbeddingMigrationResponse
)
def cancel_migration(
    migration_id: uuid.UUID, svc: Service, _admin: Admin
) -> EmbeddingMigrationResponse:
    return svc.cancel_migration(migration_id)
