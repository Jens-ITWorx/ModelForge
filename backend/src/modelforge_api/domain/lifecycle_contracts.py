from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LifecycleModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class LifecycleEnvironment(StrEnum):
    LAB = "LAB"
    PRODUCTION = "PRODUCTION"


class DeploymentLifecycleState(StrEnum):
    CANDIDATE = "CANDIDATE"
    LAB_READY = "LAB_READY"
    PROMOTION_ELIGIBLE = "PROMOTION_ELIGIBLE"
    CANARY = "CANARY"
    LAB_STABLE = "LAB_STABLE"
    STABLE = "STABLE"
    DRAINING = "DRAINING"
    DEPRECATED = "DEPRECATED"
    ARCHIVED = "ARCHIVED"
    MANUAL_INTERVENTION_REQUIRED = "MANUAL_INTERVENTION_REQUIRED"


class ApprovalStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"
    EXPIRED = "EXPIRED"
    STALE = "STALE"
    REVOKED = "REVOKED"


class PromotionPlanStatus(StrEnum):
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    EXECUTING = "EXECUTING"
    COMMITTED = "COMMITTED"
    ROLLED_BACK = "ROLLED_BACK"
    FAILED = "FAILED"


class OperationStage(StrEnum):
    PLANNED = "PLANNED"
    APPROVED = "APPROVED"
    PREPARING = "PREPARING"
    ACTIVATING = "ACTIVATING"
    VERIFYING = "VERIFYING"
    COMMITTED = "COMMITTED"
    ROLLING_BACK = "ROLLING_BACK"
    ROLLED_BACK = "ROLLED_BACK"
    FAILED = "FAILED"


class CanaryStatus(StrEnum):
    PLANNED = "PLANNED"
    RUNNING = "RUNNING"
    READY_FOR_PROMOTION_REVIEW = "READY_FOR_PROMOTION_REVIEW"
    ABORTED = "ABORTED"


class RetentionState(StrEnum):
    ACTIVE = "ACTIVE"
    ROLLBACK_RETAINED = "ROLLBACK_RETAINED"
    DEPRECATED = "DEPRECATED"
    ARCHIVABLE = "ARCHIVABLE"
    ARCHIVED = "ARCHIVED"


class CleanupStatus(StrEnum):
    READY = "READY"
    BLOCKED = "BLOCKED"
    STALE = "STALE"
    EXECUTED = "EXECUTED"


ALLOWED_DEPLOYMENT_TRANSITIONS: dict[
    DeploymentLifecycleState, frozenset[DeploymentLifecycleState]
] = {
    DeploymentLifecycleState.CANDIDATE: frozenset(
        {DeploymentLifecycleState.LAB_READY, DeploymentLifecycleState.DEPRECATED}
    ),
    DeploymentLifecycleState.LAB_READY: frozenset(
        {
            DeploymentLifecycleState.PROMOTION_ELIGIBLE,
            DeploymentLifecycleState.CANARY,
            DeploymentLifecycleState.DEPRECATED,
        }
    ),
    DeploymentLifecycleState.PROMOTION_ELIGIBLE: frozenset(
        {DeploymentLifecycleState.CANARY, DeploymentLifecycleState.DEPRECATED}
    ),
    DeploymentLifecycleState.CANARY: frozenset(
        {
            DeploymentLifecycleState.LAB_READY,
            DeploymentLifecycleState.LAB_STABLE,
            DeploymentLifecycleState.STABLE,
        }
    ),
    DeploymentLifecycleState.LAB_STABLE: frozenset(
        {
            DeploymentLifecycleState.CANARY,
            DeploymentLifecycleState.LAB_READY,
            DeploymentLifecycleState.DEPRECATED,
        }
    ),
    DeploymentLifecycleState.STABLE: frozenset(
        {DeploymentLifecycleState.CANARY, DeploymentLifecycleState.DRAINING}
    ),
    DeploymentLifecycleState.DRAINING: frozenset(
        {DeploymentLifecycleState.STABLE, DeploymentLifecycleState.DEPRECATED}
    ),
    DeploymentLifecycleState.DEPRECATED: frozenset({DeploymentLifecycleState.ARCHIVED}),
    DeploymentLifecycleState.ARCHIVED: frozenset(),
    DeploymentLifecycleState.MANUAL_INTERVENTION_REQUIRED: frozenset(),
}


def assert_deployment_transition(
    current: DeploymentLifecycleState,
    target: DeploymentLifecycleState,
) -> None:
    if target not in ALLOWED_DEPLOYMENT_TRANSITIONS[current]:
        raise ValueError(f"lifecycle transition {current} -> {target} is not allowed")


class ServingTransitionSelection(LifecycleModel):
    """Explicit selection; the server derives the complete immutable serving contract."""

    current_deployment_id: uuid.UUID
    candidate_deployment_id: uuid.UUID
    production_approval_id: uuid.UUID
    expected_route_generation: int = Field(ge=0)
    comparison_ids: dict[uuid.UUID, uuid.UUID] = Field(min_length=1, max_length=1000)


class ServingTransitionContract(LifecycleModel):
    version: Literal[1] = 1
    production_validation: Literal["SATISFIED"] = "SATISFIED"
    selection: ServingTransitionSelection
    capability_contract_id: uuid.UUID
    current: dict[str, Any]
    candidate: dict[str, Any]
    experiment_routes: dict[str, dict[str, Any]]
    bindings: dict[str, dict[str, Any]]
    comparisons: dict[str, dict[str, Any]]
    production_approval_fingerprint: str


class LifecycleEvidenceBundle(LifecycleModel):
    serving_transition: ServingTransitionSelection | None = None
    artifact_set_id: uuid.UUID | None = None
    model_revision_id: uuid.UUID | None = None
    runtime_profile_id: uuid.UUID | None = None
    runtime_probe_id: uuid.UUID | None = None
    production_execution_approval_id: uuid.UUID | None = None
    runtime_image_digest: str | None = Field(default=None, max_length=128)
    artifact_digests: list[str] = Field(default_factory=list, max_length=1000)
    capability_deployment_id: uuid.UUID | None = None
    project_binding_id: uuid.UUID | None = None
    project_fit_evidence_id: uuid.UUID | None = None
    evaluation_run_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)
    resource_envelope_id: uuid.UUID | None = None
    embedding_space_id: uuid.UUID | None = None
    retrieval_pipeline_id: uuid.UUID | None = None
    migration_id: uuid.UUID | None = None
    rollback_target_ref: str | None = Field(default=None, max_length=255)
    integrity: Literal["UNKNOWN", "VERIFIED", "CORRUPT"] = "UNKNOWN"
    security: Literal["UNREVIEWED", "APPROVED", "BLOCKED"] = "UNREVIEWED"
    license: Literal["UNKNOWN", "APPROVED", "BLOCKED"] = "UNKNOWN"
    runtime: Literal["UNPROBED", "PROVEN", "INCOMPATIBLE"] = "UNPROBED"
    evaluation: Literal["NOT_EVALUATED", "EVALUATED", "REGRESSED", "PROMOTION_ELIGIBLE"] = (
        "NOT_EVALUATED"
    )
    project_fit: Literal[
        "UNKNOWN",
        "REQUIRES_MORE_EVIDENCE",
        "ELIGIBLE",
        "BLOCKED",
        "DEFERRED_EXTERNAL_VALIDATION",
        "KEEP_LAB",
    ] = "UNKNOWN"
    engineering_integration: Literal["UNKNOWN", "PASS", "INCOMPLETE", "BLOCKED"] = "UNKNOWN"
    platform_readiness: Literal["UNKNOWN", "LAB_READY", "PROMOTION_ELIGIBLE", "STABLE"] = (
        "UNKNOWN"
    )
    production_validation: Literal[
        "NOT_REQUIRED", "REQUIRED", "DEFERRED_EXTERNAL_VALIDATION", "SATISFIED"
    ] = "REQUIRED"
    scheduler_readiness: Literal["UNKNOWN", "READY", "BLOCKED"] = "UNKNOWN"
    critical_regressions: int = Field(default=0, ge=0)
    evidence_revisions: dict[str, str] = Field(default_factory=dict)


class ApprovalPolicyCreate(LifecycleModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9-]+$", max_length=128)
    scope: Literal["LAB_PROMOTION", "CAPABILITY_PRODUCTION", "PROJECT_PRODUCTION"]
    requirements: dict[str, Any]
    created_by: str = Field(min_length=1, max_length=255)


class ApprovalPolicyResponse(LifecycleModel):
    id: uuid.UUID
    key: str
    revision: int
    scope: str
    requirements: dict[str, Any]
    fingerprint: str
    active: bool
    created_by: str
    created_at: datetime


class LifecycleSubjectCreate(LifecycleModel):
    target_type: Literal[
        "CAPABILITY_DEPLOYMENT", "PROJECT_BINDING", "ARTIFACT_SET", "LAB_REHEARSAL"
    ]
    target_ref: str = Field(min_length=1, max_length=255)
    environment: LifecycleEnvironment
    state: DeploymentLifecycleState


class LifecycleSubjectResponse(LifecycleModel):
    id: uuid.UUID
    target_type: str
    target_ref: str
    environment: str
    state: str
    version: int
    superseded_by_ref: str | None
    created_at: datetime
    updated_at: datetime


class ApprovalRequestCreate(LifecycleModel):
    policy_key: str = Field(pattern=r"^[a-z][a-z0-9-]+$", max_length=128)
    subject_id: uuid.UUID | None = None
    target_type: Literal[
        "CAPABILITY_DEPLOYMENT", "PROJECT_BINDING", "CAPABILITY", "ARTIFACT_SET", "LAB_REHEARSAL"
    ]
    target_ref: str = Field(min_length=1, max_length=255)
    environment: LifecycleEnvironment
    requested_transition: DeploymentLifecycleState
    evidence: LifecycleEvidenceBundle
    requested_by: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=8, max_length=4000)
    expires_at: datetime | None = None


class ApprovalDecision(LifecycleModel):
    actor: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=8, max_length=4000)


class ApprovalRequestResponse(LifecycleModel):
    id: uuid.UUID
    policy_revision_id: uuid.UUID
    policy_key: str
    policy_revision: int
    version: int
    subject_id: uuid.UUID | None
    target_type: str
    target_ref: str
    environment: str
    requested_transition: str
    evidence_snapshot: dict[str, Any]
    evidence_fingerprint: str
    status: str
    blockers: list[str]
    warnings: list[str]
    requested_by: str
    approved_by: str | None
    reason: str
    expires_at: datetime | None
    stale_at: datetime | None
    decided_at: datetime | None
    created_at: datetime


class PromotionPlanCreate(LifecycleModel):
    approval_request_id: uuid.UUID
    subject_id: uuid.UUID
    desired_state: DeploymentLifecycleState
    migration_class: Literal["transparent", "behavioral", "requires_reindex", "schema_breaking"]
    candidate_deployment_id: uuid.UUID | None = None
    rollback_target_ref: str = Field(min_length=1, max_length=255)
    project_consumers: list[str] = Field(default_factory=list, max_length=1000)
    affected_identities: dict[str, Any] = Field(default_factory=dict)
    migration_id: uuid.UUID | None = None
    canary_strategy: dict[str, Any] = Field(default_factory=dict)
    drain_strategy: dict[str, Any] = Field(default_factory=dict)
    health_gates: dict[str, Any] = Field(default_factory=dict)
    automatic_abort_conditions: list[str] = Field(default_factory=list)
    created_by: str = Field(min_length=1, max_length=255)


class PromotionPlanResponse(LifecycleModel):
    id: uuid.UUID
    approval_request_id: uuid.UUID
    subject_id: uuid.UUID
    current_state: str
    desired_state: str
    migration_class: str
    candidate_deployment_id: uuid.UUID | None
    rollback_target_ref: str
    project_consumers: list[str]
    affected_identities: dict[str, Any]
    impact_analysis: dict[str, Any]
    migration_id: uuid.UUID | None
    canary_strategy: dict[str, Any]
    drain_strategy: dict[str, Any]
    health_gates: dict[str, Any]
    automatic_abort_conditions: list[str]
    plan_fingerprint: str
    status: str
    version: int
    created_by: str
    approved_by: str | None
    immutable_at: datetime | None
    created_at: datetime


class PlanExecutionCreate(LifecycleModel):
    executor: str = Field(min_length=1, max_length=255)
    idempotency_key: str = Field(min_length=8, max_length=128)
    expected_subject_version: int = Field(ge=1)
    rehearsal_pause_stage: Literal["PREPARING"] | None = None


class CanaryObservation(LifecycleModel):
    request_count: int = Field(ge=0)
    error_count: int = Field(ge=0)
    latency_p95_ms: float = Field(ge=0)
    capability_health: Literal["HEALTHY", "UNHEALTHY"]
    scheduler_ready: bool
    critical_project_failures: int = Field(default=0, ge=0)
    external_pressure: bool = False
    worker_healthy: bool = True

    @model_validator(mode="after")
    def validate_counts(self) -> CanaryObservation:
        if self.error_count > self.request_count:
            raise ValueError("error_count cannot exceed request_count")
        return self


class LifecycleOperationResponse(LifecycleModel):
    id: uuid.UUID
    promotion_plan_id: uuid.UUID
    version: int
    stage: str
    idempotency_key: str
    expected_subject_version: int
    requester: str
    approver: str
    executor: str
    failure_code: str | None
    failure_details: dict[str, Any]
    rollback_duration_ms: float | None
    started_at: datetime
    finished_at: datetime | None
    canary: dict[str, Any] | None = None


class RetentionPolicyCreate(LifecycleModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9-]+$", max_length=128)
    minimum_rollback_days: int = Field(ge=1, le=3650)
    requirements: dict[str, Any] = Field(default_factory=dict)
    created_by: str = Field(min_length=1, max_length=255)


class RetentionPolicyResponse(LifecycleModel):
    id: uuid.UUID
    key: str
    revision: int
    minimum_rollback_days: int
    requirements: dict[str, Any]
    fingerprint: str
    active: bool
    created_by: str
    created_at: datetime


class CleanupPlanCreate(LifecycleModel):
    target_type: Literal["ARTIFACT_SET", "ARTIFACT_LOCATION"]
    target_ref: uuid.UUID
    action: Literal["ARCHIVE_METADATA", "RECORD_LOCATION_REMOVAL"]
    created_by: str = Field(min_length=1, max_length=255)


class CleanupPlanResponse(LifecycleModel):
    id: uuid.UUID
    target_type: str
    target_ref: str
    action: str
    dependencies: list[dict[str, Any]]
    dependency_digest: str
    reclaimable_bytes: int
    retention_state: str
    blockers: list[str]
    status: str
    created_by: str
    created_at: datetime
    executed_at: datetime | None


class CleanupExecutionCreate(LifecycleModel):
    executor: str = Field(min_length=1, max_length=255)
    confirm: Literal[True]
    physical_removal_confirmed: bool = False


class LifecycleEventResponse(LifecycleModel):
    id: uuid.UUID
    event_type: str
    object_type: str
    object_ref: str
    from_state: str | None
    to_state: str | None
    actor: str
    actor_role: str
    policy_revision_id: uuid.UUID | None
    evidence_ids: list[str]
    reason: str
    change_id: str
    details: dict[str, Any]
    occurred_at: datetime
