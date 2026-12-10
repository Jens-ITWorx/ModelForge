from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from hardware_fakes import FakeAcceleratorCollector, FakeHostCollector
from http_contract_fakes import isolated_http_contract  # noqa: F401 - opt-in pytest fixture
from pydantic import SecretStr, ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from modelforge_api.api.routes.agent import (
    enrollment_limiter,
    get_agent_service,
    ollama_inventory_store,
)
from modelforge_api.api.routes.hardware import get_hardware_service
from modelforge_api.db import get_session
from modelforge_api.domain.ollama_estate import SharedOllamaManifest
from modelforge_api.main import app
from modelforge_api.persistence.models import Base
from modelforge_api.services.hardware_inventory import HardwareInventoryService
from modelforge_api.services.manifest_registry import ManifestRegistry, get_manifest_registry
from modelforge_api.services.node_agent import NodeAgentService
from modelforge_api.services.ollama_estate import MemoryOllamaInventoryStore
from modelforge_api.settings import Settings, get_settings

pytestmark = pytest.mark.usefixtures("isolated_http_contract")

GIB = 1024**3
ADMIN = {"X-ModelForge-Admin-Token": "admin-key"}
MANIFEST = """
schema_version: 1
models:
  - name: qwen3.5:9b
    purpose: General assistant model
    consumers: [example-ops, geointel]
  - name: nomic-embed-text:v1.5
    purpose: ExampleRAG production embeddings
    consumers: [examplerag]
"""


def write_manifest(root: Path, text: str) -> ManifestRegistry:
    (root / "estate").mkdir(parents=True, exist_ok=True)
    (root / "estate" / "shared-ollama.yaml").write_text(text, encoding="utf-8")
    return ManifestRegistry(root)


def report(models: list[dict], *, reachable: bool = True) -> dict:
    return {
        "observed_at": datetime.now(UTC).isoformat(),
        "reachable": reachable,
        "models": models,
    }


class Estate:
    def __init__(self, client: TestClient, credential: str) -> None:
        self.client = client
        self.node = {"Authorization": f"Bearer {credential}"}

    def publish(self, payload: dict, headers: dict | None = None):
        return self.client.put(
            "/api/v1/agent/ollama-inventory",
            headers=self.node if headers is None else headers,
            json=payload,
        )

    def read(self, headers: dict | None = None):
        return self.client.get(
            "/api/v1/models/shared-ollama", headers=ADMIN if headers is None else headers
        )


@pytest.fixture
def estate(tmp_path: Path) -> Iterator[Estate]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(engine)
    settings = Settings(_env_file=None, operator_api_key=SecretStr("admin-key"))
    agent_service = NodeAgentService(session, settings)
    hardware = HardwareInventoryService(session, FakeHostCollector(), FakeAcceleratorCollector([]))
    store = MemoryOllamaInventoryStore()
    manifests = write_manifest(tmp_path, MANIFEST)
    # The enrollment limiter is process-wide; each test enrolls one node of its own.
    enrollment_limiter.attempts.clear()
    app.dependency_overrides[get_agent_service] = lambda: agent_service
    app.dependency_overrides[get_hardware_service] = lambda: hardware
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[ollama_inventory_store] = lambda: store
    app.dependency_overrides[get_manifest_registry] = lambda: manifests
    try:
        with TestClient(app) as client:
            token = client.post(
                "/api/v1/admin/node-enrollments", headers=ADMIN, json={"display_name": "GPU Node"}
            ).json()["enrollment_token"]
            enrolled = client.post(
                "/api/v1/agent/enroll",
                json={
                    "enrollment_token": token,
                    "identity_key": "gpu_node",
                    "identity_source": "persisted_uuid",
                    "hostname": "gpu_node",
                    "display_name": "GPU Node",
                    "metadata": {
                        "agent_version": "0.1.0",
                        "protocol_version": 1,
                        "supported_capabilities": ["hardware.inventory", "hardware.telemetry"],
                        "started_at": datetime.now(UTC).isoformat(),
                    },
                },
            )
            assert enrolled.status_code == 201
            yield Estate(client, enrolled.json()["node_credential"])
    finally:
        app.dependency_overrides.clear()
        enrollment_limiter.attempts.clear()
        session.close()


def test_a_node_without_a_report_is_shown_as_unobserved(estate: Estate) -> None:
    body = estate.read().json()

    assert body["retention_seconds"] == 300
    (node,) = body["nodes"]
    assert node["node_name"] == "GPU Node"
    assert node["reachable"] is None
    assert node["observed_at"] is None
    assert node["models"] == []


def test_stored_models_are_matched_with_their_declared_consumers(estate: Estate) -> None:
    accepted = estate.publish(
        report(
            [
                {
                    "name": "qwen3.5:9b",
                    "digest": "56671c2ab938",
                    "size_bytes": 6 * GIB,
                    "quantization": "Q4_K_M",
                    "resident": True,
                    "resident_vram_bytes": 7 * GIB,
                },
                {"name": "gpt-oss:20b", "size_bytes": 13 * GIB},
                {
                    "name": "modelforge-2a654d98e6fb:approved",
                    "size_bytes": 3 * GIB,
                },
            ]
        )
    )
    assert accepted.status_code == 200
    assert accepted.json()["accepted"] is True

    (node,) = estate.read().json()["nodes"]
    assert node["reachable"] is True
    assert node["stored_bytes"] == 22 * GIB
    by_name = {item["name"]: item for item in node["models"]}
    assert list(by_name) == sorted(by_name)

    in_use = by_name["qwen3.5:9b"]
    assert in_use["status"] == "in_use"
    assert in_use["consumers"] == ["geointel", "example-ops"]
    assert in_use["purpose"] == "General assistant model"
    assert (in_use["resident"], in_use["resident_vram_bytes"]) == (True, 7 * GIB)

    assert by_name["gpt-oss:20b"]["status"] == "unclaimed"
    assert by_name["gpt-oss:20b"]["consumers"] == []

    missing = by_name["nomic-embed-text:v1.5"]
    assert missing["status"] == "missing"
    assert missing["stored"] is False
    assert missing["consumers"] == ["examplerag"]
    assert missing["size_bytes"] is None

    assert by_name["modelforge-2a654d98e6fb:approved"]["status"] == "managed"


def test_an_unreachable_ollama_reports_nothing_as_missing(estate: Estate) -> None:
    assert estate.publish(report([], reachable=False)).status_code == 200

    (node,) = estate.read().json()["nodes"]
    assert node["reachable"] is False
    assert node["models"] == []


def test_a_newer_report_replaces_the_previous_one(estate: Estate) -> None:
    estate.publish(report([{"name": "gpt-oss:20b", "size_bytes": 13 * GIB}]))
    estate.publish(report([{"name": "qwen3.5:9b", "size_bytes": 6 * GIB}]))

    (node,) = estate.read().json()["nodes"]
    assert [item["name"] for item in node["models"] if item["stored"]] == ["qwen3.5:9b"]


def test_only_a_node_may_publish_and_only_an_operator_may_read(estate: Estate) -> None:
    payload = report([])
    assert estate.publish(payload, headers={}).status_code == 401
    assert estate.publish(payload, headers=ADMIN).status_code == 401
    assert estate.read(headers={}).status_code == 401
    assert estate.read(headers=estate.node).status_code == 401


@pytest.mark.parametrize(
    "model",
    [
        {"name": "../../etc/passwd"},
        {"name": "qwen3.5:9b", "size_bytes": -1},
        {"name": "qwen3.5:9b", "unexpected": "field"},
    ],
)
def test_malformed_reports_are_rejected(estate: Estate, model: dict) -> None:
    assert estate.publish(report([model])).status_code == 422


def test_an_absent_manifest_declares_nothing(tmp_path: Path) -> None:
    assert ManifestRegistry(tmp_path).shared_ollama() == SharedOllamaManifest()


def test_a_duplicate_declaration_is_refused(tmp_path: Path) -> None:
    duplicated = MANIFEST + "  - name: qwen3.5:9b\n    purpose: again\n    consumers: [x]\n"
    with pytest.raises(ValueError, match="duplicate shared Ollama model declaration"):
        write_manifest(tmp_path, duplicated).shared_ollama()


def test_the_repository_manifest_is_valid() -> None:
    manifest = ManifestRegistry().shared_ollama()
    assert {item.name for item in manifest.models} >= {"qwen3.5:9b", "gemma4:12b"}
    assert all(item.consumers for item in manifest.models)


def test_unknown_manifest_fields_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        write_manifest(tmp_path, "schema_version: 1\nmodels: []\nextra: true\n").shared_ollama()
