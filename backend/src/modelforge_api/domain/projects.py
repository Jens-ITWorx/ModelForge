from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from modelforge_api.domain.serving import ServiceClientResponse


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    key: str = Field(pattern=r"^[a-z][a-z0-9-]{0,127}$")
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=2000)
    owner: str = Field(min_length=1, max_length=128)
    environment: Literal["lab", "shadow", "evaluation", "production"] = "lab"
    labels: list[str] = Field(default_factory=list, max_length=20)


class ProjectConnectivityResponse(BaseModel):
    client_id: uuid.UUID
    project_key: str | None
    capability: str
    connected: Literal[True] = True
    correlation_id: str


class ProjectRequirementCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capability: str = Field(pattern=r"^[a-z][a-z0-9.]*(?:@[1-9][0-9]*)$", max_length=128)
    migration_support: Literal["none", "reindex", "schema"] = "none"
    priority: Literal["interactive", "background", "benchmark"] = "interactive"


class ProjectServingModelResponse(BaseModel):
    """Exact model identity resolved from the stable deployment used by a project requirement."""

    deployment_id: uuid.UUID
    artifact_set_id: uuid.UUID
    model_id: uuid.UUID
    model_key: str
    display_name: str
    upstream_source: str
    revision_id: uuid.UUID
    upstream_revision: str
    resolved_commit_sha: str
    runtime_profile_id: uuid.UUID
    compute_node_id: uuid.UUID
    channel: str
    production: bool
    artifact_availability: str


class ProjectRequirementResponse(BaseModel):
    id: uuid.UUID
    capability: str
    channel: str
    priority: str
    migration_support: str
    deprecated: bool
    deployment_id: uuid.UUID | None
    deployment_health: str
    serving_model: ProjectServingModelResponse | None = None
    credential_ready: bool
    connectivity_checked_at: datetime | None
    capability_checked_at: datetime | None
    capability_check_request_id: str | None
    state: str
    blockers: list[str]


class ProjectWorkspaceResponse(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    description: str
    active: bool
    owner: str | None
    environment: str | None
    labels: list[str]
    source: Literal["operator", "manifest"]
    production_eligible: bool | None
    state: str
    requirements: list[ProjectRequirementResponse]
    clients: list[ServiceClientResponse]
