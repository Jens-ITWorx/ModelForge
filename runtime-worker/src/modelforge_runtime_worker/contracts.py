from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WireModel(BaseModel):
    """Versioned runtime-worker wire contract; never accepts server-supplied commands."""

    model_config = ConfigDict(extra="forbid")


class AgentRuntimeProbeLease(WireModel):
    probe_id: uuid.UUID
    lease_token: str = Field(min_length=32, max_length=512)
    lease_expires_at: datetime
    artifact_set_id: uuid.UUID
    revision_sha: str = Field(pattern=r"^[a-f0-9]{40,64}$")
    artifact_root: str
    artifact_relative_path: str
    expected_manifest: dict[str, Any]
    runtime_profile: dict[str, Any]
    runtime_environment: dict[str, Any]
    probe_input: Literal["ModelForge runtime compatibility probe"]


class AgentRuntimeProbeProgress(WireModel):
    lease_token: str = Field(min_length=32, max_length=512)
    status: Literal["preparing", "loading", "healthchecking", "ready", "unloading"]
    details: dict[str, Any] = Field(default_factory=dict)


class AgentRuntimeProbeComplete(WireModel):
    lease_token: str = Field(min_length=32, max_length=512)
    load_result: dict[str, Any]
    health_result: dict[str, Any]
    inference_result: dict[str, Any]
    unload_result: dict[str, Any]
    measured_resources: dict[str, Any]
    runtime_facts: dict[str, Any]
    environment_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


class AgentRuntimeProbeFailure(WireModel):
    lease_token: str = Field(min_length=32, max_length=512)
    failure_code: str = Field(min_length=1, max_length=64)
    failure_message: str = Field(min_length=1, max_length=2000)
    details: dict[str, Any] = Field(default_factory=dict)


class AgentServingJobLease(WireModel):
    job_id: uuid.UUID
    lease_token: str = Field(min_length=32, max_length=512)
    lease_expires_at: datetime
    operation: Literal["load", "invoke", "health", "drain", "unload"]
    deployment_id: uuid.UUID
    artifact_set_id: uuid.UUID
    revision_sha: str = Field(pattern=r"^[a-f0-9]{40,64}$")
    artifact_root: str
    artifact_relative_path: str
    expected_manifest: dict[str, Any]
    runtime_profile: dict[str, Any]
    runtime_environment: dict[str, Any]
    # Any contract key: chat capabilities come from the API's contract catalog, so the worker does
    # not hard-code them. The serving engine still refuses keys it has no execution path for.
    capability: str = Field(
        default="rag.embedding",
        min_length=3,
        max_length=128,
        pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$",
    )
    embedding_space_id: uuid.UUID | None = None
    expected_dimension: int | None = Field(default=None, ge=32, le=8192)
    normalize: Literal[True] | None = True
    input: list[str] | None = None
    input_type: Literal["raw", "query", "document"] = "raw"
    rerank_query: str | None = None
    rerank_documents: list[dict[str, str]] | None = None
    top_n: int | None = Field(default=None, ge=1, le=10)
    modality_payload: dict[str, Any] | None = None
    request_id: uuid.UUID | None = None
    lab_run_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def validate_capability_payload(self) -> AgentServingJobLease:
        if self.operation != "invoke":
            return self
        if self.capability == "rag.embedding":
            if (
                self.embedding_space_id is None
                or self.expected_dimension is None
                or self.input is None
            ):
                raise ValueError("embedding invoke requires embedding identity and input")
        elif self.capability == "rag.reranking" and (
            self.rerank_query is None or self.rerank_documents is None or self.top_n is None
        ):
            raise ValueError("reranking invoke requires query, documents and top_n")
        elif self.capability not in {"rag.embedding", "rag.reranking"} and (
            self.modality_payload is None or self.input is not None or self.rerank_query is not None
        ):
            raise ValueError("modality invoke requires a typed modality payload")
        return self


class AgentServingJobComplete(WireModel):
    lease_token: str = Field(min_length=32, max_length=512)
    worker_instance_id: str = Field(min_length=1, max_length=255)
    state: str
    result: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    health: dict[str, Any] = Field(default_factory=dict)
    runtime_facts: dict[str, Any] = Field(default_factory=dict)


class AgentServingJobFailure(WireModel):
    lease_token: str = Field(min_length=32, max_length=512)
    worker_instance_id: str = Field(min_length=1, max_length=255)
    failure_code: str = Field(min_length=1, max_length=64)
    failure_message: str = Field(min_length=1, max_length=2000)
    state: str = "failed"
    details: dict[str, Any] = Field(default_factory=dict)


class AgentResidentState(WireModel):
    deployment_id: uuid.UUID
    artifact_set_id: uuid.UUID
    runtime_profile_id: uuid.UUID
    runtime_environment_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    revision_sha: str = Field(pattern=r"^[a-f0-9]{40,64}$")
    state: Literal["loading", "warm", "busy", "draining", "unloading", "failed"]
    load_count: int = Field(ge=1)
    resident_vram_bytes: int = Field(ge=0)
    health: dict[str, Any] = Field(default_factory=dict)


class AgentServingStateReport(WireModel):
    worker_instance_id: str = Field(min_length=1, max_length=255)
    deployment_id: uuid.UUID | None
    state: Literal["cold", "loading", "warm", "busy", "draining", "unloading", "failed"]
    load_count: int = Field(ge=0)
    health: dict[str, Any] = Field(default_factory=dict)
    observed_at: datetime
    generation: int = Field(default=1, ge=1)
    residencies: list[AgentResidentState] = Field(default_factory=list, max_length=32)
