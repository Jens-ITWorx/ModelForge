from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class NodeDecommissionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DecommissionBlocker(NodeDecommissionModel):
    code: str
    message: str
    record_type: str
    count: int = Field(ge=1)
    resource_ids: list[str] = Field(default_factory=list)


class DecommissionRecordCount(NodeDecommissionModel):
    record_type: str
    count: int = Field(ge=0)
    action: str


class NodeDecommissionPreview(NodeDecommissionModel):
    node_id: uuid.UUID
    persisted_identity: str
    hostname: str
    display_name: str
    current_state: dict[str, object]
    node_generation: int = Field(ge=1)
    dependency_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    safe: bool
    blockers: list[DecommissionBlocker]
    cleanup: list[DecommissionRecordCount]
    preserved: list[DecommissionRecordCount]
    dependent_records: list[DecommissionRecordCount]


class NodeDecommissionExecute(NodeDecommissionModel):
    expected_generation: int = Field(ge=1)
    preview_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(min_length=8, max_length=128)
    operator: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=10, max_length=2000)
    confirmation: str = Field(min_length=1, max_length=255)


class NodeDecommissionResult(NodeDecommissionModel):
    operation_id: uuid.UUID
    node_id: uuid.UUID
    persisted_identity: str
    status: str
    decommissioned_at: datetime
    cleanup_summary: dict[str, int]
    previous_state: dict[str, object]
    credential_revocations: int = Field(ge=0)
    idempotent_replay: bool = False
