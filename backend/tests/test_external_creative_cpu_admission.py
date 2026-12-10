from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from modelforge_api.api.routes.external_creative_cpu import creative_cpu_client, router
from modelforge_api.api.routes.serving import get_serving_service
from modelforge_api.domain.external_creative_cpu import (
    ExternalCpuAllocationCreate,
    ExternalCpuCompletionCreate,
    ExternalCpuPoolApproval,
    ExternalCpuResourceApproval,
)
from modelforge_api.persistence.models import (
    Base,
    ComputeNode,
    ExternalCreativeCpuAllocation,
    ExternalCreativeCpuCompletion,
    HostTelemetryLatest,
    Project,
    ProjectBinding,
    ServiceClient,
)
from modelforge_api.services import external_creative_cpu as cpu_module
from modelforge_api.services.external_creative_cpu import ExternalCreativeCpuService
from modelforge_api.services.recovery_fingerprint import _table_digest
from modelforge_api.services.serving import ServingError, ServingService
from tests.test_serving import approve_and_promote, setup_m5


@pytest.fixture
def cpu_setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        serving, _candidate, node = setup_m5(session)
        yield _install_cpu(session, serving, node)
    engine.dispose()


def _install_cpu(session: Session, serving: ServingService, node: ComputeNode):
    """Approve one lab CPU pool and resource for a project-bound client on ``node``."""
    contract = serving.ensure_contract("rag.embedding", 1)
    project = Project(key="cpu-creative-fixture", name="CPU Creative", description="Fixture")
    session.add(project)
    session.flush()
    binding = ProjectBinding(
        project_id=project.id,
        capability_contract_id=contract.id,
        channel="stable",
        priority="interactive",
    )
    session.add(binding)
    session.flush()
    client = ServiceClient(
        name="CPU creative client",
        project_binding_id=binding.id,
        allowed_capabilities=["creative.cpu.resource@1"],
        workload_priority="interactive",
        integration_environment="lab",
    )
    session.add(client)
    now = datetime.now(UTC)
    node.enabled = True
    node.lab_eligible = True
    node.liveness_state = "online"
    node.logical_cpu_count = 8
    node.last_heartbeat_at = now
    node.last_telemetry_received_at = now
    telemetry = session.scalar(
        select(HostTelemetryLatest).where(HostTelemetryLatest.compute_node_id == node.id)
    )
    if telemetry is None:
        telemetry = HostTelemetryLatest(compute_node_id=node.id, observed_at=now)
        session.add(telemetry)
    telemetry.available_ram_bytes = 8 * 1024**3
    telemetry.observed_at = now
    telemetry.received_at = now
    session.commit()

    service = ExternalCreativeCpuService(session, serving)
    pool = service.upsert_pool(
        ExternalCpuPoolApproval(
            compute_node_id=node.id,
            environment="lab",
            allocatable_cpu_millicores=4_000,
            allocatable_ram_bytes=2 * 1024**3,
            max_ttl_seconds=600,
        ),
        "fixture",
    )
    service.upsert_resource(
        ExternalCpuResourceApproval(
            project_id=project.id,
            pool_id=pool.pool_id,
            resource_ref="privatemuse.audio-enhancement@1",
            workload="audio_enhancement",
            provider_resource_id="ffmpeg-soxr",
        ),
        "fixture",
    )
    request = ExternalCpuAllocationCreate(
        request_id="audio-one",
        idempotency_key="audio-one",
        installation_id="privatemuse-lab",
        provider_execution_id="process-one",
        workload="audio_enhancement",
        resource_ref="privatemuse.audio-enhancement@1",
        provider_resource_id="ffmpeg-soxr",
        requested_cpu_millicores=2_000,
        requested_ram_bytes=512 * 1024**2,
        ttl_seconds=300,
    )
    return session, service, request, client, node, telemetry, pool


def completion(execution_id: str = "process-one") -> ExternalCpuCompletionCreate:
    started = datetime.now(UTC) - timedelta(seconds=2)
    return ExternalCpuCompletionCreate(
        request_id="complete-one",
        provider_execution_id=execution_id,
        tool="ffmpeg",
        tool_version="8.0.1",
        command_sha256="1" * 64,
        started_at=started,
        completed_at=started + timedelta(seconds=1),
        outcome="succeeded",
        exit_code=0,
        input_sha256="2" * 64,
        output_sha256="3" * 64,
        observed_peak_ram_bytes=128 * 1024**2,
    )


def deepfilternet_completion(
    execution_id: str = "process-one",
) -> ExternalCpuCompletionCreate:
    started = datetime.now(UTC) - timedelta(seconds=2)
    return ExternalCpuCompletionCreate(
        request_id="complete-deepfilternet",
        provider_execution_id=execution_id,
        tool="deepfilternet",
        tool_version="0.5.6",
        runtime="python-pytorch",
        python_version="3.12.7",
        pytorch_version="2.5.1+cpu",
        execution_device="cpu",
        model_id="deepfilternet3",
        model_revision="a" * 40,
        model_artifact_sha256="4" * 64,
        command_sha256="1" * 64,
        started_at=started,
        completed_at=started + timedelta(seconds=1),
        outcome="succeeded",
        exit_code=0,
        input_sha256="2" * 64,
        output_sha256="3" * 64,
        observed_peak_ram_bytes=512 * 1024**2,
    )


def test_exact_approved_binding_grants_a_real_cpu_reservation(cpu_setup) -> None:
    _session, service, request, client, node, _telemetry, pool = cpu_setup
    result = service.acquire(request, client)
    assert result.state == "granted"
    assert result.compute_node_id == node.id
    assert result.pool_id == pool.pool_id
    assert result.allocation_id is not None
    assert result.expires_at is not None
    assert result.decision_code == "CPU_CAPACITY_GRANTED"


def test_pool_cannot_exceed_known_node_ram_capacity(cpu_setup) -> None:
    session, service, _request, _client, node, _telemetry, _pool = cpu_setup
    node.total_ram_bytes = 1024**3
    session.commit()

    with pytest.raises(ServingError) as captured:
        service.upsert_pool(
            ExternalCpuPoolApproval(
                compute_node_id=node.id,
                environment="lab",
                allocatable_cpu_millicores=4_000,
                allocatable_ram_bytes=2 * 1024**3,
                max_ttl_seconds=600,
            ),
            "fixture",
        )

    assert captured.value.code == "CPU_POOL_EXCEEDS_NODE"


def test_submit_and_uncertain_readback_are_fully_idempotent(cpu_setup) -> None:
    _session, service, request, client, *_rest = cpu_setup
    created = service.acquire(request, client)
    retried = service.acquire(request, client)
    looked_up = service.get_by_idempotency_key(request.idempotency_key, client)
    assert created == retried == looked_up

    changed = request.model_copy(update={"requested_ram_bytes": 1024**3})
    with pytest.raises(ServingError, match="idempotency"):
        service.acquire(changed, client)


def test_stale_telemetry_persists_a_typed_blocked_decision(cpu_setup) -> None:
    session, service, request, client, _node, telemetry, _pool = cpu_setup
    telemetry.received_at = datetime.now(UTC) - timedelta(days=1)
    session.commit()
    result = service.acquire(request, client)
    assert result.state == "blocked"
    assert result.decision_code == "CPU_TELEMETRY_STALE"


def test_active_and_uncertain_reservations_retain_capacity_until_release(cpu_setup) -> None:
    _session, service, request, client, *_rest = cpu_setup
    first = service.acquire(request, client)
    second_request = request.model_copy(
        update={
            "request_id": "audio-two",
            "idempotency_key": "audio-two",
            "provider_execution_id": "process-two",
            "requested_cpu_millicores": 3_000,
        }
    )
    second = service.acquire(second_request, client)
    assert second.state == "queued"
    assert second.decision_code == "CPU_CAPACITY_QUEUED"

    service.mark_uncertain(first.allocation_id, request.request_id, client)
    assert service.get(second.allocation_id, client).state == "queued"

    service.release(first.allocation_id, request.request_id, client)
    promoted = service.get(second.allocation_id, client)
    assert promoted.state == "granted"
    assert promoted.decision_code == "CPU_CAPACITY_GRANTED_FROM_QUEUE"


def test_queued_allocation_cannot_claim_uncertain_reservation_capacity(cpu_setup) -> None:
    _session, service, request, client, *_rest = cpu_setup
    service.acquire(request, client)
    queued_request = request.model_copy(
        update={
            "request_id": "audio-queued",
            "idempotency_key": "audio-queued",
            "provider_execution_id": "process-queued",
            "requested_cpu_millicores": 3_000,
        }
    )
    queued = service.acquire(queued_request, client)
    assert queued.state == "queued"

    with pytest.raises(ServingError) as captured:
        service.mark_uncertain(
            queued.allocation_id, queued_request.request_id, client
        )

    assert captured.value.code == "CPU_ALLOCATION_NOT_ACTIVE"
    assert service.get(queued.allocation_id, client).state == "queued"


def test_queue_position_counts_only_the_same_pool(cpu_setup) -> None:
    session, service, request, client, node, _telemetry, pool = cpu_setup
    service.acquire(request, client)
    queued_request = request.model_copy(
        update={
            "request_id": "audio-other-pool",
            "idempotency_key": "audio-other-pool",
            "provider_execution_id": "process-other-pool",
            "requested_cpu_millicores": 3_000,
        }
    )
    queued = service.acquire(queued_request, client)
    assert queued.state == "queued"

    other_pool = service.upsert_pool(
        ExternalCpuPoolApproval(
            compute_node_id=node.id,
            environment="production",
            allocatable_cpu_millicores=4_000,
            allocatable_ram_bytes=2 * 1024**3,
            max_ttl_seconds=600,
        ),
        "fixture",
    )
    queued_row = session.get(ExternalCreativeCpuAllocation, queued.allocation_id)
    assert queued_row is not None
    queued_row.pool_id = other_pool.pool_id
    session.commit()

    assert service._queue_position(pool.pool_id, "interactive") == 1


def test_expired_heartbeat_becomes_uncertain_and_keeps_reservation(cpu_setup, monkeypatch) -> None:
    _session, service, request, client, *_rest = cpu_setup
    granted = service.acquire(request, client)
    boundary = granted.expires_at + timedelta(seconds=1)
    if boundary.tzinfo is None:
        boundary = boundary.replace(tzinfo=UTC)
    monkeypatch.setattr(cpu_module, "_now", lambda: boundary)
    with pytest.raises(ServingError, match="expired"):
        service.heartbeat(granted.allocation_id, request.request_id, client)
    assert service.get(granted.allocation_id, client).state == "uncertain"


def test_completion_is_execution_bound_idempotent_and_does_not_release(cpu_setup) -> None:
    _session, service, request, client, *_rest = cpu_setup
    granted = service.acquire(request, client)

    evidence = completion()
    first = service.complete(granted.allocation_id, evidence, client)
    assert first.provider_execution_id == request.provider_execution_id
    assert service.complete(granted.allocation_id, evidence, client) == first
    assert service.get(granted.allocation_id, client).state == "granted"

    with pytest.raises(ServingError, match="execution"):
        service.complete(granted.allocation_id, completion("other-process"), client)
    conflicting = completion().model_copy(update={"observed_peak_ram_bytes": 256 * 1024**2})
    with pytest.raises(ServingError, match="completion"):
        service.complete(granted.allocation_id, conflicting, client)


def test_completion_tool_must_match_the_approved_resource_binding(cpu_setup) -> None:
    _session, service, request, client, *_rest = cpu_setup
    granted = service.acquire(request, client)

    with pytest.raises(ServingError) as captured:
        service.complete(
            granted.allocation_id,
            deepfilternet_completion(request.provider_execution_id),
            client,
        )

    assert captured.value.code == "CPU_COMPLETION_TOOL_MISMATCH"


def test_native_completion_preserves_legacy_digest_and_custom_provider(cpu_setup) -> None:
    session, service, request, client, *_rest = cpu_setup
    granted = service.acquire(request, client)
    row = session.get(ExternalCreativeCpuAllocation, granted.allocation_id)
    row.provider_resource_id = "existing-native-provider"
    body = completion(request.provider_execution_id)
    legacy_payload = body.model_dump(mode="json", exclude={
        "runtime", "python_version", "pytorch_version", "model_id",
        "model_revision", "model_artifact_sha256", "execution_device",
    })
    legacy_digest = hashlib.sha256(json.dumps(
        legacy_payload, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    session.add(ExternalCreativeCpuCompletion(
        allocation_id=granted.allocation_id, evidence_sha256=legacy_digest,
        **body.model_dump(),
    ))
    session.commit()
    evidence = service.complete(granted.allocation_id, body, client)
    assert evidence.evidence_sha256 == legacy_digest


def test_lost_completion_ack_can_be_read_back_after_release_by_owner_only(cpu_setup) -> None:
    session, service, request, client, *_rest = cpu_setup
    granted = service.acquire(request, client)
    with pytest.raises(ServingError) as absent:
        service.get_completion(granted.allocation_id, client)
    assert absent.value.code == "CPU_COMPLETION_NOT_FOUND"
    body = completion(request.provider_execution_id)
    evidence = service.complete(granted.allocation_id, body, client)
    service.release(granted.allocation_id, request.request_id, client)
    assert service.get_completion(granted.allocation_id, client) == evidence
    other = ServiceClient(
        name="other CPU client", project_binding_id=client.project_binding_id,
        allowed_capabilities=["creative.cpu.resource@1"],
        workload_priority="interactive", integration_environment="lab",
    )
    session.add(other)
    session.commit()
    with pytest.raises(ServingError) as forbidden:
        service.get_completion(granted.allocation_id, other)
    assert forbidden.value.code == "CPU_ALLOCATION_NOT_FOUND"


def test_deepfilternet_completion_persists_exact_runtime_and_model_identity(cpu_setup) -> None:
    _session, service, request, client, _node, _telemetry, pool = cpu_setup
    project_id, _environment = service._project(client)
    service.upsert_resource(
        ExternalCpuResourceApproval(
            project_id=project_id,
            pool_id=pool.pool_id,
            resource_ref="privatemuse.deepfilternet3@1",
            workload="audio_enhancement",
            provider_resource_id="deepfilternet3",
        ),
        "fixture",
    )
    deepfilternet_request = request.model_copy(
        update={
            "request_id": "audio-deepfilternet",
            "idempotency_key": "audio-deepfilternet",
            "provider_execution_id": "process-deepfilternet",
            "resource_ref": "privatemuse.deepfilternet3@1",
            "provider_resource_id": "deepfilternet3",
            "requested_ram_bytes": 1024**3,
        }
    )
    granted = service.acquire(deepfilternet_request, client)
    assert granted.state == "granted"

    evidence = service.complete(
        granted.allocation_id,
        deepfilternet_completion(deepfilternet_request.provider_execution_id),
        client,
    )

    assert evidence.tool == "deepfilternet"
    assert evidence.runtime == "python-pytorch"
    assert evidence.python_version == "3.12.7"
    assert evidence.pytorch_version == "2.5.1+cpu"
    assert evidence.model_id == "deepfilternet3"
    assert evidence.model_revision == "a" * 40
    assert evidence.model_artifact_sha256 == "4" * 64
    assert service.get(granted.allocation_id, client).state == "granted"


def test_revoked_scope_cannot_heartbeat_or_release(cpu_setup) -> None:
    session, service, request, client, *_rest = cpu_setup
    granted = service.acquire(request, client)
    client.allowed_capabilities = []
    session.commit()
    with pytest.raises(ServingError, match="project-bound"):
        service.heartbeat(granted.allocation_id, request.request_id, client)
    with pytest.raises(ServingError, match="project-bound"):
        service.release(granted.allocation_id, request.request_id, client)


def test_operator_can_reconcile_only_uncertain_reservations(cpu_setup) -> None:
    _session, service, request, client, *_rest = cpu_setup
    granted = service.acquire(request, client)
    with pytest.raises(ServingError, match="uncertain"):
        service.reconcile(granted.allocation_id, "confirm_released", "not uncertain", "operator")
    service.mark_uncertain(granted.allocation_id, request.request_id, client)
    released = service.reconcile(
        granted.allocation_id, "confirm_released", "external process stopped", "operator"
    )
    assert released.state == "released"
    assert released.released_at is not None


def test_database_rows_never_encode_cpu_work_as_zero_vram_gpu_claims(cpu_setup) -> None:
    session, service, request, client, *_rest = cpu_setup
    granted = service.acquire(request, client)
    row = session.get(ExternalCreativeCpuAllocation, granted.allocation_id)
    assert row.compute_node_id is not None
    assert not hasattr(row, "required_vram_bytes")


@pytest.mark.parametrize("tool", ["ffmpeg", "deepfilternet"])
def test_sqlite_http_receipts_preserve_utc_after_commit_and_readback(cpu_setup, tool: str) -> None:
    session, service, request, client, _node, _telemetry, pool = cpu_setup
    if tool == "deepfilternet":
        project_id, _environment = service._project(client)
        service.upsert_resource(ExternalCpuResourceApproval(
            project_id=project_id, pool_id=pool.pool_id,
            resource_ref="privatemuse.deepfilternet3@1", workload="audio_enhancement",
            provider_resource_id="deepfilternet3",
        ), "fixture")
        request = request.model_copy(update={
            "resource_ref": "privatemuse.deepfilternet3@1",
            "provider_resource_id": "deepfilternet3",
        })
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_serving_service] = lambda: service.serving
    app.dependency_overrides[creative_cpu_client] = lambda: client
    base = "/api/v1/capabilities/creative.cpu.resource@1/allocations"
    with TestClient(app) as http:
        response = http.post(base, json=request.model_dump(mode="json"))
        assert response.status_code == 201
        allocation = response.json()
        uri = f"{base}/{allocation['allocation_id']}"
        for field in ("acquired_at", "heartbeat_at", "expires_at"):
            assert allocation[field].endswith("Z")
        body = deepfilternet_completion() if tool == "deepfilternet" else completion()
        original_start = body.started_at
        original_end = body.completed_at
        offset = timezone(timedelta(hours=2))
        body = body.model_copy(update={
            "started_at": original_start.astimezone(offset),
            "completed_at": original_end.astimezone(offset),
        })
        original_payload = body.model_dump(mode="json")
        if tool == "ffmpeg":
            for field in (
                "runtime", "python_version", "pytorch_version", "execution_device",
                "model_id", "model_revision", "model_artifact_sha256",
            ):
                original_payload.pop(field)
        original_digest = hashlib.sha256(json.dumps(
            original_payload, sort_keys=True, separators=(",", ":"),
        ).encode()).hexdigest()
        recorded = http.post(f"{uri}/completion", json=body.model_dump(mode="json"))
        assert recorded.status_code == 200
        evidence = recorded.json()
        for field in ("started_at", "completed_at", "created_at"):
            assert evidence[field].endswith("Z")
        assert datetime.fromisoformat(evidence["started_at"]) == original_start
        assert datetime.fromisoformat(evidence["completed_at"]) == original_end
        assert evidence["evidence_sha256"] == original_digest
        assert http.post(f"{uri}/completion", json=body.model_dump(mode="json")).json() == evidence
        assert http.get(f"{uri}/completion").json() == evidence
        action = {"request_id": request.request_id}
        assert http.post(f"{uri}/uncertain", json=action).json()["uncertain_at"].endswith("Z")
        assert http.post(f"{uri}/release", json=action).json()["released_at"].endswith("Z")
        assert http.get(uri).json()["released_at"].endswith("Z")
        stored = session.scalar(select(ExternalCreativeCpuCompletion))
        assert evidence["evidence_sha256"] == stored.evidence_sha256


def test_completion_receipt_retains_application_clock_precision(cpu_setup, monkeypatch) -> None:
    _session, service, request, client, *_rest = cpu_setup
    granted = service.acquire(request, client)
    received_at = datetime.now(UTC).replace(microsecond=987654)
    monkeypatch.setattr(cpu_module, "_now", lambda: received_at)
    body = completion().model_copy(update={
        "started_at": received_at - timedelta(seconds=1),
        "completed_at": received_at - timedelta(microseconds=1),
    })
    evidence = service.complete(granted.allocation_id, body, client)
    assert evidence.created_at == received_at
    assert evidence.created_at >= evidence.completed_at


GPU_TABLES = (
    "accelerators",
    "accelerator_telemetry_latest",
    "capability_deployments",
    "co_residency_evidence",
    "external_creative_allocations",
    "gpu_leases",
    "placement_plans",
    "residency_allocations",
    "scheduler_accelerator_states",
    "scheduler_evictions",
    "serving_gpu_leases",
)


def _gpu_state(session: Session) -> dict[str, dict[str, object]]:
    connection = session.connection()
    return {
        name: _table_digest(connection, Base.metadata.tables[name]) for name in GPU_TABLES
    }


def _budgets(serving: ServingService) -> list[tuple[object, ...]]:
    return sorted(
        (
            budget.accelerator_id, budget.total_vram_bytes, budget.leased_vram_bytes,
            budget.resident_vram_bytes, budget.schedulable_free_vram_bytes,
            budget.pressure_state,
        )
        for budget in serving.scheduler_overview()
    )


def test_cpu_grant_consumes_no_gpu_capacity_and_never_touches_gpu_tables() -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        serving, candidate, node = setup_m5(session)
        approve_and_promote(serving, candidate.id)
        _session, service, request, client, _node, _telemetry, _pool = _install_cpu(
            session, serving, node
        )
        before_budgets = _budgets(serving)
        assert before_budgets, "fixture must expose a real GPU budget to compare"
        before = _gpu_state(session)
        session.commit()

        grant = service.acquire(request, client)
        assert grant.state == "granted"
        service.heartbeat(grant.allocation_id, request.request_id, client)
        service.complete(grant.allocation_id, completion(), client)
        held = service.acquire(
            request.model_copy(update={
                "request_id": "audio-two", "idempotency_key": "audio-two",
                "provider_execution_id": "process-two",
            }),
            client,
        )
        assert held.state == "granted"
        session.expire_all()
        # Not one row of GPU coordination, residency, lease or scheduler state changed while a
        # CPU grant was acquired, renewed, completed and while two grants were held at once.
        assert _gpu_state(session) == before
        assert _budgets(serving) == before_budgets
        # scheduler_overview itself refreshes scheduler_accelerator_states; re-baseline after it.
        session.expire_all()
        before_release = _gpu_state(session)
        service.release(grant.allocation_id, request.request_id, client)
        service.release(held.allocation_id, "audio-two", client)
        session.expire_all()
        assert _gpu_state(session) == before_release
    engine.dispose()


def test_cpu_coordination_code_has_no_gpu_dependency() -> None:
    from pathlib import Path

    from modelforge_api.api.routes import external_creative_cpu as cpu_routes

    for module in (cpu_module, cpu_routes):
        source = Path(module.__file__ or "").read_text("utf-8")
        for gpu_symbol in (
            "Accelerator", "ExternalCreativeAllocation", "ServingGpuLease", "GpuLease",
            "ResidencyAllocation", "SchedulerAcceleratorState", "scheduler_overview",
            "external_creative_allocations", "creative.resource@1",
        ):
            assert gpu_symbol not in source.replace("ExternalCreativeCpuAllocation", ""), (
                module.__name__, gpu_symbol,
            )
