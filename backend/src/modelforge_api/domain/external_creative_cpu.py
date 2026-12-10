from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CpuEnvironment = Literal["production", "lab"]
CpuWorkload = Literal["audio_enhancement"]
CpuTool = Literal["ffmpeg", "soxr", "deepfilternet"]
CpuRuntime = Literal["native", "python-pytorch"]
CpuAllocationState = Literal["granted", "queued", "blocked", "uncertain", "released"]
CpuPriority = Literal["production", "interactive", "background", "benchmark"]
CpuCompletionOutcome = Literal["succeeded", "failed", "cancelled", "uncertain"]

_IDENTIFIER = r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"
_RESOURCE_REF = r"^[A-Za-z0-9][A-Za-z0-9._:@/-]*$"
_SHA256 = r"^[a-fA-F0-9]{64}$"
MAX_CPU_MILLICORES = 1_048_576_000
MAX_RAM_BYTES = 16 * 1024**4


class ExternalCpuPoolApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    compute_node_id: uuid.UUID
    environment: CpuEnvironment
    approved: bool = True
    allocatable_cpu_millicores: int = Field(gt=0, le=MAX_CPU_MILLICORES)
    allocatable_ram_bytes: int = Field(gt=0, le=MAX_RAM_BYTES)
    max_ttl_seconds: int = Field(default=600, ge=30, le=3600)


class ExternalCpuPoolResponse(ExternalCpuPoolApproval):
    pool_id: uuid.UUID
    updated_at: datetime


class ExternalCpuResourceApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    project_id: uuid.UUID
    pool_id: uuid.UUID
    resource_ref: str = Field(min_length=1, max_length=255, pattern=_RESOURCE_REF)
    workload: CpuWorkload
    provider_resource_id: str = Field(min_length=1, max_length=128, pattern=_IDENTIFIER)
    approved: bool = True


class ExternalCpuResourceResponse(ExternalCpuResourceApproval):
    resource_id: uuid.UUID
    updated_at: datetime


class ExternalCpuAllocationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: str = Field(min_length=1, max_length=128, pattern=_IDENTIFIER)
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=_IDENTIFIER)
    installation_id: str = Field(min_length=1, max_length=120, pattern=_IDENTIFIER)
    provider_execution_id: str = Field(min_length=1, max_length=128, pattern=_IDENTIFIER)
    workload: CpuWorkload
    resource_ref: str = Field(min_length=1, max_length=255, pattern=_RESOURCE_REF)
    provider_resource_id: str = Field(min_length=1, max_length=128, pattern=_IDENTIFIER)
    requested_cpu_millicores: int = Field(gt=0, le=MAX_CPU_MILLICORES)
    requested_ram_bytes: int = Field(gt=0, le=MAX_RAM_BYTES)
    priority: CpuPriority = "interactive"
    ttl_seconds: int = Field(default=600, ge=30, le=3600)


class ExternalCpuAllocationResponse(BaseModel):
    allocation_id: uuid.UUID
    project_id: uuid.UUID
    pool_id: uuid.UUID
    resource_id: uuid.UUID
    compute_node_id: uuid.UUID
    request_id: str
    idempotency_key: str
    installation_id: str
    provider_execution_id: str
    workload: CpuWorkload
    resource_ref: str
    provider_resource_id: str
    requested_cpu_millicores: int
    requested_ram_bytes: int
    priority: CpuPriority
    ttl_seconds: int
    state: CpuAllocationState
    decision_code: str
    decision_evidence: dict[str, Any]
    acquired_at: datetime | None
    heartbeat_at: datetime | None
    expires_at: datetime | None
    uncertain_at: datetime | None
    released_at: datetime | None
    heartbeat_interval_seconds: int = 30
    queue_position: int | None = None


class ExternalCpuAllocationAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: str = Field(min_length=1, max_length=128, pattern=_IDENTIFIER)


class ExternalCpuCompletionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: str = Field(min_length=1, max_length=128, pattern=_IDENTIFIER)
    provider_execution_id: str = Field(min_length=1, max_length=128, pattern=_IDENTIFIER)
    tool: CpuTool
    tool_version: str = Field(min_length=1, max_length=128)
    runtime: CpuRuntime = "native"
    python_version: str | None = Field(default=None, min_length=1, max_length=64)
    pytorch_version: str | None = Field(default=None, min_length=1, max_length=64)
    execution_device: Literal["cpu"] | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=128, pattern=_IDENTIFIER)
    model_revision: str | None = Field(
        default=None, min_length=1, max_length=128, pattern=_IDENTIFIER
    )
    model_artifact_sha256: str | None = Field(default=None, pattern=_SHA256)
    command_sha256: str = Field(pattern=_SHA256)
    started_at: datetime
    completed_at: datetime
    outcome: CpuCompletionOutcome
    exit_code: int = Field(ge=-255, le=255)
    input_sha256: str = Field(pattern=_SHA256)
    output_sha256: str | None = Field(default=None, pattern=_SHA256)
    observed_peak_ram_bytes: int = Field(gt=0, le=MAX_RAM_BYTES)

    @model_validator(mode="after")
    def validate_evidence(self) -> ExternalCpuCompletionCreate:
        if self.completed_at < self.started_at:
            raise ValueError("completed_at must not precede started_at")
        if self.outcome == "succeeded" and (self.exit_code != 0 or self.output_sha256 is None):
            raise ValueError("successful completion requires exit code zero and an output digest")
        model_fields = (
            self.python_version,
            self.pytorch_version,
            self.execution_device,
            self.model_id,
            self.model_revision,
            self.model_artifact_sha256,
        )
        if self.tool == "deepfilternet":
            if (
                self.runtime != "python-pytorch"
                or self.python_version is None
                or self.pytorch_version is None
                or self.execution_device != "cpu"
                or self.model_id != "deepfilternet3"
                or self.model_revision is None
                or self.model_artifact_sha256 is None
            ):
                raise ValueError(
                    "DeepFilterNet completion requires exact Python, PyTorch and model identity"
                )
            for version in (self.tool_version, self.python_version, self.pytorch_version):
                if not re.fullmatch(r"\d+\.\d+\.\d+[A-Za-z0-9.+_-]*", version):
                    raise ValueError("DeepFilterNet runtime versions must be concrete versions")
            if not re.fullmatch(r"[a-f0-9]{40}", self.model_revision):
                raise ValueError("DeepFilterNet model revision must be a resolved commit SHA")
        elif self.runtime != "native" or any(value is not None for value in model_fields):
            raise ValueError("native completion must not claim Python or model identity")
        return self


class ExternalCpuCompletionResponse(ExternalCpuCompletionCreate):
    completion_id: uuid.UUID
    allocation_id: uuid.UUID
    evidence_sha256: str
    created_at: datetime


class ExternalCpuAllocationReconcile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["confirm_released", "keep_uncertain"]
    reason: str = Field(min_length=3, max_length=500)


class ExternalCpuPoolList(BaseModel):
    items: list[ExternalCpuPoolResponse]
    total: int


class ExternalCpuResourceList(BaseModel):
    items: list[ExternalCpuResourceResponse]
    total: int


class ExternalCpuAllocationList(BaseModel):
    items: list[ExternalCpuAllocationResponse]
    total: int
