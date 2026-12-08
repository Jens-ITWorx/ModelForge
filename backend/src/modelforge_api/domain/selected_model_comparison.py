"""Bounded operator intent and designated-consumer evidence contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from modelforge_api.domain.evaluation import EvaluationCaseDefinitionResponse, EvaluationRunComplete


class ComparisonModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class ComparisonCreate(ComparisonModel):
    project_binding_id: UUID
    consumer_client_id: UUID
    suite_revision_id: UUID
    current_deployment_id: UUID
    candidate_deployment_id: UUID
    candidate_route_id: UUID
    current_route_id: UUID | None = None
    corpus_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    retrieval_config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    current_index_ref: str = Field(min_length=1, max_length=512)
    candidate_index_ref: str = Field(min_length=1, max_length=512)
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")


class ComparisonEvaluationSummary(ComparisonModel):
    comparability: str
    eligibility: str
    metric_deltas: dict[str, float]
    critical_regressions: int


class ComparisonResponse(ComparisonModel):
    id: UUID
    project_binding_id: UUID
    consumer_client_id: UUID
    suite_revision_id: UUID
    current_deployment_id: UUID
    candidate_deployment_id: UUID
    candidate_route_id: UUID
    actor_id: str
    pins: dict[str, Any]
    pins_digest: str
    status: str
    version: int
    expected_cases: int
    current_completed_cases: int
    candidate_completed_cases: int
    claimed_at: datetime | None
    deadline_at: datetime | None
    cancel_requested_at: datetime | None
    finished_at: datetime | None
    error_code: str | None
    baseline_run_id: UUID | None
    candidate_run_id: UUID | None
    evaluation_comparison_id: UUID | None
    created_at: datetime
    updated_at: datetime
    evaluation_summary: ComparisonEvaluationSummary | None = None
    production_promotion_performed: Literal[False] = False


class ComparisonList(ComparisonModel):
    items: list[ComparisonResponse]
    total: int


class ComparisonCancel(ComparisonModel):
    expected_version: int = Field(ge=1)


class ComparisonClaim(ComparisonModel):
    comparison: ComparisonResponse
    claim_token: str
    claim_expires_at: datetime
    cases: list[EvaluationCaseDefinitionResponse]


class ComparisonClaimRequest(ComparisonModel):
    claim_token: SecretStr = Field(min_length=32, max_length=128)


class ComparisonProgress(ComparisonClaimRequest):
    current_completed_cases: int = Field(ge=0, le=100)
    candidate_completed_cases: int = Field(ge=0, le=100)


class ComparisonResult(ComparisonClaimRequest):
    pins_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    consumer_revision_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    current: EvaluationRunComplete
    candidate: EvaluationRunComplete
    current_gateway_requests: dict[UUID, UUID] = Field(max_length=100)
    candidate_gateway_requests: dict[UUID, UUID] = Field(max_length=100)


class ComparisonFinish(ComparisonClaimRequest):
    outcome: Literal["failed", "cancelled"]
    error_code: str | None = Field(default=None, max_length=64, pattern=r"^[A-Z][A-Z0-9_]*$")
