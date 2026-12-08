from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

ModelChangeStatus = Literal[
    "searching",
    "found",
    "source_checked",
    "downloaded",
    "ready_to_test",
    "tested",
    "comparison_available",
    "migration_required",
    "ready_to_activate",
    "active",
    "checked",
    "rolled_back",
    "rejected",
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelChangeCreate(Contract):
    project_binding_id: UUID
    reason: str = Field(default="Model verbeteren", min_length=1, max_length=500)


class ModelChangeCandidateLink(Contract):
    expected_version: int = Field(ge=1)
    candidate_model_id: UUID | None = None
    candidate_revision_id: UUID | None = None
    candidate_artifact_set_id: UUID | None = None
    candidate_deployment_id: UUID | None = None
    discovery_assessment_id: UUID | None = None
    download_plan_id: UUID | None = None
    artifact_job_id: UUID | None = None

    @model_validator(mode="after")
    def at_least_one_identity(self) -> ModelChangeCandidateLink:
        if not any((
            self.candidate_model_id,
            self.candidate_revision_id,
            self.candidate_artifact_set_id,
            self.candidate_deployment_id,
            self.discovery_assessment_id,
            self.download_plan_id,
            self.artifact_job_id,
        )):
            raise ValueError("at least one candidate or acquisition identity is required")
        return self


class ModelChangeEvidenceLink(Contract):
    expected_version: int = Field(ge=1)
    selected_comparison_id: UUID | None = None
    migration_plan_id: UUID | None = None
    lifecycle_plan_id: UUID | None = None

    @model_validator(mode="after")
    def at_least_one_evidence(self) -> ModelChangeEvidenceLink:
        if not any((self.selected_comparison_id, self.migration_plan_id, self.lifecycle_plan_id)):
            raise ValueError("at least one evidence reference is required")
        return self


class ModelChangeReject(Contract):
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=1000)


class ChangeModelIdentity(Contract):
    model_id: UUID | None = None
    display_name: str | None = None
    revision_id: UUID | None = None
    resolved_commit_sha: str | None = None
    artifact_set_id: UUID | None = None
    deployment_id: UUID | None = None


class ChangeAcquisition(Contract):
    discovery_assessment_id: UUID | None = None
    security_gate: str = "unknown"
    license_gate: str = "unknown"
    hardware_fit: str = "unknown"
    storage_bytes: int | None = None
    download_plan_id: UUID | None = None
    artifact_job_id: UUID | None = None
    download_status: str | None = None


class ChangeImpact(Contract):
    affected_projects: list[str] = Field(default_factory=list)
    affected_project_count: int = 0
    application_change_required: bool = False
    migration_required: bool = False
    migration_kind: str = "none"
    downtime_expected: bool = False
    rollback_available: bool = False
    blockers: list[str] = Field(default_factory=list)


class ChangeProgressStep(Contract):
    key: str
    label: str
    state: Literal["done", "current", "upcoming", "blocked"]


class ModelChangeResponse(Contract):
    id: UUID
    project_binding_id: UUID
    project_id: UUID
    project_key: str
    project_name: str
    capability: str
    status: ModelChangeStatus
    stored_status: ModelChangeStatus
    status_reason: str
    version: int
    current: ChangeModelIdentity
    candidate: ChangeModelIdentity | None = None
    acquisition: ChangeAcquisition
    selected_comparison_id: UUID | None = None
    migration_plan_id: UUID | None = None
    lifecycle_plan_id: UUID | None = None
    impact: ChangeImpact
    next_action: str
    progress: list[ChangeProgressStep]
    created_by: str
    updated_by: str
    activated_at: datetime | None = None
    checked_at: datetime | None = None
    closed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ModelChangeList(Contract):
    items: list[ModelChangeResponse]
    total: int
