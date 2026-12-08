from __future__ import annotations

import math
import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EvaluationType = Literal[
    "retrieval", "ocr", "visual-retrieval", "asr", "tts", "generation", "llm"
]
CapabilityRecommendationState = Literal[
    "KEEP_CURRENT",
    "LAB_READY",
    "PROMOTION_ELIGIBLE",
    "REQUIRES_MORE_EVIDENCE",
    "BLOCKED",
]
MetricDirection = Literal["higher_is_better", "lower_is_better", "informational"]
_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")

ALLOWED_METRICS: dict[str, frozenset[str]] = {
    "retrieval": frozenset({"recall_at_5", "recall_at_10", "mrr", "ndcg_at_10"}),
    "ocr": frozenset({"cer", "wer", "text_accuracy", "field_accuracy", "layout_accuracy", "latency_ms", "peak_vram_bytes"}),
    "visual-retrieval": frozenset({"recall_at_1", "recall_at_5", "recall_at_10", "mrr", "latency_ms", "peak_vram_bytes"}),
    "asr": frozenset({"wer", "real_time_factor", "latency_ms", "peak_vram_bytes"}),
    "tts": frozenset({"latency_ms", "real_time_factor", "peak_vram_bytes"}),
    "generation": frozenset({"latency_ms", "peak_vram_bytes"}),
    "llm": frozenset({"task_success", "structured_output_validity", "latency_ms", "peak_vram_bytes"}),
}


class EvaluationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class MetricDefinition(EvaluationModel):
    name: str
    direction: MetricDirection
    unit: str = Field(min_length=1, max_length=64)
    minimum: float | None = None
    maximum: float | None = None

    @model_validator(mode="after")
    def valid_range(self) -> MetricDefinition:
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("metric minimum cannot exceed maximum")
        return self


class CapabilityEvaluationCase(EvaluationModel):
    key: str
    fixture_ref: str = Field(min_length=1, max_length=512)
    fixture_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    ground_truth: dict[str, Any]
    labels: list[str] = Field(default_factory=list)
    critical: bool = False

    @field_validator("key")
    @classmethod
    def valid_key(cls, value: str) -> str:
        if not _KEY.fullmatch(value):
            raise ValueError("case key must be a safe identifier")
        return value


class CapabilityEvaluationSuiteCreate(EvaluationModel):
    capability: str = Field(pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$")
    contract_version: int = Field(default=1, ge=1)
    key: str
    evaluation_type: EvaluationType
    revision: str
    dataset_revision: str
    metrics: list[MetricDefinition] = Field(min_length=1)
    cases: list[CapabilityEvaluationCase] = Field(min_length=1, max_length=500)
    thresholds: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_definition(self) -> CapabilityEvaluationSuiteCreate:
        for key in (self.key, self.revision, self.dataset_revision):
            if not _KEY.fullmatch(key):
                raise ValueError("suite identifiers must be safe")
        metric_names = [item.name for item in self.metrics]
        if len(metric_names) != len(set(metric_names)):
            raise ValueError("metric names must be unique")
        unsupported = set(metric_names) - ALLOWED_METRICS[self.evaluation_type]
        if unsupported:
            raise ValueError(f"metrics are invalid for {self.evaluation_type}: {sorted(unsupported)}")
        if set(self.thresholds) - set(metric_names):
            raise ValueError("thresholds must refer to declared metrics")
        if len({item.key for item in self.cases}) != len(self.cases):
            raise ValueError("case keys must be unique")
        return self


class CapabilityEvaluationSuiteResponse(EvaluationModel):
    id: uuid.UUID
    capability: str
    contract_version: int
    key: str
    evaluation_type: EvaluationType
    revision: str
    dataset_revision: str
    definition_digest: str
    metrics: list[MetricDefinition]
    cases: list[CapabilityEvaluationCase]
    thresholds: dict[str, float]
    created_at: datetime


class CapabilityCaseResult(EvaluationModel):
    case_key: str
    metrics: dict[str, float]
    output_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["passed", "failed", "error"]
    error_code: str | None = Field(default=None, max_length=64)


class CapabilityEvaluationRunCreate(EvaluationModel):
    suite_id: uuid.UUID
    capability_deployment_id: uuid.UUID
    status: Literal["completed", "failed"]
    metrics: dict[str, float]
    cases: list[CapabilityCaseResult] = Field(min_length=1, max_length=500)
    resource_metrics: dict[str, float]
    environment_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    evidence: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime
    completed_at: datetime

    @field_validator("metrics", "resource_metrics")
    @classmethod
    def finite_values(cls, value: dict[str, float]) -> dict[str, float]:
        if any(not math.isfinite(item) for item in value.values()):
            raise ValueError("metric values must be finite")
        return value

    @model_validator(mode="after")
    def chronological(self) -> CapabilityEvaluationRunCreate:
        if self.completed_at < self.started_at:
            raise ValueError("evaluation completion precedes its start")
        return self


class CapabilityEvaluationRunResponse(EvaluationModel):
    id: uuid.UUID
    suite_id: uuid.UUID
    capability_deployment_id: uuid.UUID
    evaluation_type: EvaluationType
    status: str
    metrics: dict[str, float]
    cases: list[CapabilityCaseResult]
    resource_metrics: dict[str, float]
    environment_fingerprint: str
    evidence_digest: str
    evidence: dict[str, Any]
    started_at: datetime
    completed_at: datetime
    created_at: datetime


class CapabilityAdvisorResponse(EvaluationModel):
    capability: str
    contract_version: int
    state: CapabilityRecommendationState
    deployment_id: uuid.UUID | None = None
    evaluation_run_id: uuid.UUID | None = None
    reasons: list[str]
    automatic_promotion: Literal[False] = False
