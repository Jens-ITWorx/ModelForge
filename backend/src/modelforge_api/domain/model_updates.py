from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class UpdateModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class ModelWatchCreate(UpdateModel):
    model_id: UUID
    baseline_revision_id: UUID
    upstream_ref: str = Field(default="main", min_length=1, max_length=255, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")


class ModelWatchResponse(UpdateModel):
    id: UUID
    model_id: UUID
    baseline_revision_id: UUID
    baseline_commit_sha: str
    upstream_ref: str
    last_checked_at: datetime | None
    last_error_code: str | None
    enabled: bool
    version: int


class ModelWatchUpdate(UpdateModel):
    expected_version: int = Field(ge=1)
    expected_baseline_revision_id: UUID
    baseline_revision_id: UUID
    enabled: bool
    reason: str = Field(min_length=1, max_length=500, pattern=r"\S")


class ModelUpdateMonitorResponse(UpdateModel):
    enabled: bool
    check_interval_seconds: int


class ModelUpdateNoticeResponse(UpdateModel):
    id: UUID
    watch_id: UUID
    model_id: UUID
    baseline_commit_sha: str
    candidate_revision_id: UUID
    candidate_commit_sha: str
    status: Literal["new", "dismissed"]
    discovered_at: datetime
