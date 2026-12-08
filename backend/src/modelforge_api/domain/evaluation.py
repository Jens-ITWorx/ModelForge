from __future__ import annotations

import math
import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MetricName = Literal["recall_at_5", "recall_at_10", "mrr", "ndcg_at_10"]
TargetKind = Literal["current", "shadow"]
_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")


class EvaluationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class EvaluationCaseCreate(EvaluationModel):
    case_key: str
    query: str = Field(min_length=1, max_length=4000)
    relevant_chunk_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    relevant_document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    relevance_grades: dict[str, int] = Field(default_factory=dict)
    label_provenance: dict[str, Any]
    critical: bool = False
    review_status: Literal["reviewed", "approved"]

    @field_validator("case_key")
    @classmethod
    def valid_key(cls, value: str) -> str:
        if not _KEY.fullmatch(value):
            raise ValueError("case_key must be a safe identifier")
        return value

    @field_validator("relevant_chunk_ids")
    @classmethod
    def unique_relevance(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(value)) != len(value):
            raise ValueError("relevant chunk ids must be unique")
        return value


class EvaluationRevisionCreate(EvaluationModel):
    revision: str
    dataset_revision: str
    metrics: list[MetricName] = ["recall_at_5", "recall_at_10", "mrr", "ndcg_at_10"]
    top_k: int = Field(default=10, ge=10, le=100)
    retrieval_settings: dict[str, Any]
    thresholds: dict[str, float] = Field(default_factory=dict)
    cases: list[EvaluationCaseCreate] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_revision(self) -> EvaluationRevisionCreate:
        if not _KEY.fullmatch(self.revision) or not _KEY.fullmatch(self.dataset_revision):
            raise ValueError("revision identifiers must be safe")
        if len(set(self.metrics)) != len(self.metrics):
            raise ValueError("metrics must be unique")
        if len({case.case_key for case in self.cases}) != len(self.cases):
            raise ValueError("case keys must be unique")
        return self


class EvaluationSuiteCreate(EvaluationModel):
    project_id: uuid.UUID
    key: str
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=4000)
    revision: EvaluationRevisionCreate

    @field_validator("key")
    @classmethod
    def valid_key(cls, value: str) -> str:
        if not _KEY.fullmatch(value):
            raise ValueError("suite key must be a safe identifier")
        return value


class EvaluationSuiteResponse(EvaluationModel):
    id: uuid.UUID
    project_id: uuid.UUID
    key: str
    name: str
    description: str
    latest_revision_id: uuid.UUID
    latest_revision: str
    case_count: int
    critical_case_count: int
    created_at: datetime


class EvaluationCaseDefinitionResponse(EvaluationModel):
    id: uuid.UUID
    suite_revision_id: uuid.UUID
    case_key: str
    query: str
    relevant_chunk_ids: list[str]
    relevant_document_ids: list[str]
    relevance_grades: dict[str, int]
    label_provenance: dict[str, Any]
    critical: bool
    review_status: str
    created_at: datetime


class EvaluationRunCreate(EvaluationModel):
    project_id: uuid.UUID
    suite_revision_id: uuid.UUID
    target_kind: TargetKind
    target_index_ref: str = Field(min_length=1, max_length=512)
    embedding_space_ref: str = Field(min_length=1, max_length=255)
    capability_deployment_id: uuid.UUID | None = None
    corpus_revision: str = Field(min_length=1, max_length=128)
    retrieval_config_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    environment_fingerprint: dict[str, Any]


class RankedResult(EvaluationModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID | None = None
    score: float

    @field_validator("score")
    @classmethod
    def finite_score(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("score must be finite")
        return value


class CandidatePoolEntry(EvaluationModel):
    id: str = Field(min_length=1, max_length=255)
    document_id: str | None = Field(default=None, max_length=255)
    score: float
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("score")
    @classmethod
    def finite_score(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("score must be finite")
        return value


class RetrievalCandidatePoolCreate(EvaluationModel):
    project_id: uuid.UUID
    suite_revision_id: uuid.UUID
    evaluation_case_id: uuid.UUID
    source_embedding_space: str = Field(min_length=1, max_length=255)
    source_index_ref: str = Field(min_length=1, max_length=512)
    corpus_revision: str = Field(min_length=1, max_length=128)
    retrieval_config_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    ordered_candidates: list[CandidatePoolEntry] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def unique_ordered_ids(self) -> RetrievalCandidatePoolCreate:
        ids = [item.id for item in self.ordered_candidates]
        if len(set(ids)) != len(ids):
            raise ValueError("candidate pool ids must be unique")
        return self


class RetrievalCandidatePoolResponse(EvaluationModel):
    id: uuid.UUID
    project_id: uuid.UUID
    suite_revision_id: uuid.UUID
    evaluation_case_id: uuid.UUID
    source_embedding_space: str
    source_index_ref: str
    corpus_revision: str
    retrieval_config_digest: str
    candidate_count: int
    ordered_candidates: list[dict[str, Any]]
    fingerprint: str
    created_at: datetime
    immutable_at: datetime


class RetrievalPipelineIdentityCreate(EvaluationModel):
    project_id: uuid.UUID
    embedding_space_ref: str = Field(min_length=1, max_length=255)
    sparse_config_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    fusion_config_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    reranker_deployment_id: uuid.UUID | None = None
    reranker_config_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    candidate_k: Literal[40] = 40
    output_k: int = Field(default=10, ge=1, le=10)
    configuration: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def reranker_identity_is_complete(self) -> RetrievalPipelineIdentityCreate:
        if (self.reranker_deployment_id is None) != (self.reranker_config_digest is None):
            raise ValueError("reranker deployment and config digest must be supplied together")
        return self


class RetrievalPipelineIdentityResponse(EvaluationModel):
    id: uuid.UUID
    project_id: uuid.UUID
    embedding_space_ref: str
    sparse_config_digest: str
    fusion_config_digest: str
    reranker_deployment_id: uuid.UUID | None
    reranker_config_digest: str | None
    candidate_k: int
    output_k: int
    identity_digest: str
    configuration: dict[str, Any]
    migration_class: str
    created_at: datetime
    immutable_at: datetime


class RerankingRunCreate(EvaluationModel):
    project_id: uuid.UUID
    suite_revision_id: uuid.UUID
    pipeline_identity_id: uuid.UUID
    control_pipeline_identity_id: uuid.UUID
    candidate_pool_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    corpus_revision: str = Field(min_length=1, max_length=128)
    environment_fingerprint: dict[str, Any]


class RerankingCaseResultCreate(EvaluationModel):
    case_id: uuid.UUID
    candidate_pool_id: uuid.UUID
    ranked_results: list[RankedResult] = Field(min_length=1, max_length=10)
    retrieval_latency_ms: float = Field(ge=0, le=3_600_000)
    rerank_latency_ms: float = Field(ge=0, le=3_600_000)
    total_latency_ms: float = Field(ge=0, le=3_600_000)
    error_code: str | None = Field(default=None, max_length=64)


class RerankingRunComplete(EvaluationModel):
    results: list[RerankingCaseResultCreate] = Field(min_length=1, max_length=500)


class RerankingRunResponse(EvaluationModel):
    id: uuid.UUID
    project_id: uuid.UUID
    suite_revision_id: uuid.UUID
    pipeline_identity_id: uuid.UUID
    control_pipeline_identity_id: uuid.UUID
    reranker_deployment_id: uuid.UUID | None
    status: str
    corpus_revision: str
    candidate_pool_set_fingerprint: str
    environment_fingerprint: dict[str, Any]
    environment_digest: str
    expected_cases: int
    completed_cases: int
    error_count: int
    aggregate_metrics: dict[str, float]
    latency_metrics: dict[str, float]
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class RerankingCaseResultResponse(EvaluationModel):
    id: uuid.UUID
    run_id: uuid.UUID
    case_id: uuid.UUID
    case_key: str
    critical: bool
    candidate_pool_id: uuid.UUID
    ranked_results: list[dict[str, Any]]
    relevant_results: list[str]
    first_relevant_rank: int | None
    metrics: dict[str, float]
    retrieval_latency_ms: float
    rerank_latency_ms: float
    total_latency_ms: float
    error_code: str | None


class DiscoveryCandidateAssessmentCreate(EvaluationModel):
    model_id: uuid.UUID | None = None
    upstream_snapshot_id: uuid.UUID
    candidate_key: str
    repository_id: str = Field(min_length=3, max_length=255)
    resolved_commit_sha: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    artifact_evidence: dict[str, Any]
    security_state: dict[str, Any]
    license_state: dict[str, Any]
    gpu_fit: dict[str, Any]
    status: Literal[
        "shortlisted",
        "preflight_passed",
        "evaluated",
        "discovery_security_blocked",
        "discovery_gpu_fit_blocked",
        "license_blocked",
        "not_selected",
    ]
    rationale: str = Field(min_length=10, max_length=4000)

    @field_validator("candidate_key")
    @classmethod
    def valid_candidate_key(cls, value: str) -> str:
        if not _KEY.fullmatch(value):
            raise ValueError("candidate_key must be a safe identifier")
        return value


class DiscoveryCandidateAssessmentResponse(DiscoveryCandidateAssessmentCreate):
    id: uuid.UUID
    evidence_fingerprint: str
    created_at: datetime
    immutable_at: datetime


class EvaluationCaseResultCreate(EvaluationModel):
    case_id: uuid.UUID
    ranked_results: list[RankedResult] = Field(max_length=100)
    latency_ms: float = Field(ge=0, le=3_600_000)
    error_code: str | None = Field(default=None, max_length=64)


class EvaluationRunComplete(EvaluationModel):
    results: list[EvaluationCaseResultCreate] = Field(min_length=1, max_length=500)


class EvaluationRunResponse(EvaluationModel):
    id: uuid.UUID
    project_id: uuid.UUID
    suite_revision_id: uuid.UUID
    target_kind: str
    target_index_ref: str
    embedding_space_ref: str
    capability_deployment_id: uuid.UUID | None
    status: str
    corpus_revision: str
    retrieval_config_digest: str
    environment_fingerprint: dict[str, Any]
    environment_digest: str
    expected_cases: int
    completed_cases: int
    error_count: int
    aggregate_metrics: dict[str, float]
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class EvaluationCaseResultResponse(EvaluationModel):
    id: uuid.UUID
    run_id: uuid.UUID
    case_id: uuid.UUID
    case_key: str
    critical: bool
    ranked_results: list[dict[str, Any]]
    relevant_results: list[str]
    first_relevant_rank: int | None
    metrics: dict[str, float]
    latency_ms: float
    error_code: str | None


class EvaluationComparisonCreate(EvaluationModel):
    baseline_run_id: uuid.UUID
    candidate_run_id: uuid.UUID
    require_no_critical_regressions: bool = True
    maximum_error_rate: float = Field(default=0.0, ge=0, le=1)
    minimum_recall_at_10_delta: float = Field(default=0.0, ge=-1, le=1)


class EvaluationComparisonResponse(EvaluationModel):
    id: uuid.UUID
    project_id: uuid.UUID
    baseline_run_id: uuid.UUID
    candidate_run_id: uuid.UUID
    comparability: str
    comparability_evidence: dict[str, Any]
    metric_deltas: dict[str, float]
    improved_cases: int
    unchanged_cases: int
    regressed_cases: int
    critical_regressions: int
    case_comparisons: list[dict[str, Any]]
    promotion_eligibility: str
    eligibility_evidence: dict[str, Any]
    created_at: datetime


class ModelComparisonCandidateCreate(EvaluationModel):
    candidate_key: str
    label: str = Field(min_length=1, max_length=255)
    status: Literal["evaluated", "blocked", "unknown"]
    evaluation_run_id: uuid.UUID | None = None
    candidate_deployment_id: uuid.UUID | None = None
    embedding_space: str | None = Field(default=None, max_length=255)
    artifact_size_bytes: int | None = Field(default=None, ge=0)
    latency_ms: dict[str, float] = Field(default_factory=dict)
    resource_evidence: dict[str, Any] = Field(default_factory=dict)
    migration_impact: dict[str, Any] = Field(default_factory=dict)
    security_state: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    blockers: list[str] = Field(default_factory=list, max_length=32)
    candidate_kind: Literal["embedding_deployment", "retrieval_pipeline"] = "embedding_deployment"
    pipeline_identity_id: uuid.UUID | None = None

    @field_validator("candidate_key")
    @classmethod
    def valid_candidate_key(cls, value: str) -> str:
        if not _KEY.fullmatch(value):
            raise ValueError("candidate_key must be a safe identifier")
        return value

    @model_validator(mode="after")
    def evaluated_run_required(self) -> ModelComparisonCandidateCreate:
        if (
            self.status == "evaluated"
            and self.candidate_kind == "embedding_deployment"
            and self.evaluation_run_id is None
        ):
            raise ValueError("evaluated embedding candidate requires evaluation_run_id")
        if self.candidate_kind == "retrieval_pipeline" and self.evaluation_run_id is not None:
            raise ValueError("retrieval pipeline evidence must come from a fixed-pool run")
        if self.status != "evaluated" and self.evaluation_run_id is not None:
            raise ValueError("blocked or unknown candidate cannot claim an evaluation run")
        if self.candidate_kind == "retrieval_pipeline" and self.pipeline_identity_id is None:
            raise ValueError("retrieval pipeline candidate requires pipeline_identity_id")
        return self


class ModelComparisonCreate(EvaluationModel):
    project_id: uuid.UUID
    capability_contract_id: uuid.UUID
    suite_revision_id: uuid.UUID
    current_run_id: uuid.UUID
    title: str = Field(min_length=1, max_length=255)
    candidates: list[ModelComparisonCandidateCreate] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def unique_candidates(self) -> ModelComparisonCreate:
        if len({item.candidate_key for item in self.candidates}) != len(self.candidates):
            raise ValueError("candidate keys must be unique")
        return self


class ModelComparisonResponse(EvaluationModel):
    id: uuid.UUID
    project_id: uuid.UUID
    capability_contract_id: uuid.UUID
    suite_revision_id: uuid.UUID
    current_run_id: uuid.UUID
    title: str
    candidates: list[dict[str, Any]]
    comparability: str
    evidence_fingerprint: str
    created_at: datetime


class AdvisorPolicyUpdate(EvaluationModel):
    maximum_latency_p95_regression_ratio: float = Field(ge=0, le=10)
    minimum_metric_deltas: dict[MetricName, float]
    rationale: str = Field(min_length=20, max_length=4000)


class AdvisorPolicyResponse(EvaluationModel):
    id: uuid.UUID
    key: str
    required_evidence_level: str
    critical_regression_hard_block: bool
    maximum_latency_p95_regression_ratio: float
    minimum_metric_deltas: dict[str, float]
    require_verified_supply_chain: bool
    require_runtime_fit: bool
    rationale: str
    version: int
    created_at: datetime
    updated_at: datetime


class AdvisorRecommendationCreate(EvaluationModel):
    candidate_key: str

    @field_validator("candidate_key")
    @classmethod
    def valid_candidate_key(cls, value: str) -> str:
        if not _KEY.fullmatch(value):
            raise ValueError("candidate_key must be a safe identifier")
        return value


class AdvisorRecommendationDismiss(EvaluationModel):
    dismissed_by: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=10, max_length=2000)


class AdvisorRecommendationResponse(EvaluationModel):
    id: uuid.UUID
    comparison_id: uuid.UUID
    project_id: uuid.UUID
    capability_contract_id: uuid.UUID
    policy_id: uuid.UUID
    candidate_key: str
    current_deployment_id: uuid.UUID | None
    candidate_deployment_id: uuid.UUID | None
    current_embedding_space: str
    candidate_embedding_space: str | None
    target_kind: Literal["embedding_deployment", "retrieval_pipeline"]
    current_pipeline_identity_id: uuid.UUID | None
    candidate_pipeline_identity_id: uuid.UUID | None
    verdict: Literal[
        "KEEP_CURRENT",
        "KEEP_CURRENT_EMBEDDING_ADD_RERANKER_CANDIDATE",
        "PROMOTION_ELIGIBLE",
        "PROMOTION_NOT_RECOMMENDED",
        "REQUIRES_MORE_EVIDENCE",
    ]
    confidence: str
    evidence_level: str
    quality_deltas: dict[str, float]
    latency_deltas: dict[str, Any]
    resource_deltas: dict[str, Any]
    migration_impact: dict[str, Any]
    security_state: dict[str, Any]
    key_improvements: list[str]
    blockers: list[str]
    policy_snapshot: dict[str, Any]
    evidence_fingerprint: str
    status: str
    generated_at: datetime
    dismissed_at: datetime | None
    dismissed_by: str | None
    dismissal_reason: str | None


class EmbeddingMigrationCreate(EvaluationModel):
    source_embedding_space: str = Field(min_length=1, max_length=255)
    target_embedding_space_id: uuid.UUID
    source_index_ref: str = Field(min_length=1, max_length=512)
    target_index_ref: str = Field(min_length=1, max_length=512)
    corpus_revision: str = Field(min_length=1, max_length=128)
    total_chunks: int = Field(ge=1, le=10_000_000)
    batch_size: int = Field(default=32, ge=1, le=256)
    concurrency: int = Field(default=1, ge=1, le=8)


class MigrationUpdate(EvaluationModel):
    status: Literal[
        "preflight",
        "backfilling",
        "validating",
        "ready_for_evaluation",
        "evaluated",
        "promotion_eligible",
        "not_eligible",
        "failed",
        "cancelled",
    ]
    completed_chunks: int = Field(ge=0)
    failed_chunks: int = Field(ge=0)
    retried_chunks: int = Field(ge=0)
    preflight_evidence: dict[str, Any] = Field(default_factory=dict)
    progress_evidence: dict[str, Any] = Field(default_factory=dict)
    validation_evidence: dict[str, Any] = Field(default_factory=dict)
    operational_metrics: dict[str, Any] = Field(default_factory=dict)
    failure_code: str | None = Field(default=None, max_length=64)
    failure_message: str | None = Field(default=None, max_length=2000)


class EmbeddingMigrationResponse(EvaluationModel):
    id: uuid.UUID
    project_id: uuid.UUID
    source_embedding_space: str
    target_embedding_space_id: uuid.UUID
    source_index_ref: str
    target_index_ref: str
    corpus_revision: str
    status: str
    total_chunks: int
    completed_chunks: int
    failed_chunks: int
    retried_chunks: int
    batch_size: int
    concurrency: int
    priority: str
    preflight_evidence: dict[str, Any]
    progress_evidence: dict[str, Any]
    validation_evidence: dict[str, Any]
    operational_metrics: dict[str, Any]
    evaluation_eligibility: bool
    cancel_requested: bool
    failure_code: str | None
    failure_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime
