from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CreativeWorkload = Literal[
    "image",
    "video",
    "chat",
    "speech_generation",
    "voice_clone",
    "music_generation",
    "sound_generation",
    "foley_generation",
    "transcription",
    "audio_enhancement",
    "lip_sync",
    "lora_training",
]
# Workloads that declare the whole accelerator: while one is granted (or uncertain), native
# serving must not admit any request on that accelerator, not even a "warm" model whose
# residency record may be stale after an out-of-band unload.
EXCLUSIVE_CREATIVE_WORKLOADS: frozenset[str] = frozenset({"lora_training"})
CreativeAllocationState = Literal["granted", "queued", "blocked", "uncertain", "released"]
CreativeRequiredAction = Literal["release_idle_comfy", "unload_configured_ollama"]


class ExternalAllocationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
    idempotency_key: str = Field(
        min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"
    )
    installation_id: str = Field(
        min_length=1, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"
    )
    workload: CreativeWorkload
    resource_ref: str = Field(
        min_length=1, max_length=255, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:@/-]*$"
    )
    provider_resource_id: str = Field(
        min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"
    )
    required_vram_bytes: int = Field(gt=0, le=256 * 1024**3)
    priority: Literal["production", "interactive", "background", "benchmark"] = "interactive"
    ttl_seconds: int = Field(default=600, ge=30, le=3600)
    use_measured_profile: bool = True


class ExternalAllocationResponse(BaseModel):
    allocation_id: uuid.UUID
    project_id: uuid.UUID
    request_id: str
    installation_id: str
    workload: CreativeWorkload
    resource_ref: str
    provider_resource_id: str
    required_vram_bytes: int
    priority: str
    state: CreativeAllocationState
    decision_code: str
    required_actions: list[CreativeRequiredAction]
    accelerator_id: uuid.UUID | None
    acquired_at: datetime | None
    heartbeat_at: datetime | None
    expires_at: datetime | None
    uncertain_at: datetime | None
    released_at: datetime | None
    heartbeat_interval_seconds: int = 30
    decision_evidence: dict[str, Any]
    queue_position: int | None = None


class ExternalCreativeDemand(BaseModel):
    queued: int = Field(ge=0)
    granted: int = Field(ge=0)


class ExternalAllocationAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=128)
    observed_peak_vram_bytes: int | None = Field(default=None, gt=0, le=256 * 1024**3)
    attestation: ExternalActionAttestation | None = None


class ExternalResourceApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: uuid.UUID
    resource_ref: str = Field(
        min_length=1, max_length=255, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:@/-]*$"
    )
    workload: CreativeWorkload
    provider_resource_id: str = Field(
        min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"
    )
    approved: bool = True
    configured_vram_bytes: int = Field(gt=0, le=256 * 1024**3)


class ExternalResourceResponse(ExternalResourceApproval):
    resource_id: uuid.UUID
    measured_peak_vram_bytes: int | None = None
    measurement_count: int = 0
    updated_at: datetime


class ExternalResourceList(BaseModel):
    items: list[ExternalResourceResponse]
    total: int


class ExternalActionAttestation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["release_idle_comfy", "unload_configured_ollama"]
    observed_before: int = Field(ge=0, le=256 * 1024**3)
    observed_after: int = Field(ge=0, le=256 * 1024**3)
    completed_at: datetime


class ExternalActionAttestationResponse(ExternalActionAttestation):
    attestation_id: uuid.UUID
    allocation_id: uuid.UUID
    validated: bool


class ExternalAllocationReconcile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["confirm_released", "keep_uncertain"]
    reason: str = Field(min_length=3, max_length=500)


class ExternalAllocationList(BaseModel):
    items: list[ExternalAllocationResponse]
    total: int


class ExternalProfileObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    allocation_id: uuid.UUID
    resource_ref: str = Field(min_length=1, max_length=255)
    provider_resource_id: str = Field(min_length=1, max_length=128)
    workload: CreativeWorkload
    observed_peak_vram_bytes: int = Field(gt=0, le=256 * 1024**3)
    reserved_vram_bytes: int = Field(gt=0, le=256 * 1024**3)
    duration_ms: int = Field(ge=0, le=7 * 24 * 3600 * 1000)
    outcome: Literal["succeeded", "failed", "cancelled", "uncertain"]
