from __future__ import annotations

import uuid
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from modelforge_api.domain.external_creative import (
    ExternalAllocationCreate,
    ExternalProfileObservation,
    ExternalResourceApproval,
)
from modelforge_api.persistence.models import Base, ServiceClient
from modelforge_api.services.external_creative import (
    ExternalCreativeService,
    required_vram_bytes,
    resources,
)
from modelforge_api.settings import Settings

GB = 10**9
# GPU Node on 2026-10-28: 17.17 GB card - 1 GiB safety reserve - 0.84 GB ComfyUI idle baseline.
HEADROOM = 15_260_000_000
CONFIGURED = 15_030_000_000
MEASURED_JOB_DELTA = 15_410_000_000
COMFYUI = "configured-comfyui"


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as value:
        yield value


def creative_service(
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
    project_id: uuid.UUID,
    *,
    elastic_providers: str = COMFYUI,
) -> ExternalCreativeService:
    budget = SimpleNamespace(
        accelerator_id=uuid.uuid4(),
        attribution_confidence="EXACT",
        pressure_state="NORMAL",
        schedulable_free_vram_bytes=HEADROOM,
        policy_revision="test-policy",
        observed_at=None,
    )
    serving = SimpleNamespace(
        settings=Settings(_env_file=None, external_creative_elastic_providers=elastic_providers),
        scheduler_overview=lambda commit=True: [budget],
    )
    service = ExternalCreativeService(session, serving)  # type: ignore[arg-type]
    monkeypatch.setattr(service, "_project", lambda client: project_id)
    # Priority policy has its own admission tests; these cases only exercise the VRAM requirement.
    monkeypatch.setattr(service, "_priority", lambda client, requested: requested)
    return service


def approve(
    service: ExternalCreativeService,
    project_id: uuid.UUID,
    measured_peak: int | None,
    provider: str = COMFYUI,
) -> None:
    service.upsert_resource(
        ExternalResourceApproval(
            project_id=project_id,
            resource_ref="ltx25-fast-jobdelta:93c99bc8d1fb",
            workload="video",
            provider_resource_id=provider,
            configured_vram_bytes=CONFIGURED,
        ),
        "test-operator",
    )
    if measured_peak is not None:
        service.session.execute(
            resources.update()
            .values(measured_peak_vram_bytes=measured_peak, measurement_count=1)
        )
        service.session.commit()


def request(key: str, provider: str = COMFYUI) -> ExternalAllocationCreate:
    return ExternalAllocationCreate(
        request_id=key,
        idempotency_key=key,
        installation_id="private-muse",
        workload="video",
        resource_ref="ltx25-fast-jobdelta:93c99bc8d1fb",
        provider_resource_id=provider,
        required_vram_bytes=CONFIGURED,
    )


def client() -> ServiceClient:
    return ServiceClient(
        id=uuid.uuid4(),
        name="private-muse",
        project_binding_id=uuid.uuid4(),
        workload_priority="interactive",
    )


def test_elastic_runtime_reserves_its_configured_profile() -> None:
    assert required_vram_bytes(CONFIGURED, CONFIGURED, MEASURED_JOB_DELTA, elastic=True) == (
        CONFIGURED,
        "configured_elastic",
    )
    assert required_vram_bytes(16 * GB, CONFIGURED, MEASURED_JOB_DELTA, elastic=True) == (
        16 * GB,
        "configured_elastic",
    )


def test_non_elastic_runtime_keeps_the_measured_peak_as_a_floor() -> None:
    assert required_vram_bytes(CONFIGURED, CONFIGURED, MEASURED_JOB_DELTA, elastic=False) == (
        MEASURED_JOB_DELTA,
        "measured",
    )
    assert required_vram_bytes(CONFIGURED, CONFIGURED, 14 * GB, elastic=False) == (
        CONFIGURED,
        "measured",
    )
    assert required_vram_bytes(CONFIGURED, CONFIGURED, None, elastic=False) == (
        CONFIGURED,
        "configured",
    )


def test_elastic_comfyui_is_granted_after_a_measured_peak_above_headroom(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = uuid.uuid4()
    service = creative_service(session, monkeypatch, project_id)
    approve(service, project_id, measured_peak=None)
    owner = client()

    first = service.acquire(request("ltx-1"), owner)
    assert first.state == "granted"
    service.observe(
        ExternalProfileObservation(
            allocation_id=first.allocation_id,
            resource_ref=first.resource_ref,
            provider_resource_id=COMFYUI,
            workload="video",
            observed_peak_vram_bytes=MEASURED_JOB_DELTA,
            reserved_vram_bytes=first.required_vram_bytes,
            duration_ms=90_000,
            outcome="succeeded",
        ),
        owner,
    )
    service.action(first.allocation_id, "ltx-1", "release", owner)

    second = service.acquire(request("ltx-2"), owner)

    assert second.state == "granted"
    assert second.required_vram_bytes == CONFIGURED
    assert second.decision_evidence["profile_source"] == "configured_elastic"
    assert second.decision_evidence["elastic_provider"] is True
    # The peak is still recorded as telemetry.
    assert second.decision_evidence["measured_peak_vram_bytes"] == MEASURED_JOB_DELTA


def test_non_elastic_provider_still_reserves_its_measured_peak(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = uuid.uuid4()
    service = creative_service(session, monkeypatch, project_id, elastic_providers="")
    approve(service, project_id, measured_peak=MEASURED_JOB_DELTA)

    allocation = service.acquire(request("ltx-1"), client())

    assert allocation.state == "queued"
    assert allocation.required_vram_bytes == MEASURED_JOB_DELTA
    assert allocation.decision_evidence["profile_source"] == "measured"
    assert allocation.decision_evidence["elastic_provider"] is False


def test_elastic_providers_setting_is_a_trimmed_comma_list() -> None:
    assert Settings(_env_file=None).external_creative_elastic_provider_set == frozenset({COMFYUI})
    configured = Settings(
        _env_file=None, external_creative_elastic_providers=" configured-comfyui , other ,"
    )
    assert configured.external_creative_elastic_provider_set == frozenset({COMFYUI, "other"})
    assert not Settings(
        _env_file=None, external_creative_elastic_providers=""
    ).external_creative_elastic_provider_set
