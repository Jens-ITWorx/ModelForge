from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from modelforge_api.domain.enums import (
    AgentHealth,
    Availability,
    HardwareStatus,
    InventorySource,
    NodeLiveness,
    ObservationSource,
)


class HardwareModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ObservedValue[T](HardwareModel):
    value: T | None = None
    availability: Availability
    reason: str | None = None

    @model_validator(mode="after")
    def value_matches_availability(self) -> ObservedValue[T]:
        if self.availability is Availability.KNOWN and self.value is None:
            raise ValueError("known observations require a value")
        if self.availability is not Availability.KNOWN and self.value is not None:
            raise ValueError("non-known observations cannot carry a value")
        return self

    @classmethod
    def known(cls, value: T) -> ObservedValue[T]:
        return cls(value=value, availability=Availability.KNOWN)

    @classmethod
    def absent(cls, availability: Availability, reason: str | None = None) -> ObservedValue[T]:
        return cls(availability=availability, reason=reason)


class StorageObservation(HardwareModel):
    purpose: str
    path: str
    total_bytes: ObservedValue[int]
    used_bytes: ObservedValue[int]
    free_bytes: ObservedValue[int]


class HostInventory(HardwareModel):
    identity_key: str
    identity_source: str
    hostname: str
    display_name: str
    os_name: str
    os_version: ObservedValue[str]
    architecture: str
    kernel_version: ObservedValue[str]
    cpu_model: ObservedValue[str]
    logical_cpu_count: ObservedValue[int]
    physical_core_count: ObservedValue[int]
    total_ram_bytes: ObservedValue[int]
    available_ram_bytes: ObservedValue[int]
    agent_version: str
    inventory_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    storage: list[StorageObservation] = Field(default_factory=list)
    metadata: dict[str, str] = Field(default_factory=dict)


class AcceleratorInventory(HardwareModel):
    device_index: int
    device_uuid: str
    pci_bus_id: ObservedValue[str]
    name: str
    vendor: str = "NVIDIA"
    architecture: ObservedValue[str]
    compute_capability_major: ObservedValue[int]
    compute_capability_minor: ObservedValue[int]
    total_vram_bytes: ObservedValue[int]
    driver_version: ObservedValue[str]
    cuda_driver_version: ObservedValue[str]
    mig_mode_current: ObservedValue[bool]
    inventory_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: InventorySource = InventorySource.NVIDIA_NVML


class AcceleratorTelemetry(HardwareModel):
    device_uuid: str
    observed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    used_vram_bytes: ObservedValue[int]
    free_vram_bytes: ObservedValue[int]
    gpu_utilization_percent: ObservedValue[int]
    memory_utilization_percent: ObservedValue[int]
    temperature_c: ObservedValue[int]
    power_draw_w: ObservedValue[float]
    power_limit_w: ObservedValue[float]
    graphics_clock_mhz: ObservedValue[int]
    memory_clock_mhz: ObservedValue[int]
    fan_speed_percent: ObservedValue[int]
    performance_state: ObservedValue[str]


class NvidiaCollection(HardwareModel):
    availability: Availability
    reason: str | None = None
    inventory: list[AcceleratorInventory] = Field(default_factory=list)
    telemetry: list[AcceleratorTelemetry] = Field(default_factory=list)
    observed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class HardwareSnapshot(HardwareModel):
    host: HostInventory
    nvidia: NvidiaCollection

    @property
    def fingerprint(self) -> str:
        facts = {
            "node_identity": self.host.identity_key,
            "os": self.host.os_name,
            "os_version": self.host.os_version.model_dump(mode="json"),
            "architecture": self.host.architecture,
            "kernel": self.host.kernel_version.model_dump(mode="json"),
            "accelerators": [
                {
                    "uuid": item.device_uuid,
                    "name": item.name,
                    "pci": item.pci_bus_id.model_dump(mode="json"),
                    "vram": item.total_vram_bytes.model_dump(mode="json"),
                    "compute_major": item.compute_capability_major.model_dump(mode="json"),
                    "compute_minor": item.compute_capability_minor.model_dump(mode="json"),
                    "driver": item.driver_version.model_dump(mode="json"),
                    "cuda_driver": item.cuda_driver_version.model_dump(mode="json"),
                }
                for item in sorted(self.nvidia.inventory, key=lambda value: value.device_uuid)
            ],
        }
        canonical = json.dumps(facts, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


class HostCollector(Protocol):
    def collect(self) -> HostInventory: ...


class AcceleratorCollector(Protocol):
    def collect(self) -> NvidiaCollection: ...


class HardwareOverview(HardwareModel):
    status: HardwareStatus
    inventory_state: HardwareStatus
    node_count: int
    accelerator_count: int
    last_inventory_at: datetime | None
    reason: str | None = None


class StorageState(HardwareModel):
    id: str
    purpose: str
    path: str
    total_bytes: ObservedValue[int]
    used_bytes: ObservedValue[int]
    free_bytes: ObservedValue[int]
    observed_at: datetime


class AcceleratorState(HardwareModel):
    id: str
    node_id: str
    status: HardwareStatus
    status_reason: str | None
    device_index: int
    device_uuid: str
    pci_bus_id: ObservedValue[str]
    name: str
    vendor: str
    architecture: ObservedValue[str]
    compute_capability_major: ObservedValue[int]
    compute_capability_minor: ObservedValue[int]
    total_vram_bytes: ObservedValue[int]
    driver_version: ObservedValue[str]
    cuda_driver_version: ObservedValue[str]
    mig_mode_current: ObservedValue[bool]
    first_seen_at: datetime
    last_seen_at: datetime | None
    inventory_at: datetime | None
    telemetry: AcceleratorTelemetry | None


class NodeState(HardwareModel):
    id: str
    identity_key: str
    identity_source: str
    hostname: str
    display_name: str
    status: HardwareStatus
    status_reason: str | None
    os_name: str | None
    os_version: ObservedValue[str]
    architecture: str | None
    kernel_version: ObservedValue[str]
    cpu_model: ObservedValue[str]
    logical_cpu_count: ObservedValue[int]
    physical_core_count: ObservedValue[int]
    total_ram_bytes: ObservedValue[int]
    available_ram_bytes: ObservedValue[int]
    agent_version: str | None
    first_seen_at: datetime
    last_seen_at: datetime | None
    inventory_at: datetime | None
    hardware_fingerprint: str | None
    enabled: bool = True
    liveness: NodeLiveness = NodeLiveness.OFFLINE
    agent_health: AgentHealth = AgentHealth.UNKNOWN
    observation_source: ObservationSource = ObservationSource.LOCAL_CONTROL_PLANE
    protocol_version: int | None = None
    supported_capabilities: list[str] = Field(default_factory=list)
    agent_started_at: datetime | None = None
    last_heartbeat_at: datetime | None = None
    last_inventory_received_at: datetime | None = None
    last_telemetry_received_at: datetime | None = None
    inventory_age_seconds: int | None = None
    telemetry_age_seconds: int | None = None
    last_connection_error: str | None = None
    role: str | None = None
    labels: dict[str, str | bool] = Field(default_factory=dict)
    production_eligible: bool = False
    lab_eligible: bool = True
    benchmark_eligible: bool = False
    generation: int = 1
    decommissioned_at: datetime | None = None
    decommission_reason: str | None = None
    decommissioned_by: str | None = None
    environment: str | None = None
    storage: list[StorageState]
    accelerators: list[AcceleratorState]


class HardwareState(HardwareModel):
    overview: HardwareOverview
    nodes: list[NodeState]
