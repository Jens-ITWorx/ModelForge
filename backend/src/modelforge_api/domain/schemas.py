import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from .contracts import (
    CapabilityCategory,
    CapabilityContractManifest,
    CapabilityStability,
    EvaluationType,
    ProjectBindingManifest,
    ResourceClass,
)
from .enums import (
    HealthStatus,
    ModelLifecycle,
    VerificationStatus,
)


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "modelforge-api"
    version: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ReadinessResponse(BaseModel):
    status: HealthStatus
    checks: dict[str, HealthStatus]
    version: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SystemMetadata(BaseModel):
    name: str
    version: str
    environment: str
    api_version: str = "v1"
    release_channel: str = "stable"
    production_inference_available: bool = False


class ReleaseCompatibility(BaseModel):
    """What this build will and will not talk to, stated rather than implied."""

    schema_revision: str
    supported_schema_revisions: list[str]
    agent_protocol_version: int
    supported_agent_protocol_versions: list[int]
    minimum_upgrade_source: str
    minimum_postgres_major: int


class ReleaseInfo(BaseModel):
    """Build identity for the running process.

    Deliberately free of anything sensitive: no paths, no configuration values, no credentials —
    only what an operator needs to answer "which build is this, and what does it support?".
    """

    name: str
    version: str
    release_channel: str
    source_commit: str | None = None
    built_at: str | None = None
    image_digest: str | None = None
    compatibility: ReleaseCompatibility


class ErrorDetail(BaseModel):
    code: str
    message: str
    correlation_id: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


class GPUInfo(BaseModel):
    index: int
    name: str
    uuid: str | None = None
    memory_total_mb: int | None = None
    memory_used_mb: int | None = None
    utilization_gpu_percent: int | None = None
    utilization_memory_percent: int | None = None
    temperature_c: int | None = None
    power_draw_w: float | None = None
    telemetry_available: bool = True
    error: str | None = None


class CapabilityContractResponse(BaseModel):
    key: str
    version: int
    description: str
    contract: CapabilityContractManifest
    stable_deployment: dict[str, Any] | None = None


class CapabilityEstateResponse(BaseModel):
    capability: str
    version: int
    category: CapabilityCategory
    purpose: str
    declared_stability: CapabilityStability
    operational_state: str
    current_deployment_id: uuid.UUID | None = None
    model: str | None = None
    revision: str | None = None
    runtime: str | None = None
    node: str | None = None
    resource_class: ResourceClass
    measured_required_vram_bytes: int | None = None
    consumers: list[str]
    privacy_class: str
    evaluation_type: EvaluationType
    evaluation_state: str


class InstallationDependencyResponse(BaseModel):
    capability: str
    version: int
    deployment_id: uuid.UUID
    channel: str
    production: bool
    project_consumers: list[str]
    active_project_consumers: list[str]
    project_fit_evidence_ids: list[uuid.UUID]
    evaluation_run_ids: list[uuid.UUID]
    last_used_at: datetime | None


class ModelInstallationRationaleResponse(BaseModel):
    model_id: uuid.UUID
    display_name: str
    upstream_source: str
    installed: bool
    installed_bytes: int
    dependencies: list[InstallationDependencyResponse]
    can_delete: bool
    deletion_blockers: list[str]


class CandidateSummary(BaseModel):
    id: str
    display_name: str
    source: str
    intended_capabilities: list[str]
    proposed_role: str
    preferred_runtime: str | None = None
    lifecycle: ModelLifecycle = ModelLifecycle.CANDIDATE
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    deployment_status: str = "not_deployed"


class ProjectBindingResponse(BaseModel):
    capability: str
    contract_version: int
    binding: ProjectBindingManifest


class ProjectResponse(BaseModel):
    id: str
    name: str
    description: str
    bindings: list[ProjectBindingResponse]
    notes: list[str] = Field(default_factory=list)
