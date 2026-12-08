from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from modelforge_api.domain.enums import ArtifactStatus, ModelLifecycle, StorageRootStatus


class RegistryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class Page[Item](RegistryModel):
    items: list[Item]
    page: int
    page_size: int
    total: int
    pages: int


class ModelCreate(RegistryModel):
    key: str = Field(min_length=1, max_length=128, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    display_name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    source_type: Literal["huggingface", "local", "custom"] = "huggingface"
    upstream_provider: str = Field(min_length=1, max_length=64)
    upstream_source: str = Field(min_length=1, max_length=255)
    upstream_metadata: dict[str, Any] = Field(default_factory=dict)
    local_metadata: dict[str, Any] = Field(default_factory=dict)
    interpretation_metadata: dict[str, Any] = Field(default_factory=dict)
    family: str | None = None
    modalities: list[str] = Field(default_factory=list)
    parameter_metadata: dict[str, Any] = Field(default_factory=dict)
    license_metadata: dict[str, Any] = Field(default_factory=lambda: {"status": "unknown"})
    lifecycle: ModelLifecycle = ModelLifecycle.CANDIDATE


class ModelUpdate(RegistryModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    local_metadata: dict[str, Any] | None = None
    interpretation_metadata: dict[str, Any] | None = None
    lifecycle: ModelLifecycle | None = None


class ModelResponse(ModelCreate):
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    deprecated_at: datetime | None = None
    revision_count: int = 0
    artifact_count: int = 0
    verification_status: str = "unverified"
    deployment_status: str = "not_deployed"


class RevisionCreate(RegistryModel):
    upstream_revision: str = Field(min_length=1, max_length=255)
    resolved_commit_sha: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    metadata_snapshot: dict[str, Any] = Field(default_factory=dict)


class RevisionResponse(RevisionCreate):
    id: uuid.UUID
    model_id: uuid.UUID
    discovered_at: datetime
    approved_at: datetime | None = None
    immutable_at: datetime
    deprecated_at: datetime | None = None
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ArtifactLocationCreate(RegistryModel):
    storage_root_id: uuid.UUID
    relative_path: str = Field(min_length=1)
    status: ArtifactStatus = ArtifactStatus.LOCAL

    @field_validator("relative_path")
    @classmethod
    def safe_relative_path(cls, value: str) -> str:
        normalized = value.replace("\\", "/")
        if normalized.startswith("/") or ".." in normalized.split("/"):
            raise ValueError("relative_path must remain within the storage root")
        return normalized


class ArtifactLocationResponse(ArtifactLocationCreate):
    id: uuid.UUID
    artifact_id: uuid.UUID | None = None
    derived_artifact_id: uuid.UUID | None = None
    size_bytes: int | None = None
    observed_sha256: str | None = None
    last_checked_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ArtifactCreate(RegistryModel):
    filename: str = Field(min_length=1, max_length=512)
    artifact_type: str = Field(min_length=1, max_length=64)
    serialization_format: str = Field(min_length=1, max_length=64)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)
    status: ArtifactStatus = ArtifactStatus.REMOTE
    security_status: str = "unverified"
    license_status: str = "unknown"
    locations: list[ArtifactLocationCreate] = Field(default_factory=list)


class ArtifactResponse(RegistryModel):
    id: uuid.UUID
    revision_id: uuid.UUID
    filename: str
    artifact_type: str
    serialization_format: str
    sha256: str
    size_bytes: int
    status: ArtifactStatus
    security_status: str
    license_status: str
    quarantined: bool
    verification_details: dict[str, Any]
    verified_at: datetime | None = None
    immutable_at: datetime | None = None
    deprecated_at: datetime | None = None
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    locations: list[ArtifactLocationResponse] = Field(default_factory=list)


class DerivedArtifactCreate(RegistryModel):
    revision_id: uuid.UUID
    source_artifact_ids: list[uuid.UUID] = Field(min_length=1)
    filename: str = Field(min_length=1, max_length=512)
    artifact_type: str = Field(min_length=1, max_length=64)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)
    transformation_type: str = Field(min_length=1, max_length=64)
    tool: str = Field(min_length=1, max_length=128)
    tool_version: str = Field(min_length=1, max_length=128)
    configuration: dict[str, Any] = Field(default_factory=dict)
    environment_snapshot: dict[str, Any] = Field(default_factory=dict)
    status: ArtifactStatus = ArtifactStatus.REMOTE
    locations: list[ArtifactLocationCreate] = Field(default_factory=list)


class DerivedSourceResponse(RegistryModel):
    artifact_id: uuid.UUID
    sha256: str
    ordinal: int


class DerivedArtifactResponse(RegistryModel):
    id: uuid.UUID
    revision_id: uuid.UUID
    filename: str
    artifact_type: str
    sha256: str
    size_bytes: int
    transformation_type: str
    tool: str
    tool_version: str
    configuration: dict[str, Any]
    environment_snapshot: dict[str, Any]
    status: ArtifactStatus
    immutable_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    sources: list[DerivedSourceResponse]
    locations: list[ArtifactLocationResponse]


class StorageRootCreate(RegistryModel):
    compute_node_id: uuid.UUID
    name: str = Field(min_length=1, max_length=128)
    purpose: str = Field(default="model_artifacts", min_length=1, max_length=64)
    path: str = Field(min_length=1)
    agent_path: str | None = Field(default=None, min_length=1)
    reserve_bytes: int = Field(default=0, ge=0)
    reserve_percent: int = Field(default=10, ge=0, le=100)


class StorageRootObservation(RegistryModel):
    writable: bool
    capacity_bytes: int | None = Field(default=None, ge=0)
    free_bytes: int | None = Field(default=None, ge=0)
    details: dict[str, Any] = Field(default_factory=dict)


class StorageRootUpdate(RegistryModel):
    agent_path: str = Field(min_length=1)


class StorageRootResponse(StorageRootCreate):
    id: uuid.UUID
    status: StorageRootStatus
    writable: bool
    capacity_bytes: int | None = None
    free_bytes: int | None = None
    capacity_observed_at: datetime | None = None
    validation_details: dict[str, Any]
    deprecated_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class CapacityDecision(RegistryModel):
    allowed: bool
    status: StorageRootStatus
    requested_bytes: int
    usable_bytes: int | None
    reason: str


class VerifyResponse(RegistryModel):
    artifact_id: uuid.UUID
    status: ArtifactStatus
    expected_sha256: str
    observed_sha256: str | None
    observed_size_bytes: int | None
    checked_at: datetime
    location_id: uuid.UUID


class DependencyReference(RegistryModel):
    resource_type: str
    resource_id: uuid.UUID
    relation: str


class DependencyConflict(RegistryModel):
    message: str
    dependencies: list[DependencyReference]
