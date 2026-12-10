from __future__ import annotations

from typing import Any

import httpx
import pytest

from modelforge_runtime_worker.ollama_inventory import OllamaInventory
from modelforge_runtime_worker.probe import ProbeFailure

GIB = 1024**3


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Transport:
    def __init__(self) -> None:
        self.reports: list[dict[str, Any]] = []
        self.failure: Exception | None = None

    def report_ollama_inventory(self, credential: str, payload: dict[str, Any]) -> dict[str, Any]:
        assert credential == "node-credential"
        if self.failure:
            raise self.failure
        self.reports.append(payload)
        return {}


def shared_ollama(path: str) -> dict[str, Any]:
    if path == "/api/tags":
        return {
            "models": [
                {
                    "name": "qwen3.5:9b",
                    "digest": "56671c2ab938",
                    "size": 6 * GIB,
                    "modified_at": "2026-10-05T10:00:00Z",
                    "details": {
                        "family": "qwen35",
                        "parameter_size": "9B",
                        "quantization_level": "Q4_K_M",
                    },
                },
                {"name": "gemma4:12b", "digest": "6114515d63c1", "size": 8 * GIB},
                "not-an-entry",
                {"digest": "nameless"},
            ]
        }
    assert path == "/api/ps"
    return {
        "models": [
            {"name": "gemma4:12b", "size_vram": 9 * GIB, "expires_at": "2026-11-13T12:00:00Z"}
        ]
    }


def inventory(
    monkeypatch: pytest.MonkeyPatch, clock: Clock, *, interval: float = 60
) -> OllamaInventory:
    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "http://ollama:11434")
    reporter = OllamaInventory(interval, clock=clock)
    monkeypatch.setattr(reporter, "_request", shared_ollama)
    return reporter


def test_reports_stored_models_with_what_is_resident(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = Transport()
    inventory(monkeypatch, Clock()).tick(transport, "node-credential")

    (report,) = transport.reports
    assert report["reachable"] is True
    assert [model["name"] for model in report["models"]] == ["gemma4:12b", "qwen3.5:9b"]
    gemma, qwen = report["models"]
    assert gemma == {
        "name": "gemma4:12b",
        "digest": "6114515d63c1",
        "size_bytes": 8 * GIB,
        "modified_at": None,
        "family": None,
        "parameter_size": None,
        "quantization": None,
        "resident": True,
        "resident_vram_bytes": 9 * GIB,
        "resident_until": "2026-11-13T12:00:00Z",
    }
    assert qwen["resident"] is False
    assert qwen["resident_vram_bytes"] is None
    assert (qwen["family"], qwen["parameter_size"], qwen["quantization"]) == (
        "qwen35",
        "9B",
        "Q4_K_M",
    )


def test_reports_at_most_once_per_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    clock, transport = Clock(), Transport()
    reporter = inventory(monkeypatch, clock)

    reporter.tick(transport, "node-credential")
    clock.now = 59
    reporter.tick(transport, "node-credential")
    assert len(transport.reports) == 1
    clock.now = 60
    reporter.tick(transport, "node-credential")
    assert len(transport.reports) == 2


def test_an_unreachable_ollama_is_reported_as_such(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = Transport()
    reporter = inventory(monkeypatch, Clock())

    def down(path: str) -> dict[str, Any]:
        raise ProbeFailure("RUNTIME_UNAVAILABLE", "local Ollama request failed")

    monkeypatch.setattr(reporter, "_request", down)
    reporter.tick(transport, "node-credential")

    assert transport.reports[0]["reachable"] is False
    assert transport.reports[0]["models"] == []


def test_a_control_plane_failure_never_stops_the_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    clock, transport = Clock(), Transport()
    reporter = inventory(monkeypatch, clock)
    transport.failure = httpx.ConnectError("control plane unreachable")

    reporter.tick(transport, "node-credential")

    transport.failure = None
    clock.now = 60
    reporter.tick(transport, "node-credential")
    assert len(transport.reports) == 1


def test_disabled_without_an_ollama_origin_or_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = Transport()
    monkeypatch.delenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", raising=False)
    OllamaInventory(60, clock=Clock()).tick(transport, "node-credential")

    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "http://ollama:11434")
    OllamaInventory(0, clock=Clock()).tick(transport, "node-credential")

    assert transport.reports == []


def test_a_transport_without_the_route_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    inventory(monkeypatch, Clock()).tick(object(), "node-credential")
