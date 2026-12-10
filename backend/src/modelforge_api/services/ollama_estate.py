from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Protocol, cast

import redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.domain.ollama_estate import (
    AgentOllamaInventoryReport,
    EstateStatus,
    OllamaModelObservation,
    SharedOllamaDeclaration,
    SharedOllamaEstateResponse,
    SharedOllamaManifest,
    SharedOllamaModelResponse,
    SharedOllamaNodeResponse,
)
from modelforge_api.persistence.models import ComputeNode

# An observation is current truth, like GPU telemetry: it is never restored from a backup and it
# expires on its own when the worker stops reporting. The worker reports every minute by default.
RETENTION_SECONDS = 300
MANAGED_ALIAS_PREFIX = "modelforge-"


class OllamaInventoryStore(Protocol):
    def put(self, node_id: uuid.UUID, observation: dict[str, object]) -> None: ...
    def get(self, node_id: uuid.UUID) -> dict[str, object] | None: ...


class RedisOllamaInventoryStore:
    def __init__(self, redis_url: str) -> None:
        self.client = redis.Redis.from_url(redis_url, decode_responses=True)

    @staticmethod
    def _key(node_id: uuid.UUID) -> str:
        return f"modelforge:ollama-inventory:{node_id}"

    def put(self, node_id: uuid.UUID, observation: dict[str, object]) -> None:
        self.client.setex(
            self._key(node_id),
            RETENTION_SECONDS,
            json.dumps(observation, separators=(",", ":"), allow_nan=False),
        )

    def get(self, node_id: uuid.UUID) -> dict[str, object] | None:
        value = self.client.get(self._key(node_id))
        if value is None:
            return None
        decoded = json.loads(cast(str, value))
        return dict(decoded) if isinstance(decoded, dict) else None


class MemoryOllamaInventoryStore:
    def __init__(self) -> None:
        self.values: dict[uuid.UUID, dict[str, object]] = {}

    def put(self, node_id: uuid.UUID, observation: dict[str, object]) -> None:
        self.values[node_id] = observation

    def get(self, node_id: uuid.UUID) -> dict[str, object] | None:
        return self.values.get(node_id)


class OllamaEstateService:
    def __init__(
        self, session: Session, store: OllamaInventoryStore, manifest: SharedOllamaManifest
    ) -> None:
        self.session = session
        self.store = store
        self.manifest = manifest

    def record(self, node: ComputeNode, report: AgentOllamaInventoryReport) -> datetime:
        received_at = datetime.now(UTC)
        self.store.put(
            node.id,
            {"received_at": received_at.isoformat(), "report": report.model_dump(mode="json")},
        )
        return received_at

    def estate(self) -> SharedOllamaEstateResponse:
        nodes = self.session.scalars(
            select(ComputeNode)
            .where(ComputeNode.decommissioned_at.is_(None))
            .order_by(ComputeNode.display_name)
        ).all()
        return SharedOllamaEstateResponse(
            retention_seconds=RETENTION_SECONDS,
            nodes=[self._node(node) for node in nodes],
        )

    def _node(self, node: ComputeNode) -> SharedOllamaNodeResponse:
        stored = self.store.get(node.id)
        if stored is None:
            return SharedOllamaNodeResponse(
                node_id=node.id,
                node_name=node.display_name,
                observed_at=None,
                received_at=None,
                reachable=None,
                stored_bytes=0,
                models=[],
            )
        report = AgentOllamaInventoryReport.model_validate(stored["report"])
        observed = {item.name: item for item in report.models}
        declared = {item.name: item for item in self.manifest.models}
        models = [
            self._model(name, observed.get(name), declared.get(name))
            for name in sorted(observed.keys() | declared.keys())
        ]
        return SharedOllamaNodeResponse(
            node_id=node.id,
            node_name=node.display_name,
            observed_at=report.observed_at,
            received_at=datetime.fromisoformat(str(stored["received_at"])),
            reachable=report.reachable,
            stored_bytes=sum(item.size_bytes or 0 for item in report.models),
            # With Ollama unreachable nothing is known to be missing, so only declarations are
            # listed and none is reported as absent.
            models=[item for item in models if report.reachable or item.status != "missing"],
        )

    @staticmethod
    def _model(
        name: str,
        observed: OllamaModelObservation | None,
        declared: SharedOllamaDeclaration | None,
    ) -> SharedOllamaModelResponse:
        status: EstateStatus
        if name.startswith(MANAGED_ALIAS_PREFIX):
            status = "managed"
        elif observed is None:
            status = "missing"
        elif declared is None or not declared.consumers:
            status = "unclaimed"
        else:
            status = "in_use"
        source = observed or OllamaModelObservation(name=name)
        return SharedOllamaModelResponse(
            name=name,
            status=status,
            purpose=declared.purpose if declared else None,
            consumers=sorted(declared.consumers) if declared else [],
            stored=observed is not None,
            digest=source.digest,
            size_bytes=source.size_bytes,
            modified_at=source.modified_at,
            family=source.family,
            parameter_size=source.parameter_size,
            quantization=source.quantization,
            resident=source.resident,
            resident_vram_bytes=source.resident_vram_bytes,
            resident_until=source.resident_until,
        )
