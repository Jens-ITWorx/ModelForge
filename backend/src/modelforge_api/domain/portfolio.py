"""Typed, secret-free contracts for repository inventory reconciliation."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


RepositoryClassification = Literal[
    "local_model",
    "hosted_model",
    "gateway",
    "mixed",
    "model_management",
    "runtime_observer",
    "non_ai",
    "unknown",
]
PROJECT_LINK_CLASSIFICATIONS = frozenset({"local_model", "gateway", "mixed"})


class PortfolioCodeEvidence(StrictModel):
    """A bounded source-code signal; source text and arbitrary notes are never accepted."""

    path: str = Field(min_length=1, max_length=512)
    signal: Literal[
        "provider_dependency",
        "inference_callsite",
        "model_configuration",
        "capability_client",
        "runtime_declaration",
        "model_management",
        "runtime_observer",
    ]
    capabilities: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("path")
    @classmethod
    def validate_repository_relative_path(cls, value: str) -> str:
        if (
            value.startswith(("/", "\\"))
            or "\\" in value
            or ":" in value
            or any(ord(character) < 32 for character in value)
            or any(part in {"", ".", ".."} for part in value.split("/"))
        ):
            raise ValueError("path must be a normalized repository-relative file path")
        return value

    @field_validator("capabilities")
    @classmethod
    def validate_capabilities(cls, values: list[str]) -> list[str]:
        pattern = re.compile(r"^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+(?:@[1-9][0-9]*)?$")
        if any(not pattern.fullmatch(value) for value in values):
            raise ValueError("capabilities must be safe capability identifiers")
        if len(values) != len(set(values)):
            raise ValueError("capabilities must be unique")
        return values


class PortfolioRuntimeEvidence(StrictModel):
    """A runtime observation separate from source-code classification."""

    component: str = Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")
    state: Literal["running", "stopped", "unknown"]
    observed_at: datetime
    observation_source: Literal["container_inventory", "health_probe"]
    git_revision: str | None = Field(default=None, pattern=r"^(?:[0-9a-f]{7,40})$")
    image_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")

    @field_validator("observed_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("runtime observation time must include a timezone")
        return value.astimezone(UTC)


class PortfolioRepositoryInput(StrictModel):
    external_repository_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._:-]{0,127}$")
    project_key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,127}$")
    slug: str = Field(min_length=3, max_length=255)
    default_branch: str = Field(min_length=1, max_length=255)
    head_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    classification: RepositoryClassification
    accept_head_update: bool = False
    code_evidence: list[PortfolioCodeEvidence] = Field(default_factory=list, max_length=128)
    runtime_evidence: list[PortfolioRuntimeEvidence] = Field(default_factory=list, max_length=64)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", value):
            raise ValueError("slug must be an owner/repository identifier, not a URL")
        return value

    @field_validator("default_branch")
    @classmethod
    def validate_branch(cls, value: str) -> str:
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,254}", value)
            or ".." in value
            or "//" in value
            or value.endswith(("/", ".", ".lock"))
        ):
            raise ValueError("default branch must be a safe Git branch name")
        return value

    @model_validator(mode="after")
    def validate_runtime_components(self) -> PortfolioRepositoryInput:
        if self.classification in PROJECT_LINK_CLASSIFICATIONS and self.project_key is None:
            raise ValueError("project_key is required for a local model consumer or provider")
        components = [item.component for item in self.runtime_evidence]
        if len(components) != len(set(components)):
            raise ValueError("runtime components must be unique within a repository observation")
        return self


class PortfolioReconcileRequest(StrictModel):
    source_system: Literal["gitea"] = "gitea"
    snapshot_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
    observed_at: datetime
    complete: bool = False
    repositories: list[PortfolioRepositoryInput] = Field(max_length=256)

    @field_validator("observed_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("snapshot observation time must include a timezone")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_repository_identity_uniqueness(self) -> PortfolioReconcileRequest:
        if not self.repositories and not self.complete:
            raise ValueError("an empty inventory is valid only as an explicit complete snapshot")
        identities = [item.external_repository_id for item in self.repositories]
        if len(identities) != len(set(identities)):
            raise ValueError("a snapshot may contain each external repository only once")
        return self


class PortfolioRepositoryView(StrictModel):
    id: str
    project_key: str | None
    project_name: str | None
    project_id: str | None
    source_system: str
    external_repository_id: str
    slug: str
    default_branch: str
    head_sha: str
    classification: RepositoryClassification
    code_evidence: list[PortfolioCodeEvidence]
    runtime_evidence: list[PortfolioRuntimeEvidence]
    observed_at: datetime
    snapshot_id: str
    snapshot_digest: str
    pending_head_sha: str | None
    pending_default_branch: str | None
    pending_project_key: str | None
    pending_classification: RepositoryClassification | None
    pending_code_evidence: list[PortfolioCodeEvidence]
    pending_observed_at: datetime | None
    pending_snapshot_id: str | None
    pending_snapshot_digest: str | None
    last_seen_at: datetime
    stale_at: datetime | None


class PortfolioInventoryResponse(StrictModel):
    repositories: list[PortfolioRepositoryView]


class PortfolioReconcileResponse(StrictModel):
    source_system: str
    snapshot_id: str
    snapshot_digest: str
    observed_at: datetime
    complete: bool
    replayed: bool = False
    stale_snapshot: bool = False
    projects_created: int = 0
    repositories_created: int = 0
    repositories_updated: int = 0
    stale_observations: int = 0
    repositories_marked_stale: int = 0
    runtime_observations_updated: int = 0
    head_changes_review_required: int = 0
    head_changes_accepted: int = 0
