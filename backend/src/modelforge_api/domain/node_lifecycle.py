from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class NodeLifecycleModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NodeLifecyclePreviewRequest(NodeLifecycleModel):
    target_enabled: bool


class NodeLifecycleChange(NodeLifecycleModel):
    target_enabled: bool
    expected_generation: int = Field(ge=1)
    dependency_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    operator: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=10, max_length=2000)
    confirmation: str = Field(min_length=1, max_length=255)


class NodeLifecycleBlocker(NodeLifecycleModel):
    code: str
    message: str
    record_type: str
    count: int = Field(ge=1)
    resource_ids: list[str] = Field(default_factory=list)


class NodeLifecyclePreview(NodeLifecycleModel):
    node_id: uuid.UUID
    persisted_identity: str
    hostname: str
    display_name: str
    current_enabled: bool
    current_liveness: str
    target_enabled: bool
    node_generation: int = Field(ge=1)
    dependency_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    can_apply: bool
    blockers: list[NodeLifecycleBlocker]
    agent_evidence_after_enable: Literal["unchanged", "awaiting_fresh_authenticated_heartbeat"]


class NodeLifecycleResult(NodeLifecycleModel):
    node_id: uuid.UUID
    enabled: bool
    generation: int = Field(ge=1)
    liveness: Literal["offline", "disabled"]
    agent_evidence_state: Literal["unchanged", "awaiting_fresh_authenticated_heartbeat"]
