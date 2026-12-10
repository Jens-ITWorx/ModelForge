from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from modelforge_api.api.routes.external_creative import demand
from modelforge_api.domain.external_creative import ExternalCreativeDemand
from modelforge_api.main import app
from modelforge_api.persistence.models import (
    Accelerator,
    Base,
    ComputeNode,
    ExternalCreativeAllocation,
    ServiceClient,
)
from modelforge_api.services.external_creative import (
    QUEUED_DEMAND_WINDOW_SECONDS,
    ExternalCreativeService,
)
from modelforge_api.services.serving import ServingService


class NoCapacity:
    """The scheduler view of a GPU without room, so a queued allocation stays queued."""

    def scheduler_overview(self, **_kwargs: Any) -> list[Any]:
        return []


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


def service(session: Session) -> ExternalCreativeService:
    return ExternalCreativeService(session, cast(ServingService, NoCapacity()))


def node_with_accelerator(session: Session, key: str) -> tuple[ComputeNode, Accelerator]:
    node = ComputeNode(key=key, hostname=key)
    session.add(node)
    session.flush()
    accelerator = Accelerator(
        compute_node_id=node.id, device_index=0, device_uuid=f"GPU-{key}", name="GPU"
    )
    session.add(accelerator)
    session.flush()
    return node, accelerator


def allocation(
    session: Session,
    state: str,
    *,
    accelerator: Accelerator | None = None,
    expires_in: float | None = None,
    updated_ago: float = 0,
) -> ExternalCreativeAllocation:
    now = datetime.now(UTC)
    client_id = uuid.uuid4()
    row = ExternalCreativeAllocation(
        service_client_id=client_id,
        project_id=uuid.uuid4(),
        accelerator_id=accelerator.id if accelerator else None,
        request_id=f"request-{client_id}",
        idempotency_key=f"key-{client_id}",
        request_sha256="0" * 64,
        workload="image",
        resource_ref="wan.video@2.2",
        provider_resource_id="configured-comfyui",
        required_vram_bytes=14 * 1024**3,
        priority="interactive",
        ttl_seconds=600,
        state=state,
        decision_code="TEST",
        decision_evidence={},
        required_actions=[],
        expires_at=now + timedelta(seconds=expires_in) if expires_in is not None else None,
        updated_at=now - timedelta(seconds=updated_ago),
    )
    session.add(row)
    session.commit()
    return row


def test_no_allocations_mean_no_demand(session: Session) -> None:
    node, _accelerator = node_with_accelerator(session, "gpu_node")
    assert service(session).demand(node.id) == ExternalCreativeDemand(queued=0, granted=0)


def test_a_recently_polled_queued_allocation_is_demand_for_any_node(session: Session) -> None:
    node, _accelerator = node_with_accelerator(session, "gpu_node")
    allocation(session, "queued", updated_ago=QUEUED_DEMAND_WINDOW_SECONDS - 60)
    assert service(session).demand(node.id).queued == 1


def test_an_abandoned_queued_allocation_no_longer_holds_the_default_model(
    session: Session,
) -> None:
    node, _accelerator = node_with_accelerator(session, "gpu_node")
    allocation(session, "queued", updated_ago=QUEUED_DEMAND_WINDOW_SECONDS + 60)
    assert service(session).demand(node.id).queued == 0


def test_polling_a_waiting_allocation_keeps_it_counted(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    node, _accelerator = node_with_accelerator(session, "gpu_node")
    row = allocation(session, "queued", updated_ago=QUEUED_DEMAND_WINDOW_SECONDS + 60)
    client = ServiceClient(id=row.service_client_id)
    # The poll path first proves an active project-bound client and re-checks queued authority;
    # both are covered by the governance tests. Here only the demand window matters.
    monkeypatch.setattr(ExternalCreativeService, "_project", lambda _self, _client: row.project_id)
    monkeypatch.setattr(ExternalCreativeService, "_queued_authority", lambda _self, _item: True)
    service(session).get(row.id, client)
    assert service(session).demand(node.id).queued == 1


def test_only_an_unexpired_grant_on_this_node_counts(session: Session) -> None:
    node, accelerator = node_with_accelerator(session, "gpu_node")
    _other, other_accelerator = node_with_accelerator(session, "remote")
    allocation(session, "granted", accelerator=accelerator, expires_in=300)
    allocation(session, "granted", accelerator=accelerator, expires_in=-1)
    allocation(session, "granted", accelerator=other_accelerator, expires_in=300)
    assert service(session).demand(node.id) == ExternalCreativeDemand(queued=0, granted=1)


@pytest.mark.parametrize("state", ["uncertain", "released", "blocked"])
def test_other_states_are_not_demand(session: Session, state: str) -> None:
    node, accelerator = node_with_accelerator(session, "gpu_node")
    allocation(session, state, accelerator=accelerator, expires_in=300)
    assert service(session).demand(node.id) == ExternalCreativeDemand(queued=0, granted=0)


def test_demand_route_returns_the_counts_for_the_authenticated_node(session: Session) -> None:
    node, accelerator = node_with_accelerator(session, "gpu_node")
    allocation(session, "queued")
    allocation(session, "granted", accelerator=accelerator, expires_in=300)
    result = demand(cast(ServingService, SimpleNamespace(session=session)), (cast(Any, None), node))
    assert result.model_dump() == {"queued": 1, "granted": 1}


def test_demand_route_refuses_a_request_without_a_node_credential() -> None:
    response = TestClient(app).get("/api/v1/agent/external-creative/demand")
    assert response.status_code == 401
