"""PostgreSQL proof that one CPU pool can never be overbooked under concurrent admission.

Runs only against the managed disposable PostgreSQL boundary (MODELFORGE_TEST_POSTGRES_*), which
the full validation profile provides. Every contender uses its own runtime-role connection, so
the proof rests on PostgreSQL row locks rather than on Python-side serialisation.
"""

from __future__ import annotations

import importlib
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Self

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from modelforge_api.domain.external_creative_cpu import (
    ExternalCpuAllocationCreate,
    ExternalCpuPoolApproval,
    ExternalCpuResourceApproval,
)
from modelforge_api.persistence.models import (
    Capability,
    CapabilityContract,
    ComputeNode,
    ExternalCreativeCpuAllocation,
    HostTelemetryLatest,
    Project,
    ProjectBinding,
    ServiceClient,
)
from modelforge_api.services.external_creative_cpu import ExternalCreativeCpuService
from modelforge_api.settings import Settings
from tests.test_managed_identities_postgres import IdentityDatabase, identity_database

__all__ = ["identity_database"]

POOL_CPU = 4_000
POOL_RAM = 2 * 1024**3
RESOURCES = ("ffmpeg-soxr", "deepfilternet3")


@dataclass(frozen=True)
class CpuFixture:
    runtime: Engine
    client_ids: tuple[uuid.UUID, ...]
    pool_id: uuid.UUID
    settings: Settings


def _serving(settings: Settings) -> Any:
    return type("Serving", (), {"settings": settings})()


def _prepare(database: IdentityDatabase, *, clients: int) -> CpuFixture:
    importlib.import_module("alembic.command").upgrade(database.migration(), "head")
    settings = Settings(_env_file=None, env="test")
    now = datetime.now(UTC)
    owner = create_engine(database.owner)
    try:
        with Session(owner) as session:
            node = ComputeNode(
                key="cpu-pg-node", hostname="cpu-pg-node", enabled=True, lab_eligible=True,
                liveness_state="online", logical_cpu_count=8, last_heartbeat_at=now,
                last_telemetry_received_at=now,
            )
            capability = Capability(key="creative.cpu.resource", description="CPU fixture")
            session.add_all([node, capability])
            session.flush()
            contract = CapabilityContract(
                capability_id=capability.id, version=1, input_schema={}, output_schema={},
                contract={}, upgrade_class="behavioral",
            )
            project = Project(key="cpu-pg-project", name="CPU PG", description="fixture")
            session.add_all([contract, project])
            session.flush()
            binding = ProjectBinding(
                project_id=project.id, capability_contract_id=contract.id,
                channel="stable", priority="interactive",
            )
            session.add(binding)
            session.flush()
            client_rows = [
                ServiceClient(
                    name=f"cpu-pg-client-{index}", project_binding_id=binding.id,
                    allowed_capabilities=["creative.cpu.resource@1"],
                    workload_priority="interactive", integration_environment="lab",
                )
                for index in range(clients)
            ]
            session.add_all(client_rows)
            session.add(HostTelemetryLatest(
                compute_node_id=node.id, observed_at=now, received_at=now,
                available_ram_bytes=8 * 1024**3,
            ))
            session.commit()
            node_id, project_id = node.id, project.id
            client_ids = tuple(row.id for row in client_rows)
    finally:
        owner.dispose()
    with Session(database.runtime) as session:
        service = ExternalCreativeCpuService(session, _serving(settings))
        pool = service.upsert_pool(
            ExternalCpuPoolApproval(
                compute_node_id=node_id, environment="lab",
                allocatable_cpu_millicores=POOL_CPU, allocatable_ram_bytes=POOL_RAM,
                max_ttl_seconds=600,
            ),
            "postgres-qualification",
        )
        for provider in RESOURCES:
            service.upsert_resource(
                ExternalCpuResourceApproval(
                    project_id=project_id, pool_id=pool.pool_id,
                    resource_ref="privatemuse.audio-enhancement@1",
                    workload="audio_enhancement", provider_resource_id=provider,
                ),
                "postgres-qualification",
            )
    return CpuFixture(database.runtime, client_ids, pool.pool_id, settings)


def _request(key: str, cpu: int, ram: int, provider: str) -> ExternalCpuAllocationCreate:
    return ExternalCpuAllocationCreate(
        request_id=key, idempotency_key=key, installation_id="privatemuse-lab",
        provider_execution_id=f"process-{key}", workload="audio_enhancement",
        resource_ref="privatemuse.audio-enhancement@1", provider_resource_id=provider,
        requested_cpu_millicores=cpu, requested_ram_bytes=ram, ttl_seconds=300,
    )


def _reserved(engine: Engine, pool_id: uuid.UUID) -> tuple[int, int]:
    with Session(engine) as session:
        row = session.execute(
            select(
                func.coalesce(func.sum(ExternalCreativeCpuAllocation.requested_cpu_millicores), 0),
                func.coalesce(func.sum(ExternalCreativeCpuAllocation.requested_ram_bytes), 0),
            ).where(
                ExternalCreativeCpuAllocation.pool_id == pool_id,
                ExternalCreativeCpuAllocation.state.in_(("granted", "uncertain")),
            )
        ).one()
        return int(row[0]), int(row[1])


class _CapacityMonitor:
    """Continuously samples committed reservations; any sample above the pool is a failure."""

    def __init__(self, engine: Engine, pool_id: uuid.UUID):
        self.engine, self.pool_id = engine, pool_id
        self.stop = threading.Event()
        self.samples = 0
        self.peak = (0, 0)
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self.stop.is_set():
            cpu, ram = _reserved(self.engine, self.pool_id)
            self.samples += 1
            self.peak = (max(self.peak[0], cpu), max(self.peak[1], ram))

    def __enter__(self) -> Self:
        self.thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop.set()
        self.thread.join(timeout=30)


Operation = Callable[[ExternalCreativeCpuService, ServiceClient], Any]


def _acquire(key: str, cpu: int, ram: int, provider: str, *, state_only: bool) -> Operation:
    def operation(service: ExternalCreativeCpuService, client: ServiceClient) -> Any:
        result = service.acquire(_request(key, cpu, ram, provider), client)
        return result.state if state_only else result
    return operation


def _contend(
    fixture: CpuFixture, operations: list[Operation]
) -> list[Any]:
    barrier = threading.Barrier(len(operations))

    def run(index: int) -> Any:
        with Session(fixture.runtime) as session:
            client = session.get(ServiceClient, fixture.client_ids[index % len(fixture.client_ids)])
            assert client is not None
            service = ExternalCreativeCpuService(session, _serving(fixture.settings))
            session.commit()
            barrier.wait(timeout=60)
            return operations[index](service, client)

    with ThreadPoolExecutor(max_workers=len(operations)) as executor:
        return list(executor.map(run, range(len(operations))))


def test_competing_cpu_admissions_cannot_overbook_one_pool(
    identity_database: IdentityDatabase,
) -> None:
    fixture = _prepare(identity_database, clients=3)
    contenders = 12
    operations = [
        _acquire(f"cpu-race-{index}", 1_000, 256 * 1024**2, RESOURCES[index % 2], state_only=True)
        for index in range(contenders)
    ]
    with _CapacityMonitor(fixture.runtime, fixture.pool_id) as monitor:
        states = _contend(fixture, operations)
    # 4 000 millicores admit exactly four 1 000-millicore grants; everyone else waits.
    assert sorted(states).count("granted") == 4
    assert sorted(states).count("queued") == contenders - 4
    assert _reserved(fixture.runtime, fixture.pool_id) == (4_000, 4 * 256 * 1024**2)
    assert monitor.samples > 0
    assert monitor.peak[0] <= POOL_CPU and monitor.peak[1] <= POOL_RAM


def test_concurrent_release_promotion_and_admission_never_overbook(
    identity_database: IdentityDatabase,
) -> None:
    """Releases promote the queue while new acquires race; committed state stays within pool."""

    fixture = _prepare(identity_database, clients=4)
    sizes = [1_500, 2_500, 700, 1_300, 900, 2_000, 1_100, 600]
    first = _contend(fixture, [
        _acquire(f"cpu-seed-{index}", cpu, 128 * 1024**2, RESOURCES[index % 2], state_only=False)
        for index, cpu in enumerate(sizes)
    ])
    assert _reserved(fixture.runtime, fixture.pool_id)[0] <= POOL_CPU
    granted = [row for row in first if row.state == "granted"]
    assert granted and any(row.state == "queued" for row in first)

    def releaser(allocation_id: uuid.UUID, request_id: str, owner_index: int):
        def operation(service: ExternalCreativeCpuService, _client: ServiceClient) -> str:
            owner = service.session.get(ServiceClient, fixture.client_ids[owner_index])
            assert owner is not None
            return service.release(allocation_id, request_id, owner).state
        return operation

    # The seed operation for index i ran as client i % 4; release with that same owner.
    owners = {row.allocation_id: sizes_index % 4 for sizes_index, row in enumerate(first)}
    operations: list[Operation] = [
        releaser(row.allocation_id, row.request_id, owners[row.allocation_id]) for row in granted
    ]
    operations += [
        _acquire(f"cpu-wave-{index}", cpu, 128 * 1024**2, RESOURCES[index % 2], state_only=True)
        for index, cpu in enumerate([1_000, 1_800, 2_200, 400, 3_000, 800])
    ]
    with _CapacityMonitor(fixture.runtime, fixture.pool_id) as monitor:
        results = _contend(fixture, operations)
    assert results[: len(granted)] == ["released"] * len(granted)
    assert monitor.samples > 0
    assert monitor.peak[0] <= POOL_CPU and monitor.peak[1] <= POOL_RAM
    cpu, ram = _reserved(fixture.runtime, fixture.pool_id)
    assert cpu <= POOL_CPU and ram <= POOL_RAM
    with Session(fixture.runtime) as session:
        states = list(session.scalars(select(ExternalCreativeCpuAllocation.state)))
    assert set(states) <= {"granted", "queued", "released"}
    # Capacity freed by the releases was actually reused, not leaked.
    assert states.count("granted") >= 1
