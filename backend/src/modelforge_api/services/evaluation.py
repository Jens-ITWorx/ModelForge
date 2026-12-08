from __future__ import annotations

import hashlib
import json
import math
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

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
from modelforge_api.persistence.models import (
    AdvisorPolicy,
    AdvisorRecommendation,
    Capability,
    CapabilityContract,
    CapabilityDeployment,
    DiscoveryCandidateAssessment,
    EmbeddingMigration,
    EmbeddingSpace,
    EvaluationCase,
    EvaluationCaseResult,
    EvaluationComparison,
    EvaluationRun,
    EvaluationSuite,
    EvaluationSuiteRevision,
    Model,
    ModelComparison,
    Project,
    RerankingCaseResult,
    RerankingEvaluationRun,
    RetrievalCandidatePool,
    RetrievalPipelineIdentity,
    UpstreamSnapshot,
)

METRICS = ("recall_at_5", "recall_at_10", "mrr", "ndcg_at_10")
TERMINAL_MIGRATIONS = {"promotion_eligible", "not_eligible", "failed", "cancelled"}
MIGRATION_TRANSITIONS = {
    "planned": {"preflight", "cancelled"},
    "preflight": {"backfilling", "failed", "cancelled"},
    "backfilling": {"backfilling", "validating", "failed", "cancelled"},
    "validating": {"ready_for_evaluation", "backfilling", "failed", "cancelled"},
    "ready_for_evaluation": {"evaluated", "backfilling", "cancelled"},
    "evaluated": {"promotion_eligible", "not_eligible"},
    "cancelled": {"preflight"},
    "failed": {"preflight"},
    "promotion_eligible": set(),
    "not_eligible": set(),
}


class EvaluationError(RuntimeError):
    def __init__(self, code: str, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.details: dict[str, Any] = {}


def _canonical_digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _metric_values(
    ranked: list[str], relevant: set[str], grades: dict[str, int]
) -> dict[str, float]:
    if not relevant:
        raise EvaluationError("invalid_ground_truth", "evaluation case has no relevant chunks")
    unique_ranked = list(dict.fromkeys(ranked))
    recall5 = len(set(unique_ranked[:5]) & relevant) / len(relevant)
    recall10 = len(set(unique_ranked[:10]) & relevant) / len(relevant)
    first = next((index for index, item in enumerate(unique_ranked, 1) if item in relevant), None)
    gains = [max(0, grades.get(item, 1)) if item in relevant else 0 for item in unique_ranked[:10]]
    dcg = sum((2**gain - 1) / math.log2(rank + 1) for rank, gain in enumerate(gains, 1))
    ideal = sorted((max(0, grades.get(item, 1)) for item in relevant), reverse=True)[:10]
    idcg = sum((2**gain - 1) / math.log2(rank + 1) for rank, gain in enumerate(ideal, 1))
    return {
        "recall_at_5": recall5,
        "recall_at_10": recall10,
        "mrr": 1.0 / first if first else 0.0,
        "ndcg_at_10": dcg / idcg if idcg else 0.0,
    }


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


class EvaluationService:
    def __init__(self, session: Session, *, commit: bool = True) -> None:
        self.session = session
        self._commit_results = commit

    def _finish_result(self, row: EvaluationRun | EvaluationComparison) -> None:
        if self._commit_results:
            self.session.commit()
        else:
            self.session.flush()
        self.session.refresh(row)

    def create_suite(self, request: EvaluationSuiteCreate) -> EvaluationSuiteResponse:
        if self.session.get(Project, request.project_id) is None:
            raise EvaluationError("project_not_found", "project does not exist", status_code=404)
        if self.session.scalar(
            select(EvaluationSuite).where(
                EvaluationSuite.project_id == request.project_id, EvaluationSuite.key == request.key
            )
        ):
            raise EvaluationError("suite_exists", "evaluation suite already exists")
        suite = EvaluationSuite(
            project_id=request.project_id,
            key=request.key,
            name=request.name,
            description=request.description,
        )
        self.session.add(suite)
        self.session.flush()
        revision_payload = request.revision.model_dump(mode="json")
        revision = EvaluationSuiteRevision(
            suite_id=suite.id,
            revision=request.revision.revision,
            dataset_revision=request.revision.dataset_revision,
            definition_digest=_canonical_digest(revision_payload),
            metrics=request.revision.metrics,
            top_k=request.revision.top_k,
            retrieval_settings=request.revision.retrieval_settings,
            thresholds=request.revision.thresholds,
        )
        self.session.add(revision)
        self.session.flush()
        for item in request.revision.cases:
            self.session.add(
                EvaluationCase(
                    suite_revision_id=revision.id,
                    case_key=item.case_key,
                    query=item.query,
                    relevant_chunk_ids=[str(v) for v in item.relevant_chunk_ids],
                    relevant_document_ids=[str(v) for v in item.relevant_document_ids],
                    relevance_grades=item.relevance_grades,
                    label_provenance=item.label_provenance,
                    critical=item.critical,
                    review_status=item.review_status,
                )
            )
        self.session.commit()
        self.session.refresh(suite)
        return self._suite_response(suite, revision)

    def suites(self) -> list[EvaluationSuiteResponse]:
        output = []
        for suite in self.session.scalars(
            select(EvaluationSuite).order_by(EvaluationSuite.created_at)
        ):
            revision = self.session.scalar(
                select(EvaluationSuiteRevision)
                .where(EvaluationSuiteRevision.suite_id == suite.id)
                .order_by(EvaluationSuiteRevision.created_at.desc())
            )
            if revision:
                output.append(self._suite_response(suite, revision))
        return output

    def suite_cases(
        self, suite_id: uuid.UUID, revision_id: uuid.UUID
    ) -> list[EvaluationCaseDefinitionResponse]:
        revision = self.session.get(EvaluationSuiteRevision, revision_id)
        if revision is None or revision.suite_id != suite_id:
            raise EvaluationError(
                "suite_revision_not_found", "evaluation suite revision not found", status_code=404
            )
        return [
            EvaluationCaseDefinitionResponse.model_validate(item)
            for item in self.session.scalars(
                select(EvaluationCase)
                .where(EvaluationCase.suite_revision_id == revision_id)
                .order_by(EvaluationCase.case_key)
            )
        ]

    def create_run(self, request: EvaluationRunCreate) -> EvaluationRunResponse:
        revision = self.session.get(EvaluationSuiteRevision, request.suite_revision_id)
        if revision is None or self.session.get(Project, request.project_id) is None:
            raise EvaluationError(
                "evaluation_reference_not_found",
                "project or suite revision not found",
                status_code=404,
            )
        if not self._suite_belongs_to_project(revision.id, request.project_id):
            raise EvaluationError("suite_project_mismatch", "suite revision belongs to another project")
        cases = list(
            self.session.scalars(
                select(EvaluationCase).where(EvaluationCase.suite_revision_id == revision.id)
            )
        )
        if request.capability_deployment_id is not None:
            deployment = self.session.get(CapabilityDeployment, request.capability_deployment_id)
            if deployment is None:
                raise EvaluationError(
                    "deployment_not_found", "capability deployment not found", status_code=404
                )
            if str(deployment.embedding_space_id) != request.embedding_space_ref:
                raise EvaluationError(
                    "embedding_space_mismatch", "run embedding space does not match deployment"
                )
        run = EvaluationRun(
            project_id=request.project_id,
            suite_revision_id=revision.id,
            target_kind=request.target_kind,
            target_index_ref=request.target_index_ref,
            embedding_space_ref=request.embedding_space_ref,
            capability_deployment_id=request.capability_deployment_id,
            status="running",
            corpus_revision=request.corpus_revision,
            retrieval_config_digest=request.retrieval_config_digest,
            environment_fingerprint=request.environment_fingerprint,
            environment_digest=_canonical_digest(request.environment_fingerprint),
            expected_cases=len(cases),
            completed_cases=0,
            error_count=0,
            aggregate_metrics={},
            started_at=datetime.now(UTC),
        )
        self.session.add(run)
        self._finish_result(run)
        return EvaluationRunResponse.model_validate(run)

    def complete_run(
        self, run_id: uuid.UUID, request: EvaluationRunComplete
    ) -> EvaluationRunResponse:
        run = self.session.get(EvaluationRun, run_id)
        if run is None:
            raise EvaluationError("run_not_found", "evaluation run not found", status_code=404)
        if run.status != "running":
            raise EvaluationError("run_not_active", "only a running evaluation can complete")
        if not self._suite_belongs_to_project(run.suite_revision_id, run.project_id):
            raise EvaluationError("suite_project_mismatch", "suite revision belongs to another project")
        cases = {
            case.id: case
            for case in self.session.scalars(
                select(EvaluationCase).where(
                    EvaluationCase.suite_revision_id == run.suite_revision_id
                )
            )
        }
        if len(request.results) != run.expected_cases or {
            r.case_id for r in request.results
        } != set(cases):
            raise EvaluationError(
                "incomplete_run", "run must contain exactly one result per suite case"
            )
        totals = {name: 0.0 for name in METRICS}
        errors = 0
        for result in request.results:
            case = cases[result.case_id]
            ranked = [str(item.chunk_id) for item in result.ranked_results]
            relevant = set(case.relevant_chunk_ids)
            metrics = _metric_values(ranked, relevant, case.relevance_grades)
            for name in METRICS:
                totals[name] += metrics[name]
            if result.error_code:
                errors += 1
            matches = [item for item in ranked if item in relevant]
            first = next((rank for rank, item in enumerate(ranked, 1) if item in relevant), None)
            self.session.add(
                EvaluationCaseResult(
                    run_id=run.id,
                    case_id=case.id,
                    ranked_results=[item.model_dump(mode="json") for item in result.ranked_results],
                    relevant_results=matches,
                    first_relevant_rank=first,
                    metrics=metrics,
                    latency_ms=result.latency_ms,
                    error_code=result.error_code,
                )
            )
        run.completed_cases = len(request.results)
        run.error_count = errors
        run.aggregate_metrics = {name: totals[name] / len(request.results) for name in METRICS}
        run.status = "completed" if errors == 0 else "completed_with_errors"
        run.completed_at = datetime.now(UTC)
        self._finish_result(run)
        return EvaluationRunResponse.model_validate(run)

    def _suite_belongs_to_project(self, revision_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        owner = self.session.scalar(
            select(EvaluationSuite.project_id)
            .join(EvaluationSuiteRevision, EvaluationSuiteRevision.suite_id == EvaluationSuite.id)
            .where(EvaluationSuiteRevision.id == revision_id)
        )
        return owner == project_id

    def runs(self) -> list[EvaluationRunResponse]:
        return [
            EvaluationRunResponse.model_validate(item)
            for item in self.session.scalars(
                select(EvaluationRun).order_by(EvaluationRun.created_at.desc())
            )
        ]

    def run(self, run_id: uuid.UUID) -> EvaluationRunResponse:
        run = self.session.get(EvaluationRun, run_id)
        if run is None:
            raise EvaluationError("run_not_found", "evaluation run not found", status_code=404)
        return EvaluationRunResponse.model_validate(run)

    def case_results(self, run_id: uuid.UUID) -> list[EvaluationCaseResultResponse]:
        if self.session.get(EvaluationRun, run_id) is None:
            raise EvaluationError("run_not_found", "evaluation run not found", status_code=404)
        rows = self.session.execute(
            select(EvaluationCaseResult, EvaluationCase)
            .join(EvaluationCase, EvaluationCase.id == EvaluationCaseResult.case_id)
            .where(EvaluationCaseResult.run_id == run_id)
            .order_by(EvaluationCase.case_key)
        ).all()
        return [
            EvaluationCaseResultResponse(
                id=result.id,
                run_id=result.run_id,
                case_id=result.case_id,
                case_key=case.case_key,
                critical=case.critical,
                ranked_results=result.ranked_results,
                relevant_results=result.relevant_results,
                first_relevant_rank=result.first_relevant_rank,
                metrics=result.metrics,
                latency_ms=result.latency_ms,
                error_code=result.error_code,
            )
            for result, case in rows
        ]

    def create_candidate_pool(
        self, request: RetrievalCandidatePoolCreate
    ) -> RetrievalCandidatePoolResponse:
        project = self.session.get(Project, request.project_id)
        revision = self.session.get(EvaluationSuiteRevision, request.suite_revision_id)
        case = self.session.get(EvaluationCase, request.evaluation_case_id)
        if not project or not revision or not case:
            raise EvaluationError(
                "candidate_pool_reference_not_found",
                "project, suite revision or evaluation case was not found",
                status_code=404,
            )
        if case.suite_revision_id != revision.id:
            raise EvaluationError(
                "candidate_pool_mismatch", "evaluation case belongs to another suite revision"
            )
        ordered = [item.model_dump(mode="json") for item in request.ordered_candidates]
        payload = {
            "project_id": str(project.id),
            "suite_revision_id": str(revision.id),
            "evaluation_case_id": str(case.id),
            "source_embedding_space": request.source_embedding_space,
            "source_index_ref": request.source_index_ref,
            "corpus_revision": request.corpus_revision,
            "retrieval_config_digest": request.retrieval_config_digest,
            "ordered_candidates": ordered,
        }
        fingerprint = _canonical_digest(payload)
        existing = self.session.scalar(
            select(RetrievalCandidatePool).where(RetrievalCandidatePool.fingerprint == fingerprint)
        )
        if existing:
            return RetrievalCandidatePoolResponse.model_validate(existing)
        item = RetrievalCandidatePool(
            project_id=project.id,
            suite_revision_id=revision.id,
            evaluation_case_id=case.id,
            source_embedding_space=request.source_embedding_space,
            source_index_ref=request.source_index_ref,
            corpus_revision=request.corpus_revision,
            retrieval_config_digest=request.retrieval_config_digest,
            candidate_count=len(ordered),
            ordered_candidates=ordered,
            fingerprint=fingerprint,
            immutable_at=datetime.now(UTC),
        )
        self.session.add(item)
        self.session.commit()
        self.session.refresh(item)
        return RetrievalCandidatePoolResponse.model_validate(item)

    def candidate_pools(self) -> list[RetrievalCandidatePoolResponse]:
        return [
            RetrievalCandidatePoolResponse.model_validate(item)
            for item in self.session.scalars(
                select(RetrievalCandidatePool).order_by(RetrievalCandidatePool.created_at.desc())
            )
        ]

    def create_pipeline_identity(
        self, request: RetrievalPipelineIdentityCreate
    ) -> RetrievalPipelineIdentityResponse:
        if self.session.get(Project, request.project_id) is None:
            raise EvaluationError("project_not_found", "project does not exist", status_code=404)
        if request.reranker_deployment_id:
            deployment = self.session.get(CapabilityDeployment, request.reranker_deployment_id)
            contract = (
                self.session.get(CapabilityContract, deployment.capability_contract_id)
                if deployment
                else None
            )
            capability = self.session.get(Capability, contract.capability_id) if contract else None
            if not deployment or not capability or capability.key != "rag.reranking":
                raise EvaluationError(
                    "reranker_not_available",
                    "pipeline reranker deployment is not a rag.reranking capability",
                )
            if deployment.production:
                raise EvaluationError(
                    "production_mutation_forbidden",
                    "M8 pipeline identities may reference only a non-production reranker",
                )
        payload = request.model_dump(mode="python")
        digest = _canonical_digest(request.model_dump(mode="json"))
        existing = self.session.scalar(
            select(RetrievalPipelineIdentity).where(
                RetrievalPipelineIdentity.identity_digest == digest
            )
        )
        if existing:
            return RetrievalPipelineIdentityResponse.model_validate(existing)
        item = RetrievalPipelineIdentity(
            **payload,
            identity_digest=digest,
            migration_class="behavioral" if request.reranker_deployment_id else "transparent",
            immutable_at=datetime.now(UTC),
        )
        self.session.add(item)
        self.session.commit()
        self.session.refresh(item)
        return RetrievalPipelineIdentityResponse.model_validate(item)

    def pipeline_identities(self) -> list[RetrievalPipelineIdentityResponse]:
        return [
            RetrievalPipelineIdentityResponse.model_validate(item)
            for item in self.session.scalars(
                select(RetrievalPipelineIdentity).order_by(
                    RetrievalPipelineIdentity.created_at.desc()
                )
            )
        ]

    def create_reranking_run(self, request: RerankingRunCreate) -> RerankingRunResponse:
        project = self.session.get(Project, request.project_id)
        revision = self.session.get(EvaluationSuiteRevision, request.suite_revision_id)
        pipeline = self.session.get(RetrievalPipelineIdentity, request.pipeline_identity_id)
        control = self.session.get(RetrievalPipelineIdentity, request.control_pipeline_identity_id)
        if not project or not revision or not pipeline or not control:
            raise EvaluationError(
                "reranking_run_reference_not_found",
                "project, suite revision or pipeline identity was not found",
                status_code=404,
            )
        if pipeline.project_id != project.id or control.project_id != project.id:
            raise EvaluationError("pipeline_not_comparable", "pipeline project differs")
        comparable_fields = (
            "embedding_space_ref",
            "sparse_config_digest",
            "fusion_config_digest",
            "candidate_k",
        )
        if any(getattr(pipeline, key) != getattr(control, key) for key in comparable_fields):
            raise EvaluationError(
                "pipeline_not_comparable",
                "control and candidate must share embedding, retrieval and candidate-K semantics",
            )
        if control.reranker_deployment_id is not None:
            raise EvaluationError(
                "pipeline_not_comparable", "control pipeline must not contain a reranker"
            )
        cases = list(
            self.session.scalars(
                select(EvaluationCase).where(EvaluationCase.suite_revision_id == revision.id)
            )
        )
        pools = [
            self.session.get(RetrievalCandidatePool, pool_id)
            for pool_id in request.candidate_pool_ids
        ]
        if any(pool is None for pool in pools):
            raise EvaluationError("candidate_pool_mismatch", "candidate pool was not found")
        typed_pools = [pool for pool in pools if pool is not None]
        case_ids = {case.id for case in cases}
        pool_case_ids = {pool.evaluation_case_id for pool in typed_pools}
        if (
            len(typed_pools) != len(cases)
            or pool_case_ids != case_ids
            or len(pool_case_ids) != len(typed_pools)
        ):
            raise EvaluationError(
                "candidate_pool_mismatch", "exactly one frozen pool per suite case is required"
            )
        for pool in typed_pools:
            if (
                pool.project_id != project.id
                or pool.suite_revision_id != revision.id
                or pool.corpus_revision != request.corpus_revision
                or pool.source_embedding_space != pipeline.embedding_space_ref
                or pool.candidate_count > pipeline.candidate_k
            ):
                raise EvaluationError(
                    "candidate_pool_mismatch", "pool provenance does not match the pipeline"
                )
        pool_set_fingerprint = _canonical_digest(
            sorted((str(pool.evaluation_case_id), pool.fingerprint) for pool in typed_pools)
        )
        item = RerankingEvaluationRun(
            project_id=project.id,
            suite_revision_id=revision.id,
            pipeline_identity_id=pipeline.id,
            control_pipeline_identity_id=control.id,
            reranker_deployment_id=pipeline.reranker_deployment_id,
            status="running",
            corpus_revision=request.corpus_revision,
            candidate_pool_set_fingerprint=pool_set_fingerprint,
            environment_fingerprint=request.environment_fingerprint,
            environment_digest=_canonical_digest(request.environment_fingerprint),
            expected_cases=len(cases),
            completed_cases=0,
            error_count=0,
            aggregate_metrics={},
            latency_metrics={},
            started_at=datetime.now(UTC),
        )
        self.session.add(item)
        self.session.commit()
        self.session.refresh(item)
        return RerankingRunResponse.model_validate(item)

    def complete_reranking_run(
        self, run_id: uuid.UUID, request: RerankingRunComplete
    ) -> RerankingRunResponse:
        run = self.session.get(RerankingEvaluationRun, run_id)
        if run is None:
            raise EvaluationError(
                "reranking_run_not_found", "reranking run not found", status_code=404
            )
        if run.status != "running":
            raise EvaluationError("reranking_run_immutable", "only a running run can be completed")
        pipeline = self.session.get(RetrievalPipelineIdentity, run.pipeline_identity_id)
        cases = {
            case.id: case
            for case in self.session.scalars(
                select(EvaluationCase).where(
                    EvaluationCase.suite_revision_id == run.suite_revision_id
                )
            )
        }
        if (
            not pipeline
            or len(request.results) != run.expected_cases
            or {result.case_id for result in request.results} != set(cases)
        ):
            raise EvaluationError(
                "candidate_pool_mismatch", "completion must contain every suite case exactly once"
            )
        aggregate: dict[str, list[float]] = {metric: [] for metric in METRICS}
        retrieval_latencies: list[float] = []
        rerank_latencies: list[float] = []
        total_latencies: list[float] = []
        errors = 0
        for result in request.results:
            case = cases[result.case_id]
            pool = self.session.get(RetrievalCandidatePool, result.candidate_pool_id)
            if (
                not pool
                or pool.evaluation_case_id != case.id
                or pool.corpus_revision != run.corpus_revision
            ):
                raise EvaluationError(
                    "candidate_pool_mismatch", "case result does not reference its frozen pool"
                )
            pool_ids = [str(candidate["id"]) for candidate in pool.ordered_candidates]
            ranked_ids = [str(candidate.chunk_id) for candidate in result.ranked_results]
            if len(set(ranked_ids)) != len(ranked_ids) or not set(ranked_ids).issubset(pool_ids):
                raise EvaluationError(
                    "candidate_pool_mismatch", "reranker output contains duplicate or foreign ids"
                )
            if len(ranked_ids) != pipeline.output_k:
                raise EvaluationError("invalid_reranker_output", "reranker output length differs")
            if (
                pipeline.reranker_deployment_id is None
                and ranked_ids != pool_ids[: pipeline.output_k]
            ):
                raise EvaluationError(
                    "candidate_pool_mismatch",
                    "control ordering must equal the frozen pool ordering",
                )
            relevant = set(case.relevant_chunk_ids)
            metrics = _metric_values(ranked_ids, relevant, case.relevance_grades)
            for metric, value in metrics.items():
                aggregate[metric].append(value)
            first = next(
                (index for index, value in enumerate(ranked_ids, 1) if value in relevant), None
            )
            self.session.add(
                RerankingCaseResult(
                    run_id=run.id,
                    case_id=case.id,
                    candidate_pool_id=pool.id,
                    ranked_results=[
                        candidate.model_dump(mode="json") for candidate in result.ranked_results
                    ],
                    relevant_results=[value for value in ranked_ids if value in relevant],
                    first_relevant_rank=first,
                    metrics=metrics,
                    retrieval_latency_ms=result.retrieval_latency_ms,
                    rerank_latency_ms=result.rerank_latency_ms,
                    total_latency_ms=result.total_latency_ms,
                    error_code=result.error_code,
                )
            )
            retrieval_latencies.append(result.retrieval_latency_ms)
            rerank_latencies.append(result.rerank_latency_ms)
            total_latencies.append(result.total_latency_ms)
            errors += int(result.error_code is not None)
        run.status = "completed" if errors == 0 else "completed_with_errors"
        run.completed_cases = len(request.results)
        run.error_count = errors
        run.aggregate_metrics = {
            metric: sum(values) / len(values) for metric, values in aggregate.items()
        }
        run.latency_metrics = {
            "retrieval_p50_ms": _percentile(retrieval_latencies, 0.5),
            "retrieval_p95_ms": _percentile(retrieval_latencies, 0.95),
            "rerank_p50_ms": _percentile(rerank_latencies, 0.5),
            "rerank_p95_ms": _percentile(rerank_latencies, 0.95),
            "total_p50_ms": _percentile(total_latencies, 0.5),
            "total_p95_ms": _percentile(total_latencies, 0.95),
        }
        run.completed_at = datetime.now(UTC)
        self.session.commit()
        self.session.refresh(run)
        return RerankingRunResponse.model_validate(run)

    def reranking_runs(self) -> list[RerankingRunResponse]:
        return [
            RerankingRunResponse.model_validate(item)
            for item in self.session.scalars(
                select(RerankingEvaluationRun).order_by(RerankingEvaluationRun.created_at.desc())
            )
        ]

    def reranking_case_results(self, run_id: uuid.UUID) -> list[RerankingCaseResultResponse]:
        if self.session.get(RerankingEvaluationRun, run_id) is None:
            raise EvaluationError(
                "reranking_run_not_found", "reranking run not found", status_code=404
            )
        rows = self.session.execute(
            select(RerankingCaseResult, EvaluationCase)
            .join(EvaluationCase, EvaluationCase.id == RerankingCaseResult.case_id)
            .where(RerankingCaseResult.run_id == run_id)
            .order_by(EvaluationCase.case_key)
        ).all()
        return [
            RerankingCaseResultResponse(
                id=result.id,
                run_id=result.run_id,
                case_id=result.case_id,
                case_key=case.case_key,
                critical=case.critical,
                candidate_pool_id=result.candidate_pool_id,
                ranked_results=result.ranked_results,
                relevant_results=result.relevant_results,
                first_relevant_rank=result.first_relevant_rank,
                metrics=result.metrics,
                retrieval_latency_ms=result.retrieval_latency_ms,
                rerank_latency_ms=result.rerank_latency_ms,
                total_latency_ms=result.total_latency_ms,
                error_code=result.error_code,
            )
            for result, case in rows
        ]

    def create_discovery_assessment(
        self, request: DiscoveryCandidateAssessmentCreate
    ) -> DiscoveryCandidateAssessmentResponse:
        snapshot = self.session.get(UpstreamSnapshot, request.upstream_snapshot_id)
        model = self.session.get(Model, request.model_id) if request.model_id else None
        if not snapshot or (request.model_id and not model):
            raise EvaluationError(
                "discovery_reference_not_found",
                "upstream snapshot or model was not found",
                status_code=404,
            )
        if (
            snapshot.repository_id != request.repository_id
            or snapshot.resolved_commit_sha != request.resolved_commit_sha
            or (model and snapshot.model_id != model.id)
        ):
            raise EvaluationError(
                "discovery_evidence_mismatch", "assessment does not match exact upstream evidence"
            )
        payload = request.model_dump(mode="python")
        fingerprint = _canonical_digest(request.model_dump(mode="json"))
        existing = self.session.scalar(
            select(DiscoveryCandidateAssessment).where(
                DiscoveryCandidateAssessment.evidence_fingerprint == fingerprint
            )
        )
        if existing:
            return DiscoveryCandidateAssessmentResponse.model_validate(existing)
        item = DiscoveryCandidateAssessment(
            **payload, evidence_fingerprint=fingerprint, immutable_at=datetime.now(UTC)
        )
        self.session.add(item)
        self.session.commit()
        self.session.refresh(item)
        return DiscoveryCandidateAssessmentResponse.model_validate(item)

    def discovery_assessments(self) -> list[DiscoveryCandidateAssessmentResponse]:
        return [
            DiscoveryCandidateAssessmentResponse.model_validate(item)
            for item in self.session.scalars(
                select(DiscoveryCandidateAssessment).order_by(
                    DiscoveryCandidateAssessment.created_at.desc()
                )
            )
        ]

    def compare(self, request: EvaluationComparisonCreate) -> EvaluationComparisonResponse:
        baseline = self.session.get(EvaluationRun, request.baseline_run_id)
        candidate = self.session.get(EvaluationRun, request.candidate_run_id)
        if baseline is None or candidate is None:
            raise EvaluationError(
                "run_not_found", "baseline or candidate run not found", status_code=404
            )
        if baseline.status not in {
            "completed",
            "completed_with_errors",
        } or candidate.status not in {"completed", "completed_with_errors"}:
            raise EvaluationError("run_incomplete", "both runs must be complete")
        factors = {
            "project": baseline.project_id == candidate.project_id,
            "baseline_suite_project": self._suite_belongs_to_project(baseline.suite_revision_id, baseline.project_id),
            "candidate_suite_project": self._suite_belongs_to_project(candidate.suite_revision_id, candidate.project_id),
            "suite_revision": baseline.suite_revision_id == candidate.suite_revision_id,
            "corpus_revision": baseline.corpus_revision == candidate.corpus_revision,
            "retrieval_config": baseline.retrieval_config_digest
            == candidate.retrieval_config_digest,
        }
        if all(factors.values()):
            comparability = "comparable"
        elif (factors["project"] and factors["suite_revision"]
              and factors["baseline_suite_project"] and factors["candidate_suite_project"]):
            comparability = "partially_comparable"
        else:
            comparability = "not_comparable"
        base_results = {
            r.case_id: (r, c)
            for r, c in self.session.execute(
                select(EvaluationCaseResult, EvaluationCase)
                .join(EvaluationCase)
                .where(EvaluationCaseResult.run_id == baseline.id)
            ).all()
        }
        cand_results = {
            r.case_id: (r, c)
            for r, c in self.session.execute(
                select(EvaluationCaseResult, EvaluationCase)
                .join(EvaluationCase)
                .where(EvaluationCaseResult.run_id == candidate.id)
            ).all()
        }
        case_evidence: list[dict[str, Any]] = []
        counts = {"improved": 0, "unchanged": 0, "regressed": 0}
        critical_regressions = 0
        for case_id in sorted(set(base_results) & set(cand_results), key=str):
            before, case = base_results[case_id]
            after, _ = cand_results[case_id]
            before_rank = before.first_relevant_rank
            after_rank = after.first_relevant_rank
            if after.metrics["ndcg_at_10"] > before.metrics["ndcg_at_10"] + 1e-12:
                classification = "improved"
            elif after.metrics["ndcg_at_10"] < before.metrics["ndcg_at_10"] - 1e-12:
                classification = "regressed"
            else:
                classification = "unchanged"
            counts[classification] += 1
            if classification == "regressed" and case.critical:
                critical_regressions += 1
            case_evidence.append(
                {
                    "case_id": str(case_id),
                    "case_key": case.case_key,
                    "critical": case.critical,
                    "classification": classification,
                    "first_relevant_rank_before": before_rank,
                    "first_relevant_rank_after": after_rank,
                }
            )
        deltas = {
            name: candidate.aggregate_metrics[name] - baseline.aggregate_metrics[name]
            for name in METRICS
        }
        error_rate = candidate.error_count / candidate.expected_cases
        baseline_error_free = baseline.status == "completed" and baseline.error_count == 0
        eligible = (
            comparability == "comparable"
            and baseline_error_free
            and error_rate <= request.maximum_error_rate
            and deltas["recall_at_10"] >= request.minimum_recall_at_10_delta
            and (not request.require_no_critical_regressions or critical_regressions == 0)
        )
        eligibility = (
            "eligible"
            if eligible
            else ("not_eligible" if comparability == "comparable" else "requires_review")
        )
        comparison = EvaluationComparison(
            project_id=baseline.project_id,
            baseline_run_id=baseline.id,
            candidate_run_id=candidate.id,
            comparability=comparability,
            comparability_evidence=factors,
            metric_deltas=deltas,
            improved_cases=counts["improved"],
            unchanged_cases=counts["unchanged"],
            regressed_cases=counts["regressed"],
            critical_regressions=critical_regressions,
            case_comparisons=case_evidence,
            promotion_eligibility=eligibility,
            eligibility_evidence={
                "error_rate": error_rate,
                "baseline_error_count": baseline.error_count,
                "baseline_error_free": baseline_error_free,
                "criteria": request.model_dump(mode="json"),
                "promotion_performed": False,
            },
        )
        self.session.add(comparison)
        self._finish_result(comparison)
        return EvaluationComparisonResponse.model_validate(comparison)

    def comparison(self, comparison_id: uuid.UUID) -> EvaluationComparisonResponse:
        item = self.session.get(EvaluationComparison, comparison_id)
        if item is None:
            raise EvaluationError(
                "comparison_not_found", "evaluation comparison not found", status_code=404
            )
        return EvaluationComparisonResponse.model_validate(item)

    def comparisons(self) -> list[EvaluationComparisonResponse]:
        return [
            EvaluationComparisonResponse.model_validate(item)
            for item in self.session.scalars(
                select(EvaluationComparison).order_by(EvaluationComparison.created_at.desc())
            )
        ]

    def create_model_comparison(self, request: ModelComparisonCreate) -> ModelComparisonResponse:
        current = self.session.get(EvaluationRun, request.current_run_id)
        if (
            current is None
            or current.project_id != request.project_id
            or current.suite_revision_id != request.suite_revision_id
            or current.status not in {"completed", "completed_with_errors"}
        ):
            raise EvaluationError(
                "invalid_current_run", "current run must be complete and match project and suite"
            )
        if self.session.get(CapabilityContract, request.capability_contract_id) is None:
            raise EvaluationError(
                "capability_contract_not_found",
                "capability contract does not exist",
                status_code=404,
            )
        materialized: list[dict[str, Any]] = []
        evaluated_comparability: list[str] = []
        for candidate in request.candidates:
            item = candidate.model_dump(mode="json")
            item["quality_metrics"] = None
            item["evaluation_comparison_id"] = None
            item["metric_deltas"] = {}
            item["critical_regressions"] = None
            item["case_outcomes"] = None
            if candidate.candidate_kind == "retrieval_pipeline":
                pipeline = self.session.get(
                    RetrievalPipelineIdentity, candidate.pipeline_identity_id
                )
                if pipeline is None or pipeline.project_id != request.project_id:
                    raise EvaluationError(
                        "pipeline_not_comparable",
                        f"candidate {candidate.candidate_key} pipeline was not found for project",
                    )
                item["embedding_space"] = pipeline.embedding_space_ref
                item["candidate_deployment_id"] = str(pipeline.reranker_deployment_id)
                item["migration_impact"] = {
                    "class": pipeline.migration_class,
                    "requires_reindex": False,
                }
                if candidate.status == "evaluated":
                    pipeline_evidence = self._pipeline_comparison_evidence(
                        pipeline, request.suite_revision_id
                    )
                    item.update(pipeline_evidence)
                    evaluated_comparability.append(str(pipeline_evidence["comparability"]))
            if (
                candidate.status == "evaluated"
                and candidate.candidate_kind == "embedding_deployment"
            ):
                run = self.session.get(EvaluationRun, candidate.evaluation_run_id)
                if (
                    run is None
                    or run.project_id != request.project_id
                    or run.suite_revision_id != request.suite_revision_id
                    or run.status not in {"completed", "completed_with_errors"}
                ):
                    raise EvaluationError(
                        "invalid_candidate_run",
                        f"candidate {candidate.candidate_key} run must be complete and comparable",
                    )
                if candidate.candidate_deployment_id != run.capability_deployment_id:
                    raise EvaluationError(
                        "candidate_deployment_mismatch",
                        f"candidate {candidate.candidate_key} deployment does not match its run",
                    )
                pair = self.session.scalar(
                    select(EvaluationComparison).where(
                        EvaluationComparison.baseline_run_id == current.id,
                        EvaluationComparison.candidate_run_id == run.id,
                    )
                )
                comparison = (
                    EvaluationComparisonResponse.model_validate(pair)
                    if pair is not None
                    else self.compare(
                        EvaluationComparisonCreate(
                            baseline_run_id=current.id, candidate_run_id=run.id
                        )
                    )
                )
                evaluated_comparability.append(comparison.comparability)
                item.update(
                    {
                        "quality_metrics": run.aggregate_metrics,
                        "evaluation_comparison_id": str(comparison.id),
                        "metric_deltas": comparison.metric_deltas,
                        "critical_regressions": comparison.critical_regressions,
                        "case_outcomes": {
                            "improved": comparison.improved_cases,
                            "unchanged": comparison.unchanged_cases,
                            "regressed": comparison.regressed_cases,
                        },
                        "comparability": comparison.comparability,
                    }
                )
            materialized.append(item)
        comparability = (
            "comparable"
            if evaluated_comparability
            and all(value == "comparable" for value in evaluated_comparability)
            else "partial_evidence"
        )
        payload = {
            "project_id": str(request.project_id),
            "capability_contract_id": str(request.capability_contract_id),
            "suite_revision_id": str(request.suite_revision_id),
            "current_run_id": str(request.current_run_id),
            "candidates": materialized,
        }
        fingerprint = _canonical_digest(payload)
        existing = self.session.scalar(
            select(ModelComparison).where(ModelComparison.evidence_fingerprint == fingerprint)
        )
        if existing is not None:
            return ModelComparisonResponse.model_validate(existing)
        model_comparison = ModelComparison(
            project_id=request.project_id,
            capability_contract_id=request.capability_contract_id,
            suite_revision_id=request.suite_revision_id,
            current_run_id=request.current_run_id,
            title=request.title,
            candidates=materialized,
            comparability=comparability,
            evidence_fingerprint=fingerprint,
        )
        self.session.add(model_comparison)
        self.session.commit()
        self.session.refresh(model_comparison)
        return ModelComparisonResponse.model_validate(model_comparison)

    def _pipeline_comparison_evidence(
        self, pipeline: RetrievalPipelineIdentity, suite_revision_id: uuid.UUID
    ) -> dict[str, Any]:
        run = self.session.scalar(
            select(RerankingEvaluationRun)
            .where(
                RerankingEvaluationRun.pipeline_identity_id == pipeline.id,
                RerankingEvaluationRun.suite_revision_id == suite_revision_id,
                RerankingEvaluationRun.status.in_({"completed", "completed_with_errors"}),
            )
            .order_by(RerankingEvaluationRun.completed_at.desc())
        )
        if run is None:
            raise EvaluationError(
                "pipeline_evaluation_missing",
                "evaluated pipeline requires a completed fixed-pool run",
            )
        results = list(
            self.session.scalars(
                select(RerankingCaseResult).where(RerankingCaseResult.run_id == run.id)
            )
        )
        cases = {
            case.id: case
            for case in self.session.scalars(
                select(EvaluationCase).where(EvaluationCase.suite_revision_id == suite_revision_id)
            )
        }
        control_values: dict[str, list[float]] = {metric: [] for metric in METRICS}
        outcomes = {"improved": 0, "unchanged": 0, "regressed": 0}
        critical_regressions = 0
        for result in results:
            case = cases.get(result.case_id)
            pool = self.session.get(RetrievalCandidatePool, result.candidate_pool_id)
            if case is None or pool is None:
                raise EvaluationError(
                    "candidate_pool_mismatch", "fixed-pool comparison evidence is incomplete"
                )
            control_ids = [
                str(candidate["id"]) for candidate in pool.ordered_candidates[: pipeline.output_k]
            ]
            relevant = set(case.relevant_chunk_ids)
            for metric, value in _metric_values(
                control_ids, relevant, case.relevance_grades
            ).items():
                control_values[metric].append(value)
            control_rank = next(
                (
                    index
                    for index, identifier in enumerate(control_ids, 1)
                    if identifier in relevant
                ),
                None,
            )
            control_value = control_rank if control_rank is not None else pipeline.output_k + 1
            candidate_value = (
                result.first_relevant_rank
                if result.first_relevant_rank is not None
                else pipeline.output_k + 1
            )
            classification = (
                "improved"
                if candidate_value < control_value
                else "regressed"
                if candidate_value > control_value
                else "unchanged"
            )
            outcomes[classification] += 1
            critical_regressions += int(classification == "regressed" and case.critical)
        if len(results) != run.expected_cases or not results:
            raise EvaluationError(
                "pipeline_not_comparable", "fixed-pool run does not cover the complete suite"
            )
        control_metrics = {
            metric: sum(values) / len(values) for metric, values in control_values.items()
        }
        quality_metrics = {str(key): float(value) for key, value in run.aggregate_metrics.items()}
        comparability = (
            "comparable"
            if run.status == "completed"
            and run.error_count == 0
            and run.completed_cases == run.expected_cases
            else "partial_evidence"
        )
        return {
            "quality_metrics": quality_metrics,
            "control_quality_metrics": control_metrics,
            "reranking_run_id": str(run.id),
            "metric_deltas": {
                metric: quality_metrics[metric] - value for metric, value in control_metrics.items()
            },
            "critical_regressions": critical_regressions,
            "case_outcomes": outcomes,
            "comparability": comparability,
        }

    def model_comparison(self, comparison_id: uuid.UUID) -> ModelComparisonResponse:
        item = self.session.get(ModelComparison, comparison_id)
        if item is None:
            raise EvaluationError(
                "model_comparison_not_found", "model comparison not found", status_code=404
            )
        return ModelComparisonResponse.model_validate(item)

    def model_comparisons(self) -> list[ModelComparisonResponse]:
        return [
            ModelComparisonResponse.model_validate(item)
            for item in self.session.scalars(
                select(ModelComparison).order_by(ModelComparison.created_at.desc())
            )
        ]

    def advisor_policy(self) -> AdvisorPolicyResponse:
        return AdvisorPolicyResponse.model_validate(self._advisor_policy())

    def update_advisor_policy(self, request: AdvisorPolicyUpdate) -> AdvisorPolicyResponse:
        policy = self._advisor_policy()
        policy.maximum_latency_p95_regression_ratio = request.maximum_latency_p95_regression_ratio
        policy.minimum_metric_deltas = {
            str(metric): value for metric, value in request.minimum_metric_deltas.items()
        }
        policy.rationale = request.rationale
        policy.version += 1
        self.session.commit()
        self.session.refresh(policy)
        return AdvisorPolicyResponse.model_validate(policy)

    def recommend(
        self, comparison_id: uuid.UUID, request: AdvisorRecommendationCreate
    ) -> AdvisorRecommendationResponse:
        comparison = self.session.get(ModelComparison, comparison_id)
        if comparison is None:
            raise EvaluationError(
                "model_comparison_not_found", "model comparison not found", status_code=404
            )
        candidate = next(
            (
                item
                for item in comparison.candidates
                if item["candidate_key"] == request.candidate_key
            ),
            None,
        )
        if candidate is None:
            raise EvaluationError(
                "comparison_candidate_not_found", "comparison candidate not found", status_code=404
            )
        current = self.session.get(EvaluationRun, comparison.current_run_id)
        if current is None:
            raise EvaluationError(
                "current_run_not_found", "comparison current run not found", status_code=404
            )
        target_kind = candidate.get("candidate_kind", "embedding_deployment")
        if target_kind not in {"embedding_deployment", "retrieval_pipeline"}:
            raise EvaluationError("invalid_candidate_kind", "unsupported comparison candidate kind")
        candidate_pipeline_value = candidate.get("pipeline_identity_id")
        candidate_pipeline_id = (
            uuid.UUID(str(candidate_pipeline_value)) if candidate_pipeline_value else None
        )
        current_pipeline_id: uuid.UUID | None = None
        pipeline: RetrievalPipelineIdentity | None = None
        if target_kind == "retrieval_pipeline":
            pipeline = self.session.get(RetrievalPipelineIdentity, candidate_pipeline_id)
            if pipeline is None:
                raise EvaluationError(
                    "pipeline_not_comparable", "candidate pipeline identity was not found"
                )
            reranking_run = self.session.scalar(
                select(RerankingEvaluationRun)
                .where(
                    RerankingEvaluationRun.pipeline_identity_id == pipeline.id,
                    RerankingEvaluationRun.suite_revision_id == comparison.suite_revision_id,
                    RerankingEvaluationRun.status.in_({"completed", "completed_with_errors"}),
                )
                .order_by(RerankingEvaluationRun.completed_at.desc())
            )
            if reranking_run is None:
                raise EvaluationError(
                    "pipeline_evaluation_missing",
                    "pipeline recommendation requires completed fixed-pool evidence",
                )
            current_pipeline_id = reranking_run.control_pipeline_identity_id
        policy = self._advisor_policy()
        policy_snapshot = {
            "key": policy.key,
            "version": policy.version,
            "required_evidence_level": policy.required_evidence_level,
            "critical_regression_hard_block": policy.critical_regression_hard_block,
            "maximum_latency_p95_regression_ratio": policy.maximum_latency_p95_regression_ratio,
            "minimum_metric_deltas": policy.minimum_metric_deltas,
            "require_verified_supply_chain": policy.require_verified_supply_chain,
            "require_runtime_fit": policy.require_runtime_fit,
            "rationale": policy.rationale,
        }
        blockers = list(candidate.get("blockers", []))
        evidence_level = str(candidate.get("provenance", {}).get("evidence_level", "UNKNOWN"))
        evaluated = candidate.get("status") == "evaluated"
        if not evaluated:
            blockers.append("local_project_evaluation_missing")
        if evaluated and candidate.get("comparability") != "comparable":
            blockers.append("evaluation_not_comparable")
        if (
            policy.critical_regression_hard_block
            and (candidate.get("critical_regressions") or 0) > 0
        ):
            blockers.append("critical_regression")
        security = candidate.get("security_state", {})
        if (
            policy.require_verified_supply_chain
            and security.get("supply_chain_status") != "verified"
        ):
            blockers.append("supply_chain_not_verified")
        if security.get("license_status") not in {"approved", "compatible"}:
            blockers.append("license_not_approved")
        resources = candidate.get("resource_evidence", {})
        if policy.require_runtime_fit and resources.get("runtime_compatible") is not True:
            blockers.append("runtime_compatibility_not_proven")
        if policy.require_runtime_fit and resources.get("gpu_fit") is not True:
            blockers.append("insufficient_vram_or_fit_not_proven")
        if resources.get("stale") is True:
            blockers.append("runtime_evidence_stale")
        latency = candidate.get("latency_ms", {})
        baseline_p95 = latency.get("baseline_p95")
        candidate_p95 = latency.get("p95")
        latency_deltas: dict[str, Any] = {}
        if (
            isinstance(baseline_p95, float | int)
            and isinstance(candidate_p95, float | int)
            and baseline_p95 > 0
        ):
            p95_delta = candidate_p95 - baseline_p95
            p95_ratio = p95_delta / baseline_p95
            latency_deltas = {"p95_ms": p95_delta, "p95_regression_ratio": p95_ratio}
            if p95_ratio > policy.maximum_latency_p95_regression_ratio:
                blockers.append("latency_p95_regression_exceeds_policy")
        quality_deltas = candidate.get("metric_deltas", {})
        for metric, minimum in policy.minimum_metric_deltas.items():
            if evaluated and quality_deltas.get(metric, float("-inf")) < minimum:
                blockers.append(f"{metric}_below_policy")
        blockers = list(dict.fromkeys(blockers))
        improvements = [
            f"{metric} +{delta:.6f}" for metric, delta in quality_deltas.items() if delta > 0
        ]
        if not evaluated:
            verdict = "REQUIRES_MORE_EVIDENCE"
        elif blockers:
            verdict = "KEEP_CURRENT"
        elif improvements and target_kind == "retrieval_pipeline":
            verdict = "KEEP_CURRENT_EMBEDDING_ADD_RERANKER_CANDIDATE"
        elif improvements:
            verdict = "PROMOTION_ELIGIBLE"
        else:
            verdict = "PROMOTION_NOT_RECOMMENDED"
        runtime_measured = resources.get("measured") is True
        confidence = (
            "HIGH"
            if evaluated
            and evidence_level == "A"
            and runtime_measured
            and candidate.get("comparability") == "comparable"
            else ("MEDIUM" if evaluated else "LOW")
        )
        resource_deltas = {
            "artifact_size_bytes": candidate.get("artifact_size_bytes"),
            "resident_vram_bytes": resources.get("resident_vram_bytes"),
            "peak_vram_bytes": resources.get("peak_vram_bytes"),
            "cold_load_time_ms": resources.get("cold_load_time_ms"),
        }
        evidence_payload = {
            "comparison_fingerprint": comparison.evidence_fingerprint,
            "candidate_key": request.candidate_key,
            "target_kind": target_kind,
            "current_pipeline_identity_id": str(current_pipeline_id)
            if current_pipeline_id
            else None,
            "candidate_pipeline_identity_id": str(candidate_pipeline_id)
            if candidate_pipeline_id
            else None,
            "policy": policy_snapshot,
            "quality_deltas": quality_deltas,
            "latency_deltas": latency_deltas,
            "resource_deltas": resource_deltas,
            "blockers": blockers,
            "verdict": verdict,
        }
        fingerprint = _canonical_digest(evidence_payload)
        existing = self.session.scalar(
            select(AdvisorRecommendation).where(
                AdvisorRecommendation.evidence_fingerprint == fingerprint
            )
        )
        if existing is not None:
            return AdvisorRecommendationResponse.model_validate(existing)
        recommendation = AdvisorRecommendation(
            comparison_id=comparison.id,
            project_id=comparison.project_id,
            capability_contract_id=comparison.capability_contract_id,
            policy_id=policy.id,
            candidate_key=request.candidate_key,
            current_deployment_id=current.capability_deployment_id,
            candidate_deployment_id=(
                pipeline.reranker_deployment_id
                if pipeline is not None
                else candidate.get("candidate_deployment_id")
            ),
            current_embedding_space=current.embedding_space_ref,
            candidate_embedding_space=(
                pipeline.embedding_space_ref
                if pipeline is not None
                else candidate.get("embedding_space")
            ),
            target_kind=target_kind,
            current_pipeline_identity_id=current_pipeline_id,
            candidate_pipeline_identity_id=candidate_pipeline_id,
            verdict=verdict,
            confidence=confidence,
            evidence_level=evidence_level,
            quality_deltas=quality_deltas,
            latency_deltas=latency_deltas,
            resource_deltas=resource_deltas,
            migration_impact=candidate.get("migration_impact", {}),
            security_state=security,
            key_improvements=improvements,
            blockers=blockers,
            policy_snapshot=policy_snapshot,
            evidence_fingerprint=fingerprint,
            status="active",
            generated_at=datetime.now(UTC),
        )
        self.session.add(recommendation)
        self.session.commit()
        self.session.refresh(recommendation)
        return AdvisorRecommendationResponse.model_validate(recommendation)

    def recommendations(self) -> list[AdvisorRecommendationResponse]:
        return [
            AdvisorRecommendationResponse.model_validate(item)
            for item in self.session.scalars(
                select(AdvisorRecommendation).order_by(AdvisorRecommendation.generated_at.desc())
            )
        ]

    def recommendation(self, recommendation_id: uuid.UUID) -> AdvisorRecommendationResponse:
        item = self.session.get(AdvisorRecommendation, recommendation_id)
        if item is None:
            raise EvaluationError(
                "recommendation_not_found", "advisor recommendation not found", status_code=404
            )
        return AdvisorRecommendationResponse.model_validate(item)

    def dismiss_recommendation(
        self, recommendation_id: uuid.UUID, request: AdvisorRecommendationDismiss
    ) -> AdvisorRecommendationResponse:
        item = self.session.get(AdvisorRecommendation, recommendation_id)
        if item is None:
            raise EvaluationError(
                "recommendation_not_found", "advisor recommendation not found", status_code=404
            )
        if item.status != "active":
            raise EvaluationError(
                "recommendation_not_active", "only active recommendations can be dismissed"
            )
        item.status = "dismissed"
        item.dismissed_at = datetime.now(UTC)
        item.dismissed_by = request.dismissed_by
        item.dismissal_reason = request.reason
        self.session.commit()
        self.session.refresh(item)
        return AdvisorRecommendationResponse.model_validate(item)

    def _advisor_policy(self) -> AdvisorPolicy:
        policy = self.session.scalar(
            select(AdvisorPolicy).where(AdvisorPolicy.key == "rag-embedding-m7")
        )
        if policy is None:
            policy = AdvisorPolicy(
                key="rag-embedding-m7",
                required_evidence_level="A",
                critical_regression_hard_block=True,
                maximum_latency_p95_regression_ratio=1.0,
                minimum_metric_deltas={name: 0.0 for name in METRICS},
                require_verified_supply_chain=True,
                require_runtime_fit=True,
                rationale=(
                    "M6 establishes critical regressions as a hard block. Project-local evidence "
                    "outranks model-card claims; a p95 increase above 100% is an operational safety "
                    "ceiling requiring explicit review, not a quality score."
                ),
                version=1,
            )
            self.session.add(policy)
            self.session.commit()
            self.session.refresh(policy)
        return policy

    def create_migration(
        self, project_id: uuid.UUID, request: EmbeddingMigrationCreate
    ) -> EmbeddingMigrationResponse:
        if (
            self.session.get(Project, project_id) is None
            or self.session.get(EmbeddingSpace, request.target_embedding_space_id) is None
        ):
            raise EvaluationError(
                "migration_reference_not_found",
                "project or embedding space not found",
                status_code=404,
            )
        item = EmbeddingMigration(
            project_id=project_id,
            **request.model_dump(),
            priority="background",
            completed_chunks=0,
            failed_chunks=0,
            retried_chunks=0,
            preflight_evidence={},
            progress_evidence={},
            validation_evidence={},
            operational_metrics={},
        )
        self.session.add(item)
        self.session.commit()
        self.session.refresh(item)
        return EmbeddingMigrationResponse.model_validate(item)

    def migration(self, migration_id: uuid.UUID) -> EmbeddingMigrationResponse:
        item = self.session.get(EmbeddingMigration, migration_id)
        if item is None:
            raise EvaluationError(
                "migration_not_found", "embedding migration not found", status_code=404
            )
        return EmbeddingMigrationResponse.model_validate(item)

    def migrations(self) -> list[EmbeddingMigrationResponse]:
        return [
            EmbeddingMigrationResponse.model_validate(item)
            for item in self.session.scalars(
                select(EmbeddingMigration).order_by(EmbeddingMigration.created_at.desc())
            )
        ]

    def update_migration(
        self, migration_id: uuid.UUID, request: MigrationUpdate
    ) -> EmbeddingMigrationResponse:
        item = self.session.get(EmbeddingMigration, migration_id)
        if item is None:
            raise EvaluationError(
                "migration_not_found", "embedding migration not found", status_code=404
            )
        if request.status not in MIGRATION_TRANSITIONS[item.status]:
            raise EvaluationError(
                "invalid_migration_transition",
                f"cannot transition {item.status} to {request.status}",
            )
        if request.completed_chunks + request.failed_chunks > item.total_chunks:
            raise EvaluationError(
                "invalid_migration_progress", "migration progress exceeds total chunks"
            )
        if (
            request.status == "backfilling"
            and item.status == "preflight"
            and not request.preflight_evidence.get("passed")
        ):
            raise EvaluationError("preflight_required", "successful preflight evidence is required")
        if request.status == "ready_for_evaluation":
            complete = request.completed_chunks == item.total_chunks and request.failed_chunks == 0
            if not complete or not request.validation_evidence.get("passed"):
                raise EvaluationError(
                    "migration_incomplete", "complete validated migration required"
                )
        item.status = request.status
        item.completed_chunks = request.completed_chunks
        item.failed_chunks = request.failed_chunks
        item.retried_chunks = request.retried_chunks
        item.preflight_evidence = request.preflight_evidence or item.preflight_evidence
        item.progress_evidence = request.progress_evidence or item.progress_evidence
        item.validation_evidence = request.validation_evidence or item.validation_evidence
        item.operational_metrics = request.operational_metrics or item.operational_metrics
        item.failure_code = request.failure_code
        item.failure_message = request.failure_message
        item.evaluation_eligibility = request.status in {
            "ready_for_evaluation",
            "evaluated",
            "promotion_eligible",
            "not_eligible",
        }
        if request.status in {"preflight", "backfilling"} and item.started_at is None:
            item.started_at = datetime.now(UTC)
        if request.status in TERMINAL_MIGRATIONS:
            item.finished_at = datetime.now(UTC)
        self.session.commit()
        self.session.refresh(item)
        return EmbeddingMigrationResponse.model_validate(item)

    def start_migration(self, migration_id: uuid.UUID) -> EmbeddingMigrationResponse:
        item = self.session.get(EmbeddingMigration, migration_id)
        if item is None:
            raise EvaluationError(
                "migration_not_found", "embedding migration not found", status_code=404
            )
        if "preflight" not in MIGRATION_TRANSITIONS[item.status]:
            raise EvaluationError(
                "invalid_migration_transition", f"cannot start migration from {item.status}"
            )
        item.status = "preflight"
        item.cancel_requested = False
        item.failure_code = None
        item.failure_message = None
        if item.started_at is None:
            item.started_at = datetime.now(UTC)
        self.session.commit()
        self.session.refresh(item)
        return EmbeddingMigrationResponse.model_validate(item)

    def cancel_migration(self, migration_id: uuid.UUID) -> EmbeddingMigrationResponse:
        item = self.session.get(EmbeddingMigration, migration_id)
        if item is None:
            raise EvaluationError(
                "migration_not_found", "embedding migration not found", status_code=404
            )
        if item.status in TERMINAL_MIGRATIONS:
            raise EvaluationError("migration_terminal", "terminal migration cannot be cancelled")
        item.cancel_requested = True
        self.session.commit()
        self.session.refresh(item)
        return EmbeddingMigrationResponse.model_validate(item)

    def _suite_response(
        self, suite: EvaluationSuite, revision: EvaluationSuiteRevision
    ) -> EvaluationSuiteResponse:
        cases = list(
            self.session.scalars(
                select(EvaluationCase).where(EvaluationCase.suite_revision_id == revision.id)
            )
        )
        return EvaluationSuiteResponse(
            id=suite.id,
            project_id=suite.project_id,
            key=suite.key,
            name=suite.name,
            description=suite.description,
            latest_revision_id=revision.id,
            latest_revision=revision.revision,
            case_count=len(cases),
            critical_case_count=sum(case.critical for case in cases),
            created_at=suite.created_at,
        )
