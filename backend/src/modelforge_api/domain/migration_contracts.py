from __future__ import annotations

import re
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class MigrationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class MigrationClass(StrEnum):
    TRANSPARENT = "TRANSPARENT"
    BEHAVIORAL = "BEHAVIORAL"
    REQUIRES_REINDEX = "REQUIRES_REINDEX"
    SCHEMA_BREAKING = "SCHEMA_BREAKING"


class MigrationState(StrEnum):
    PLANNED = "PLANNED"
    PREFLIGHT = "PREFLIGHT"
    READY = "READY"
    BACKFILLING = "BACKFILLING"
    BACKFILL_PAUSED = "BACKFILL_PAUSED"
    BACKFILL_COMPLETE = "BACKFILL_COMPLETE"
    VALIDATING = "VALIDATING"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    READY_FOR_SHADOW = "READY_FOR_SHADOW"
    SHADOWING = "SHADOWING"
    READY_FOR_CUTOVER = "READY_FOR_CUTOVER"
    CUTOVER_PREPARING = "CUTOVER_PREPARING"
    CUTTING_OVER = "CUTTING_OVER"
    VERIFYING_CUTOVER = "VERIFYING_CUTOVER"
    CUTOVER_COMMITTED = "CUTOVER_COMMITTED"
    ROLLING_BACK = "ROLLING_BACK"
    ROLLED_BACK = "ROLLED_BACK"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    MANUAL_INTERVENTION_REQUIRED = "MANUAL_INTERVENTION_REQUIRED"


class CutoverStage(StrEnum):
    PREPARING = "PREPARING"
    LOCKING = "LOCKING"
    SWITCHING = "SWITCHING"
    VERIFYING = "VERIFYING"
    COMMITTING = "COMMITTING"
    COMMITTED = "COMMITTED"
    ROLLING_BACK = "ROLLING_BACK"
    ROLLED_BACK = "ROLLED_BACK"
    FAILED = "FAILED"


class BatchState(StrEnum):
    PLANNED = "PLANNED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    RETRYABLE_FAILED = "RETRYABLE_FAILED"
    PERMANENTLY_FAILED = "PERMANENTLY_FAILED"


class MigrationFailureCode(StrEnum):
    SOURCE_CHANGED = "SOURCE_CHANGED"
    STALE_SOURCE = "STALE_SOURCE"
    TARGET_CONFLICT = "TARGET_CONFLICT"
    CAPABILITY_UNAVAILABLE = "CAPABILITY_UNAVAILABLE"
    BATCH_FAILED = "BATCH_FAILED"
    VECTOR_INVALID = "VECTOR_INVALID"
    WRITE_FAILED = "WRITE_FAILED"
    CHECKPOINT_FAILED = "CHECKPOINT_FAILED"
    CONTENT_HASH_MISMATCH = "CONTENT_HASH_MISMATCH"
    TARGET_SCHEMA_MISMATCH = "TARGET_SCHEMA_MISMATCH"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    HEALTH_CHECK_FAILED = "HEALTH_CHECK_FAILED"
    ROLLBACK_FAILED = "ROLLBACK_FAILED"
    STALE_APPROVAL = "STALE_APPROVAL"


ALLOWED_TRANSITIONS: dict[MigrationState, frozenset[MigrationState]] = {
    MigrationState.PLANNED: frozenset(
        {MigrationState.PREFLIGHT, MigrationState.CANCELLED, MigrationState.FAILED}
    ),
    MigrationState.PREFLIGHT: frozenset(
        {MigrationState.READY, MigrationState.FAILED, MigrationState.CANCELLED}
    ),
    MigrationState.READY: frozenset(
        {MigrationState.BACKFILLING, MigrationState.CANCELLED, MigrationState.FAILED}
    ),
    MigrationState.BACKFILLING: frozenset(
        {
            MigrationState.BACKFILL_PAUSED,
            MigrationState.BACKFILL_COMPLETE,
            MigrationState.CANCELLED,
            MigrationState.FAILED,
        }
    ),
    MigrationState.BACKFILL_PAUSED: frozenset(
        {MigrationState.BACKFILLING, MigrationState.CANCELLED, MigrationState.FAILED}
    ),
    MigrationState.BACKFILL_COMPLETE: frozenset(
        {MigrationState.VALIDATING, MigrationState.CANCELLED, MigrationState.FAILED}
    ),
    MigrationState.VALIDATING: frozenset(
        {
            MigrationState.VALIDATION_FAILED,
            MigrationState.READY_FOR_SHADOW,
            MigrationState.FAILED,
            MigrationState.CANCELLED,
        }
    ),
    MigrationState.VALIDATION_FAILED: frozenset(
        {MigrationState.VALIDATING, MigrationState.CANCELLED, MigrationState.FAILED}
    ),
    MigrationState.READY_FOR_SHADOW: frozenset(
        {MigrationState.SHADOWING, MigrationState.CANCELLED, MigrationState.FAILED}
    ),
    MigrationState.SHADOWING: frozenset(
        {MigrationState.READY_FOR_CUTOVER, MigrationState.CANCELLED, MigrationState.FAILED}
    ),
    MigrationState.READY_FOR_CUTOVER: frozenset(
        {MigrationState.CUTOVER_PREPARING, MigrationState.CANCELLED, MigrationState.FAILED}
    ),
    MigrationState.CUTOVER_PREPARING: frozenset(
        {MigrationState.CUTTING_OVER, MigrationState.FAILED, MigrationState.CANCELLED}
    ),
    MigrationState.CUTTING_OVER: frozenset(
        {
            MigrationState.VERIFYING_CUTOVER,
            MigrationState.ROLLING_BACK,
            MigrationState.MANUAL_INTERVENTION_REQUIRED,
        }
    ),
    MigrationState.VERIFYING_CUTOVER: frozenset(
        {
            MigrationState.CUTOVER_COMMITTED,
            MigrationState.ROLLING_BACK,
            MigrationState.MANUAL_INTERVENTION_REQUIRED,
        }
    ),
    MigrationState.CUTOVER_COMMITTED: frozenset({MigrationState.ROLLING_BACK}),
    MigrationState.ROLLING_BACK: frozenset(
        {MigrationState.ROLLED_BACK, MigrationState.MANUAL_INTERVENTION_REQUIRED}
    ),
    MigrationState.ROLLED_BACK: frozenset(),
    MigrationState.FAILED: frozenset(),
    MigrationState.CANCELLED: frozenset(),
    MigrationState.MANUAL_INTERVENTION_REQUIRED: frozenset(),
}


def assert_migration_transition(before: str, after: str) -> None:
    current = MigrationState(before)
    target = MigrationState(after)
    if target not in ALLOWED_TRANSITIONS[current]:
        raise ValueError(f"invalid migration transition {current.value} -> {target.value}")


class AdapterContract(MigrationModel):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,127}$")
    version: str = Field(min_length=1, max_length=64)
    operations: frozenset[
        Literal[
            "preflight",
            "create_shadow_target",
            "enumerate_source_items",
            "transform_batch",
            "write_batch",
            "validate_batch",
            "finalize_backfill",
            "validate_target",
            "shadow_compare",
            "cutover",
            "rollback",
            "inspect_external_state",
        ]
    ]
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    schema_operations: frozenset[str] = Field(default_factory=frozenset, max_length=32)

    @field_validator("schema_operations")
    @classmethod
    def validate_schema_operations(cls, value: frozenset[str]) -> frozenset[str]:
        if any(not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,127}", item) for item in value):
            raise ValueError("schema operations must be typed adapter keys")
        return value


class SchemaMigrationStep(MigrationModel):
    operation: str = Field(min_length=1, max_length=64)
    adapter_step: str = Field(default="manual-boundary", min_length=1, max_length=128)
    preconditions: list[str] = Field(default_factory=list, max_length=32)
    required_application_versions: dict[str, str] = Field(default_factory=dict)
    compatibility_window: str = Field(default="unspecified", min_length=1, max_length=255)
    rollback_feasible: bool = False
    irreversible: bool = False


class MigrationPlanCreate(MigrationModel):
    project_id: uuid.UUID
    project_binding_id: uuid.UUID
    capability_contract_id: uuid.UUID
    migration_class: MigrationClass
    environment: Literal["LAB", "PRODUCTION"]
    adapter: AdapterContract
    source_identity: dict[str, Any]
    target_identity: dict[str, Any]
    source_data_target: str = Field(min_length=1, max_length=512)
    target_shadow_target: str = Field(min_length=1, max_length=512)
    source_space_ref: str = Field(min_length=1, max_length=255)
    target_space_id: uuid.UUID
    corpus_revision: str = Field(min_length=1, max_length=128)
    migration_policy_revision: str = Field(min_length=1, max_length=128)
    validation_policy_revision_id: uuid.UUID
    lifecycle_approval_id: uuid.UUID
    promotion_plan_id: uuid.UUID | None = None
    rollback_target_ref: str = Field(min_length=1, max_length=512)
    total_expected_items: int = Field(ge=1, le=10_000_000)
    batch_size: int = Field(default=32, ge=1, le=256)
    max_in_flight_batches: int = Field(default=1, ge=1, le=8)
    concurrency: int = Field(default=1, ge=1, le=8)
    priority: Literal["BACKGROUND"] = "BACKGROUND"
    target_storage: dict[str, Any]
    shadow_policy: dict[str, Any]
    cutover_policy: dict[str, Any]
    rollback_retention_days: int = Field(default=30, ge=30, le=3650)
    environment_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(min_length=8, max_length=128)
    created_by: str = Field(min_length=1, max_length=255)
    irreversible: bool = False
    schema_steps: list[SchemaMigrationStep] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def identities_are_isolated(self) -> MigrationPlanCreate:
        if self.migration_class is MigrationClass.REQUIRES_REINDEX:
            if self.source_data_target == self.target_shadow_target:
                raise ValueError("reindex target must be separate from source")
            if self.source_space_ref == str(self.target_space_id):
                raise ValueError("reindex requires a distinct target embedding space")
        if self.migration_class is MigrationClass.SCHEMA_BREAKING and not self.schema_steps:
            raise ValueError("schema-breaking plans require typed adapter steps")
        return self


class MigrationPlanResponse(MigrationPlanCreate):
    id: uuid.UUID
    state: MigrationState
    version: int
    generation: int
    plan_fingerprint: str
    approval_fingerprint: str
    completed_items: int
    failed_items: int
    retryable_items: int
    permanent_failed_items: int
    last_cursor: str | None
    cancel_requested: bool
    failure_code: str | None
    failure_details: dict[str, Any]
    started_at: datetime | None
    completed_at: datetime | None
    immutable_at: datetime
    created_at: datetime
    updated_at: datetime


class MigrationValidationPolicyCreate(MigrationModel):
    key: str = Field(min_length=1, max_length=128)
    revision: int = Field(ge=1)
    required_completeness: float = Field(default=1.0, ge=0, le=1)
    allowed_failures: int = Field(default=0, ge=0)
    required_evaluation: bool = True
    critical_regressions_allowed: int = Field(default=0, ge=0)
    maximum_latency_regression_ratio: float | None = Field(default=None, ge=0)
    require_project_fit: bool = True
    require_external_validation: bool = True
    require_security_approved: bool = True
    allow_isolated_lab_cutover: bool = False
    created_by: str = Field(min_length=1, max_length=255)


class MigrationValidationPolicyResponse(MigrationValidationPolicyCreate):
    id: uuid.UUID
    fingerprint: str
    active: bool
    created_at: datetime
    immutable_at: datetime


class PreflightReport(MigrationModel):
    expected_version: int = Field(ge=1)
    adapter_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_exists: bool
    source_healthy: bool
    source_count: int = Field(ge=0)
    target_conflict_free: bool
    target_space_valid: bool
    capability_healthy: bool
    project_credential_valid: bool
    storage_sufficient: bool
    scheduler_capacity: bool
    adapter_available: bool
    rollback_source_retained: bool
    evaluation_suite_available: bool
    lifecycle_approval_current: bool
    evidence: dict[str, Any] = Field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(
            (
                self.source_exists,
                self.source_healthy,
                self.target_conflict_free,
                self.target_space_valid,
                self.capability_healthy,
                self.project_credential_valid,
                self.storage_sufficient,
                self.scheduler_capacity,
                self.adapter_available,
                self.rollback_source_retained,
                self.evaluation_suite_available,
                self.lifecycle_approval_current,
            )
        )


class BatchReport(MigrationModel):
    expected_version: int = Field(ge=1)
    generation: int = Field(ge=1)
    batch_number: int = Field(ge=0)
    cursor_start: str = Field(min_length=1, max_length=255)
    cursor_end: str = Field(min_length=1, max_length=255)
    item_count: int = Field(ge=1, le=256)
    completed_items: int = Field(ge=0, le=256)
    failed_items: int = Field(ge=0, le=256)
    retryable_items: int = Field(ge=0, le=256)
    permanent_failed_items: int = Field(ge=0, le=256)
    item_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    result_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    output_shape_valid: bool
    finite: bool
    target_space_matches: bool
    destination_committed: bool
    content_hashes_match: bool
    duration_ms: float = Field(ge=0)
    retries: int = Field(default=0, ge=0, le=20)
    error_code: MigrationFailureCode | None = None
    bounded_errors: list[dict[str, Any]] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def totals_are_consistent(self) -> BatchReport:
        if self.completed_items + self.failed_items != self.item_count:
            raise ValueError("batch outcome count must equal item count")
        if self.retryable_items + self.permanent_failed_items != self.failed_items:
            raise ValueError("failed item taxonomy is incomplete")
        return self


class StateAction(MigrationModel):
    expected_version: int = Field(ge=1)
    actor: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=1, max_length=2000)


class ValidationReport(MigrationModel):
    expected_version: int = Field(ge=1)
    generation: int = Field(ge=1)
    expected_count: int = Field(ge=0)
    actual_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    duplicate_count: int = Field(ge=0)
    malformed_count: int = Field(ge=0)
    non_finite_count: int = Field(ge=0)
    wrong_dimension_count: int = Field(ge=0)
    content_hash_mismatch_count: int = Field(ge=0)
    wrong_space_count: int = Field(ge=0)
    index_schema_matches: bool
    distance_metric_matches: bool
    payload_integrity: bool
    target_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    evaluation_run_ids: list[uuid.UUID] = Field(default_factory=list, max_length=32)
    comparable: bool
    critical_regressions: int = Field(ge=0)
    latency_regression_ratio: float | None = Field(default=None, ge=0)
    project_fit_eligible: bool
    external_validation_satisfied: bool
    security_approved: bool
    evidence: dict[str, Any] = Field(default_factory=dict)


class ValidationSnapshotResponse(ValidationReport):
    id: uuid.UUID
    migration_plan_id: uuid.UUID
    validation_policy_revision_id: uuid.UUID
    snapshot_fingerprint: str
    passed: bool
    technical_cutover_eligible: bool
    project_promotion_eligible: bool
    blockers: list[str]
    created_at: datetime
    immutable_at: datetime


class ShadowReport(MigrationModel):
    expected_version: int = Field(ge=1)
    generation: int = Field(ge=1)
    request_count: int = Field(ge=1)
    source_error_count: int = Field(ge=0)
    target_error_count: int = Field(ge=0)
    source_latency_p95_ms: float = Field(ge=0)
    target_latency_p95_ms: float = Field(ge=0)
    critical_regressions: int = Field(ge=0)
    metrics: dict[str, float]
    evidence_refs: list[str] = Field(default_factory=list, max_length=64)
    result_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class CutoverPrepare(MigrationModel):
    expected_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=128)
    actor: str = Field(min_length=1, max_length=255)
    expected_external_source: str = Field(min_length=1, max_length=512)
    observed_external_source: str = Field(min_length=1, max_length=512)
    external_state_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    configuration_version: str = Field(min_length=1, max_length=128)


class CutoverReport(MigrationModel):
    expected_version: int = Field(ge=1)
    operation_id: uuid.UUID
    generation: int = Field(ge=1)
    external_source_before: str = Field(min_length=1, max_length=512)
    external_target_after: str = Field(min_length=1, max_length=512)
    external_state_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    switch_duration_ms: float = Field(ge=0)
    target_reachable: bool
    expected_identity: bool
    capability_healthy: bool
    project_read_path_healthy: bool
    error_rate: float = Field(ge=0, le=1)
    smoke_query_count: int = Field(ge=0, le=100)
    smoke_error_count: int = Field(ge=0, le=100)
    evidence: dict[str, Any] = Field(default_factory=dict)


class RollbackReport(MigrationModel):
    expected_version: int = Field(ge=1)
    operation_id: uuid.UUID
    generation: int = Field(ge=1)
    restored_external_target: str = Field(min_length=1, max_length=512)
    external_state_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    elapsed_ms: float = Field(ge=0)
    source_reachable: bool
    exact_identity_restored: bool
    capability_healthy: bool
    project_read_path_healthy: bool
    evidence: dict[str, Any] = Field(default_factory=dict)


class ReconciliationReport(MigrationModel):
    operation_id: uuid.UUID
    generation: int = Field(ge=1)
    observed_external_target: str = Field(min_length=1, max_length=512)
    external_state_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    target_healthy: bool
    source_healthy: bool
    switch_duration_ms: float | None = Field(default=None, ge=0)
    smoke_query_count: int = Field(default=0, ge=0, le=100)
    smoke_error_count: int = Field(default=0, ge=0, le=100)
    evidence: dict[str, Any] = Field(default_factory=dict)
    actor: Literal["migration-reconciler"] = "migration-reconciler"

    @model_validator(mode="after")
    def smoke_totals_are_consistent(self) -> ReconciliationReport:
        if self.smoke_error_count > self.smoke_query_count:
            raise ValueError("smoke errors cannot exceed smoke queries")
        return self


class MigrationBatchResponse(MigrationModel):
    id: uuid.UUID
    migration_plan_id: uuid.UUID
    batch_number: int
    generation: int
    cursor_start: str
    cursor_end: str
    item_count: int
    completed_items: int
    failed_items: int
    retryable_items: int
    permanent_failed_items: int
    item_fingerprint: str
    result_fingerprint: str | None
    status: BatchState
    attempts: int
    duration_ms: float | None
    error_code: str | None
    bounded_errors: list[dict[str, Any]]
    started_at: datetime | None
    completed_at: datetime | None


class CutoverOperationResponse(MigrationModel):
    id: uuid.UUID
    migration_plan_id: uuid.UUID
    stage: CutoverStage
    idempotency_key: str
    generation: int
    expected_plan_version: int
    source_before: str
    target_after: str
    external_state_fingerprint: str
    health_evidence: dict[str, Any]
    failure_code: str | None
    failure_details: dict[str, Any]
    switch_duration_ms: float | None
    rollback_duration_ms: float | None
    started_at: datetime
    finished_at: datetime | None


class MigrationEventResponse(MigrationModel):
    id: uuid.UUID
    migration_plan_id: uuid.UUID
    operation_id: uuid.UUID | None
    event_type: str
    before_state: str | None
    after_state: str | None
    actor: str
    policy_revision: str
    evidence_refs: list[str]
    reason: str
    source_identity: dict[str, Any]
    target_identity: dict[str, Any]
    generation: int
    change_id: str
    details: dict[str, Any]
    occurred_at: datetime
