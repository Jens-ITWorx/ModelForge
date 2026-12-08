from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from modelforge_api.domain.enums import Availability
from modelforge_api.domain.hardware import (
    AcceleratorInventory,
    AcceleratorTelemetry,
    HostInventory,
    ObservedValue,
    StorageObservation,
)

AGENT_PROTOCOL_VERSION = 1
AGENT_PROTOCOL_CAPABILITIES = [
    "hardware.inventory",
    "hardware.telemetry",
    "artifact.acquire.v1",
    "runtime.probe.v1",
    "runtime.health.v1",
    "runtime.unload.v1",
    "deployment.load.v1",
    "deployment.invoke.v1",
    "deployment.health.v1",
    "deployment.drain.v1",
    "deployment.unload.v1",
]


class AgentProtocolModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentMetadata(AgentProtocolModel):
    agent_version: str
    protocol_version: int
    supported_capabilities: list[str] = Field(default_factory=list)
    started_at: datetime


class EnrollmentRequest(AgentProtocolModel):
    enrollment_token: str = Field(min_length=32, max_length=512)
    identity_key: str = Field(min_length=1, max_length=128)
    identity_source: str = Field(min_length=1, max_length=32)
    hostname: str = Field(min_length=1, max_length=255)
    display_name: str = Field(min_length=1, max_length=255)
    metadata: AgentMetadata


class EnrollmentResponse(AgentProtocolModel):
    node_id: str
    credential_id: str
    node_credential: str
    protocol_version: int = AGENT_PROTOCOL_VERSION


class NodeCredentialCreated(AgentProtocolModel):
    node_id: str
    credential_id: str
    node_credential: str


class HeartbeatRequest(AgentProtocolModel):
    identity_key: str
    metadata: AgentMetadata
    observed_at: datetime
    last_error: str | None = Field(default=None, max_length=1000)


class InventoryNvidiaPayload(AgentProtocolModel):
    availability: Availability
    reason: str | None = None
    inventory: list[AcceleratorInventory] = Field(default_factory=list)


class InventoryReport(AgentProtocolModel):
    identity_key: str
    protocol_version: int
    sequence: int = Field(ge=1, le=9_223_372_036_854_775_807)
    observed_at: datetime
    host: HostInventory
    nvidia: InventoryNvidiaPayload


class TelemetryReport(AgentProtocolModel):
    identity_key: str
    protocol_version: int
    sequence: int = Field(ge=1, le=9_223_372_036_854_775_807)
    observed_at: datetime
    available_ram_bytes: ObservedValue[int]
    storage: list[StorageObservation] = Field(default_factory=list)
    accelerators: list[AcceleratorTelemetry] = Field(default_factory=list)


class ObservationAck(AgentProtocolModel):
    accepted: bool
    reason: str | None = None
    received_at: datetime


class EnrollmentTokenCreate(AgentProtocolModel):
    expires_in_seconds: int = Field(default=900, ge=60, le=86400)
    display_name: str | None = Field(default=None, max_length=255)
    role: str | None = Field(default=None, max_length=64)
    labels: dict[str, str | bool] = Field(default_factory=dict)
    production_eligible: bool = False
    lab_eligible: bool = True
    benchmark_eligible: bool = False


class EnrollmentTokenCreated(AgentProtocolModel):
    id: str
    enrollment_token: str
    expires_at: datetime
    setup_environment: dict[str, str]


class EnrollmentTokenSummary(AgentProtocolModel):
    id: str
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None
    revoked_at: datetime | None
    enrolled_node_id: str | None = None


class NodeManagementUpdate(AgentProtocolModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    role: str | None = Field(default=None, max_length=64)
    labels: dict[str, str | bool] | None = None
    enabled: bool | None = None
    production_eligible: bool | None = None
    lab_eligible: bool | None = None
    benchmark_eligible: bool | None = None
