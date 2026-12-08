from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from modelforge_api.domain.agent_protocol import AGENT_PROTOCOL_VERSION
from modelforge_api.domain.enums import (
    AgentHealth,
    Availability,
    HardwareStatus,
    InventoryRunStatus,
    NodeLiveness,
    ObservationSource,
)
from modelforge_api.domain.hardware import (
    AcceleratorCollector,
    AcceleratorState,
    AcceleratorTelemetry,
    HardwareOverview,
    HardwareSnapshot,
    HardwareState,
    HostCollector,
    NodeState,
    ObservedValue,
    StorageState,
)
from modelforge_api.persistence.hardware_repository import HardwareRepository
from modelforge_api.persistence.models import (
    Accelerator,
    AcceleratorTelemetryLatest,
    ComputeNode,
    HardwareInventoryRun,
    HostTelemetryLatest,
    StorageVolumeState,
)
from modelforge_api.services.audit import AuditWriter


class HardwareRefreshBusy(RuntimeError):
    pass


T = TypeVar("T")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class HardwareInventoryService:
    _refresh_lock = threading.Lock()

    def __init__(
        self,
        session: Session,
        host_collector: HostCollector,
        accelerator_collector: AcceleratorCollector,
        source: ObservationSource = ObservationSource.LOCAL_CONTROL_PLANE,
        received_at: datetime | None = None,
        observation_sequence: int | None = None,
    ) -> None:
        self.session = session
        self.repository = HardwareRepository(session)
        self.host_collector = host_collector
        self.accelerator_collector = accelerator_collector
        self.source = source
        self.received_at = received_at
        self.observation_sequence = observation_sequence

    def _audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str | None,
        details: dict[str, Any],
    ) -> None:
        AuditWriter(self.session, "system", "hardware-inventory").write(
            action, resource_type, resource_id, details
        )

    @staticmethod
    def _value(observation: ObservedValue[T]) -> T | None:
        return observation.value if observation.availability is Availability.KNOWN else None

    def refresh(self) -> HardwareState:
        if not self._refresh_lock.acquire(blocking=False):
            raise HardwareRefreshBusy("hardware refresh already in progress")
        started = datetime.now(UTC)
        received_at = self.received_at or datetime.now(UTC)
        run = HardwareInventoryRun(
            status=InventoryRunStatus.RUNNING,
            source=self.source,
            summary={},
            started_at=started,
            observation_sequence=self.observation_sequence,
            received_at=received_at,
        )
        self.repository.add(run)
        try:
            host = self.host_collector.collect()
            nvidia = self.accelerator_collector.collect()
            snapshot = HardwareSnapshot(host=host, nvidia=nvidia)
            node = self.repository.node_by_key(host.identity_key)
            created = node is None
            if node is None:
                node = ComputeNode(key=host.identity_key, hostname=host.hostname)
                self.repository.add(node)
            elif node.decommissioned_at is not None:
                raise RuntimeError(
                    "decommissioned compute-node identity requires explicit recovery enrollment"
                )
            previous_fingerprint = node.hardware_fingerprint
            node.hostname = host.hostname
            if created or not node.display_name:
                node.display_name = host.display_name
            node.identity_source = host.identity_source
            node.os_name = host.os_name
            node.os_version = self._value(host.os_version)
            node.architecture = host.architecture
            node.kernel_version = self._value(host.kernel_version)
            node.cpu_model = self._value(host.cpu_model)
            node.logical_cpu_count = self._value(host.logical_cpu_count)
            node.physical_core_count = self._value(host.physical_core_count)
            node.total_ram_bytes = self._value(host.total_ram_bytes)
            node.agent_version = host.agent_version
            node.status = HardwareStatus.ACTIVE
            node.status_reason = None
            node.hardware_fingerprint = snapshot.fingerprint
            node.inventory = host.model_dump(
                mode="json", exclude={"storage", "available_ram_bytes"}
            )
            node.last_seen_at = host.inventory_at
            node.inventory_at = host.inventory_at
            node.observation_source = self.source
            node.last_inventory_observed_at = host.inventory_at
            node.last_inventory_received_at = received_at
            node.inventory_sequence = self.observation_sequence or node.inventory_sequence
            if self.source is ObservationSource.LOCAL_CONTROL_PLANE:
                node.liveness_state = NodeLiveness.ONLINE
                node.last_heartbeat_at = received_at
            self.session.flush()
            if created:
                self._audit(
                    "NODE_DISCOVERED", "compute_node", str(node.id), {"hostname": node.hostname}
                )
            elif previous_fingerprint and previous_fingerprint != snapshot.fingerprint:
                self._audit(
                    "NODE_INVENTORY_CHANGED"
                    if self.source is ObservationSource.REMOTE_AGENT
                    else "HARDWARE_CHANGED",
                    "compute_node",
                    str(node.id),
                    {
                        "previous_fingerprint": previous_fingerprint,
                        "fingerprint": snapshot.fingerprint,
                    },
                )

            host_latest = self.repository.host_telemetry(node.id)
            if host_latest is None:
                host_latest = HostTelemetryLatest(
                    compute_node_id=node.id, observed_at=host.inventory_at
                )
                self.repository.add(host_latest)
            host_latest.available_ram_bytes = self._value(host.available_ram_bytes)
            host_latest.availability = {
                "available_ram_bytes": host.available_ram_bytes.model_dump(mode="json")
            }
            host_latest.observed_at = host.inventory_at
            host_latest.received_at = received_at

            for storage in host.storage:
                state = self.repository.storage_by_key(node.id, storage.purpose, storage.path)
                if state is None:
                    state = StorageVolumeState(
                        compute_node_id=node.id,
                        purpose=storage.purpose,
                        path=storage.path,
                        observed_at=host.inventory_at,
                    )
                    self.repository.add(state)
                state.total_bytes = self._value(storage.total_bytes)
                state.used_bytes = self._value(storage.used_bytes)
                state.free_bytes = self._value(storage.free_bytes)
                state.availability = {
                    key: getattr(storage, key).model_dump(mode="json")
                    for key in ("total_bytes", "used_bytes", "free_bytes")
                }
                state.observed_at = host.inventory_at
                state.received_at = received_at

            seen: set[str] = set()
            telemetry_by_uuid = {item.device_uuid: item for item in nvidia.telemetry}
            for observed in nvidia.inventory:
                seen.add(observed.device_uuid)
                accelerator = self.repository.accelerator_by_uuid(node.id, observed.device_uuid)
                new_accelerator = accelerator is None
                if accelerator is None:
                    accelerator = Accelerator(
                        compute_node_id=node.id,
                        device_index=observed.device_index,
                        device_uuid=observed.device_uuid,
                        name=observed.name,
                    )
                    self.repository.add(accelerator)
                accelerator.device_index = observed.device_index
                accelerator.pci_bus_id = self._value(observed.pci_bus_id)
                accelerator.name = observed.name
                accelerator.vendor = observed.vendor
                accelerator.architecture = self._value(observed.architecture)
                accelerator.compute_capability_major = self._value(
                    observed.compute_capability_major
                )
                accelerator.compute_capability_minor = self._value(
                    observed.compute_capability_minor
                )
                accelerator.total_vram_bytes = self._value(observed.total_vram_bytes)
                accelerator.memory_total_mb = (
                    round(accelerator.total_vram_bytes / 1024 / 1024)
                    if accelerator.total_vram_bytes is not None
                    else None
                )
                accelerator.driver_version = self._value(observed.driver_version)
                accelerator.cuda_version = self._value(observed.cuda_driver_version)
                accelerator.mig_mode_current = self._value(observed.mig_mode_current)
                accelerator.status = HardwareStatus.ACTIVE
                accelerator.status_reason = None
                accelerator.inventory_source = observed.source
                accelerator.last_seen_at = observed.inventory_at
                accelerator.inventory_at = observed.inventory_at
                accelerator.capabilities = observed.model_dump(mode="json")
                self.session.flush()
                if new_accelerator:
                    self._audit(
                        "ACCELERATOR_DISCOVERED",
                        "accelerator",
                        str(accelerator.id),
                        {"device_uuid": accelerator.device_uuid, "name": accelerator.name},
                    )
                telemetry = telemetry_by_uuid.get(observed.device_uuid)
                if telemetry:
                    latest = self.repository.accelerator_telemetry(accelerator.id)
                    if latest is None:
                        latest = AcceleratorTelemetryLatest(
                            accelerator_id=accelerator.id, observed_at=telemetry.observed_at
                        )
                        self.repository.add(latest)
                    for field in (
                        "used_vram_bytes",
                        "free_vram_bytes",
                        "gpu_utilization_percent",
                        "memory_utilization_percent",
                        "temperature_c",
                        "power_draw_w",
                        "power_limit_w",
                        "graphics_clock_mhz",
                        "memory_clock_mhz",
                        "fan_speed_percent",
                        "performance_state",
                    ):
                        setattr(latest, field, self._value(getattr(telemetry, field)))
                    latest.availability = {
                        field: getattr(telemetry, field).model_dump(mode="json")
                        for field in (
                            "used_vram_bytes",
                            "free_vram_bytes",
                            "gpu_utilization_percent",
                            "memory_utilization_percent",
                            "temperature_c",
                            "power_draw_w",
                            "power_limit_w",
                            "graphics_clock_mhz",
                            "memory_clock_mhz",
                            "fan_speed_percent",
                            "performance_state",
                        )
                    }
                    latest.observed_at = telemetry.observed_at
                    latest.received_at = received_at

            if nvidia.availability is Availability.KNOWN:
                for accelerator in self.repository.accelerators(node.id):
                    if (
                        accelerator.device_uuid not in seen
                        and accelerator.status != HardwareStatus.MISSING
                    ):
                        accelerator.status = HardwareStatus.MISSING
                        accelerator.status_reason = (
                            "not observed in latest successful NVML enumeration"
                        )
                        self._audit(
                            "ACCELERATOR_MISSING",
                            "accelerator",
                            str(accelerator.id),
                            {"device_uuid": accelerator.device_uuid},
                        )

            run.compute_node_id = node.id
            run.status = (
                InventoryRunStatus.SUCCEEDED
                if nvidia.availability is Availability.KNOWN
                else InventoryRunStatus.DEGRADED
            )
            run.fingerprint = snapshot.fingerprint
            run.summary = {
                "accelerator_count": len(nvidia.inventory),
                "nvidia_availability": nvidia.availability,
                "nvidia_reason": nvidia.reason,
            }
            run.completed_at = datetime.now(UTC)
            run.observed_at = host.inventory_at
            self.session.commit()
            return self.state()
        except Exception as exc:
            self.session.rollback()
            failed = HardwareInventoryRun(
                status=InventoryRunStatus.FAILED,
                source="local_collectors",
                summary={},
                error=f"{type(exc).__name__}: {exc}",
                started_at=started,
                completed_at=datetime.now(UTC),
                observation_sequence=self.observation_sequence,
                received_at=received_at,
            )
            self.session.add(failed)
            self.session.flush()
            self._audit(
                "INVENTORY_FAILED",
                "hardware_inventory_run",
                str(failed.id),
                {"error": failed.error},
            )
            self.session.commit()
            raise
        finally:
            self._refresh_lock.release()

    @staticmethod
    def _observed(
        payload: dict[str, Any],
        key: str,
        value: Any = None,
        default: Availability = Availability.UNKNOWN,
    ) -> ObservedValue[Any]:
        data = payload.get(key)
        if isinstance(data, dict) and "availability" in data:
            return ObservedValue.model_validate(data)
        return ObservedValue.known(value) if value is not None else ObservedValue.absent(default)

    def _accelerator_state(self, accelerator: Accelerator) -> AcceleratorState:
        facts = accelerator.capabilities or {}
        latest = self.repository.accelerator_telemetry(accelerator.id)
        telemetry = None
        if latest:
            telemetry = AcceleratorTelemetry(
                device_uuid=accelerator.device_uuid,
                observed_at=latest.observed_at,
                **{
                    field: self._observed(latest.availability, field, getattr(latest, field))
                    for field in (
                        "used_vram_bytes",
                        "free_vram_bytes",
                        "gpu_utilization_percent",
                        "memory_utilization_percent",
                        "temperature_c",
                        "power_draw_w",
                        "power_limit_w",
                        "graphics_clock_mhz",
                        "memory_clock_mhz",
                        "fan_speed_percent",
                        "performance_state",
                    )
                },
            )
        return AcceleratorState(
            id=str(accelerator.id),
            node_id=str(accelerator.compute_node_id),
            status=HardwareStatus(accelerator.status),
            status_reason=accelerator.status_reason,
            device_index=accelerator.device_index,
            device_uuid=accelerator.device_uuid,
            pci_bus_id=self._observed(facts, "pci_bus_id", accelerator.pci_bus_id),
            name=accelerator.name,
            vendor=accelerator.vendor,
            architecture=self._observed(facts, "architecture", accelerator.architecture),
            compute_capability_major=self._observed(
                facts, "compute_capability_major", accelerator.compute_capability_major
            ),
            compute_capability_minor=self._observed(
                facts, "compute_capability_minor", accelerator.compute_capability_minor
            ),
            total_vram_bytes=self._observed(
                facts, "total_vram_bytes", accelerator.total_vram_bytes
            ),
            driver_version=self._observed(facts, "driver_version", accelerator.driver_version),
            cuda_driver_version=self._observed(
                facts, "cuda_driver_version", accelerator.cuda_version
            ),
            mig_mode_current=self._observed(
                facts, "mig_mode_current", accelerator.mig_mode_current
            ),
            first_seen_at=accelerator.first_seen_at,
            last_seen_at=accelerator.last_seen_at,
            inventory_at=accelerator.inventory_at,
            telemetry=telemetry,
        )

    def state(self) -> HardwareState:
        nodes: list[NodeState] = []
        for node in self.repository.nodes():
            active_credential = self.repository.active_credential_for_node(node.id)
            facts = node.inventory or {}
            host_latest = self.repository.host_telemetry(node.id)
            available = self._observed(
                host_latest.availability if host_latest else {},
                "available_ram_bytes",
                host_latest.available_ram_bytes if host_latest else None,
            )
            storage = [
                StorageState(
                    id=str(item.id),
                    purpose=item.purpose,
                    path=item.path,
                    total_bytes=self._observed(item.availability, "total_bytes", item.total_bytes),
                    used_bytes=self._observed(item.availability, "used_bytes", item.used_bytes),
                    free_bytes=self._observed(item.availability, "free_bytes", item.free_bytes),
                    observed_at=item.observed_at,
                )
                for item in self.repository.storage(node.id)
            ]
            accelerators = [
                self._accelerator_state(item) for item in self.repository.accelerators(node.id)
            ]
            nodes.append(
                NodeState(
                    id=str(node.id),
                    identity_key=node.key,
                    identity_source=node.identity_source,
                    hostname=node.hostname,
                    display_name=node.display_name or node.hostname,
                    status=HardwareStatus(node.status),
                    status_reason=node.status_reason,
                    os_name=node.os_name,
                    os_version=self._observed(facts, "os_version", node.os_version),
                    architecture=node.architecture,
                    kernel_version=self._observed(facts, "kernel_version", node.kernel_version),
                    cpu_model=self._observed(facts, "cpu_model", node.cpu_model),
                    logical_cpu_count=self._observed(
                        facts, "logical_cpu_count", node.logical_cpu_count
                    ),
                    physical_core_count=self._observed(
                        facts, "physical_core_count", node.physical_core_count
                    ),
                    total_ram_bytes=self._observed(facts, "total_ram_bytes", node.total_ram_bytes),
                    available_ram_bytes=available,
                    agent_version=node.agent_version,
                    first_seen_at=node.first_seen_at,
                    last_seen_at=node.last_seen_at,
                    inventory_at=node.inventory_at,
                    hardware_fingerprint=node.hardware_fingerprint,
                    enabled=node.enabled,
                    liveness=NodeLiveness(node.liveness_state),
                    agent_health=(
                        AgentHealth.REVOKED
                        if node.observation_source == ObservationSource.REMOTE_AGENT
                        and active_credential is None
                        else (
                            AgentHealth.HEALTHY
                            if node.agent_protocol_version == AGENT_PROTOCOL_VERSION
                            and node.enabled
                            else (
                                AgentHealth.INCOMPATIBLE
                                if node.agent_protocol_version is not None
                                and node.agent_protocol_version != AGENT_PROTOCOL_VERSION
                                else AgentHealth.UNKNOWN
                            )
                        )
                    ),
                    observation_source=ObservationSource(node.observation_source),
                    protocol_version=node.agent_protocol_version,
                    supported_capabilities=node.agent_capabilities or [],
                    agent_started_at=node.agent_started_at,
                    last_heartbeat_at=node.last_heartbeat_at,
                    last_inventory_received_at=node.last_inventory_received_at,
                    last_telemetry_received_at=node.last_telemetry_received_at,
                    inventory_age_seconds=(
                        max(
                            0,
                            int(
                                (
                                    datetime.now(UTC) - _aware(node.last_inventory_received_at)
                                ).total_seconds()
                            ),
                        )
                        if node.last_inventory_received_at
                        else None
                    ),
                    telemetry_age_seconds=(
                        max(
                            0,
                            int(
                                (
                                    datetime.now(UTC) - _aware(node.last_telemetry_received_at)
                                ).total_seconds()
                            ),
                        )
                        if node.last_telemetry_received_at
                        else None
                    ),
                    last_connection_error=node.last_connection_error,
                    role=node.role,
                    labels=node.labels or {},
                    production_eligible=node.production_eligible,
                    lab_eligible=node.lab_eligible,
                    benchmark_eligible=node.benchmark_eligible,
                    generation=node.generation,
                    decommissioned_at=node.decommissioned_at,
                    decommission_reason=node.decommission_reason,
                    decommissioned_by=node.decommissioned_by,
                    environment=(facts.get("metadata") or {}).get("environment"),
                    storage=storage,
                    accelerators=accelerators,
                )
            )
        latest = self.repository.latest_run()
        accelerators = [item for node in nodes for item in node.accelerators]
        inventory_state = HardwareStatus.PENDING
        if latest is not None:
            inventory_state = {
                InventoryRunStatus.RUNNING: HardwareStatus.PENDING,
                InventoryRunStatus.SUCCEEDED: HardwareStatus.ACTIVE,
                InventoryRunStatus.DEGRADED: HardwareStatus.DEGRADED,
                InventoryRunStatus.FAILED: HardwareStatus.UNAVAILABLE,
            }[InventoryRunStatus(latest.status)]
        status = HardwareStatus.PENDING if not nodes else HardwareStatus.ACTIVE
        reason = (
            latest.error
            if latest and latest.status == InventoryRunStatus.FAILED
            else (latest.summary.get("nvidia_reason") if latest else "inventory has not run")
        )
        return HardwareState(
            overview=HardwareOverview(
                status=status,
                inventory_state=inventory_state,
                node_count=len(nodes),
                accelerator_count=len(
                    [item for item in accelerators if item.status is HardwareStatus.ACTIVE]
                ),
                last_inventory_at=latest.completed_at if latest else None,
                reason=reason,
            ),
            nodes=nodes,
        )
