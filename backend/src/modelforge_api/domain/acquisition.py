from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AcquisitionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class DiscoverySearchRequest(AcquisitionModel):
    query: str = Field(min_length=1, max_length=255)
    limit: int = Field(default=20, ge=1, le=100)
    sort: Literal["downloads", "likes", "last_modified"] = "downloads"
    pipeline_tag: str | None = Field(default=None, max_length=128)


class DiscoveryCandidate(AcquisitionModel):
    repository_id: str
    resolved_commit_sha: str | None = None
    access_state: str
    pipeline_tag: str | None = None
    library_name: str | None = None
    tags: list[str] = Field(default_factory=list)
    downloads: int | None = None
    likes: int | None = None
    last_modified: datetime | None = None
    matched_model_id: uuid.UUID | None = None
    upstream_facts: dict[str, Any] = Field(default_factory=dict)
    local_interpretation: dict[str, Any] = Field(default_factory=dict)


class UpstreamRefreshRequest(AcquisitionModel):
    revision: str = Field(default="main", min_length=1, max_length=255)


class UpstreamFileResponse(AcquisitionModel):
    id: uuid.UUID
    path: str
    size_bytes: int | None
    blob_id: str | None
    upstream_sha256: str | None
    file_format: str
    role: str
    risk_flags: list[str]
    metadata_snapshot: dict[str, Any]


class UpstreamSnapshotResponse(AcquisitionModel):
    id: uuid.UUID
    model_id: uuid.UUID | None
    provider: str
    repository_id: str
    requested_revision: str
    resolved_commit_sha: str
    access_state: str
    metadata_snapshot: dict[str, Any]
    card_metadata: dict[str, Any]
    security_metadata: dict[str, Any]
    source_updated_at: datetime | None
    observed_at: datetime
    stale_after: datetime
    stale: bool
    files: list[UpstreamFileResponse]


class ArtifactSetResponse(AcquisitionModel):
    id: uuid.UUID
    revision_id: uuid.UUID
    snapshot_id: uuid.UUID
    variant_key: str
    label: str
    selection_reason: str
    selected_paths: list[str]
    total_size_bytes: int
    file_count: int
    availability: str
    status: str
    completeness: str
    security_status: str
    license_status: str
    immutable_at: datetime
    created_at: datetime
    updated_at: datetime


class DownloadPlanCreate(AcquisitionModel):
    artifact_set_id: uuid.UUID
    compute_node_id: uuid.UUID
    storage_root_id: uuid.UUID
    expires_in_seconds: int = Field(default=3600, ge=300, le=86400)


class DownloadPlanFileResponse(AcquisitionModel):
    ordinal: int
    path: str
    size_bytes: int
    upstream_sha256: str | None
    file_format: str
    role: str
    risk_flags: list[str]


class DownloadPlanResponse(AcquisitionModel):
    id: uuid.UUID
    artifact_set_id: uuid.UUID
    compute_node_id: uuid.UUID
    storage_root_id: uuid.UUID
    repository_id: str
    resolved_commit_sha: str
    total_size_bytes: int
    file_count: int
    status: str
    idempotency_key: str
    preflight: dict[str, Any]
    immutable_payload: dict[str, Any]
    planned_at: datetime
    expires_at: datetime
    immutable_at: datetime
    created_at: datetime
    updated_at: datetime
    stale: bool
    files: list[DownloadPlanFileResponse]


class ArtifactJobResponse(AcquisitionModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    compute_node_id: uuid.UUID
    storage_root_id: uuid.UUID
    status: str
    attempt_count: int
    progress_bytes: int
    total_bytes: int
    current_file: str | None
    cancel_requested: bool
    quarantine_relative_path: str | None
    promoted_relative_path: str | None
    error_code: str | None
    error_message: str | None
    result: dict[str, Any]
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AgentArtifactJobFile(AcquisitionModel):
    ordinal: int
    path: str
    size_bytes: int
    upstream_sha256: str | None
    file_format: str
    role: str
    risk_flags: list[str]


class AgentArtifactJobLease(AcquisitionModel):
    job_id: uuid.UUID
    lease_token: str
    lease_expires_at: datetime
    repository_id: str
    resolved_commit_sha: str
    storage_root_id: uuid.UUID
    target_root: str
    total_size_bytes: int
    reserve_bytes: int
    reserve_percent: int
    files: list[AgentArtifactJobFile]


class AgentJobProgress(AcquisitionModel):
    lease_token: str = Field(min_length=32, max_length=512)
    status: Literal["claimed", "downloading", "verifying", "promoting"]
    progress_bytes: int = Field(ge=0)
    current_file: str | None = Field(default=None, max_length=2048)
    quarantine_relative_path: str | None = Field(default=None, max_length=2048)


class AgentJobControl(AcquisitionModel):
    accepted: bool
    cancel_requested: bool
    lease_expires_at: datetime


class CompletedFile(AcquisitionModel):
    path: str
    relative_path: str
    size_bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    inspections: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("path", "relative_path")
    @classmethod
    def safe_path(cls, value: str) -> str:
        normalized = value.replace("\\", "/")
        if normalized.startswith("/") or ".." in normalized.split("/"):
            raise ValueError("path must be relative and confined")
        return normalized


class AgentJobComplete(AcquisitionModel):
    lease_token: str = Field(min_length=32, max_length=512)
    promoted_relative_path: str
    capacity_observation: dict[str, Any]
    files: list[CompletedFile] = Field(min_length=1)


class AgentJobFailure(AcquisitionModel):
    lease_token: str = Field(min_length=32, max_length=512)
    error_code: str = Field(min_length=1, max_length=64)
    error_message: str = Field(min_length=1, max_length=2000)
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)
