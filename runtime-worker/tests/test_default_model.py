from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from modelforge_runtime_worker.default_model import ExternalDemand, OllamaDefaultModel
from modelforge_runtime_worker.probe import ProbeFailure

GIB = 1024**3


class FakeOllama:
    """A shared Ollama holding the default model and other applications' models."""

    def __init__(self, resident: list[str], stored: dict[str, int]) -> None:
        self.resident = list(resident)
        self.stored = stored
        self.sent: list[dict[str, Any]] = []

    def request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if path == "/api/ps":
            return {"models": [{"name": name, "size_vram": 9 * GIB} for name in self.resident]}
        if path == "/api/tags":
            return {"models": [{"name": name, "size": size} for name, size in self.stored.items()]}
        assert payload is not None
        self.sent.append(payload)
        if payload["keep_alive"] == 0:
            self.resident.remove(payload["model"])
        else:
            self.resident.append(payload["model"])
        return {}


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def keeper(
    monkeypatch: pytest.MonkeyPatch, ollama: FakeOllama, free: list[int], clock: Clock
) -> OllamaDefaultModel:
    model = OllamaDefaultModel(
        "gemma4:12b",
        num_ctx=8192,
        check_seconds=30,
        yield_free_bytes=int(1.5 * GIB),
        restore_headroom_bytes=2 * GIB,
        restore_stable_checks=2,
        sample=lambda: {"free_vram_bytes": free[0]},
        clock=clock,
    )
    monkeypatch.setattr(model, "_request", ollama.request)
    return model


def test_disabled_without_a_default_model() -> None:
    model = OllamaDefaultModel(
        None, num_ctx=8192, check_seconds=30, yield_free_bytes=0,
        restore_headroom_bytes=0, restore_stable_checks=1,
        sample=lambda: pytest.fail("no GPU sample when disabled"),
    )
    model.tick()
    model.make_room(10 * GIB)
    assert not model.enabled


def test_invalid_default_model_name_is_rejected() -> None:
    with pytest.raises(ValueError):
        OllamaDefaultModel(
            "gemma4:12b; rm -rf /", num_ctx=8192, check_seconds=30, yield_free_bytes=0,
            restore_headroom_bytes=0, restore_stable_checks=1,
        )


def test_restores_the_default_only_after_room_stays_free(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama = FakeOllama([], {"gemma4:12b": 8 * GIB})
    clock, free = Clock(), [14 * GIB]
    model = keeper(monkeypatch, ollama, free, clock)
    model.tick()
    assert ollama.sent == []
    model.tick()  # within check_seconds: no second check
    assert ollama.sent == []
    clock.now += 30
    model.tick()
    assert ollama.sent == [{"model": "gemma4:12b", "keep_alive": -1, "options": {"num_ctx": 8192}}]


def test_does_not_restore_while_other_work_holds_the_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama = FakeOllama([], {"gemma4:12b": 8 * GIB})
    clock, free = Clock(), [6 * GIB]
    model = keeper(monkeypatch, ollama, free, clock)
    for _ in range(5):
        model.tick()
        clock.now += 30
    assert ollama.sent == []


def test_yields_to_gpu_pressure_and_returns_afterwards(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama = FakeOllama(["gemma4:12b", "nomic-embed-text:v1.5"], {"gemma4:12b": 8 * GIB})
    clock, free = Clock(), [GIB]
    model = keeper(monkeypatch, ollama, free, clock)
    model.tick()
    assert ollama.sent == [{"model": "gemma4:12b", "keep_alive": 0}]
    assert ollama.resident == ["nomic-embed-text:v1.5"]
    free[0] = 13 * GIB  # the other workload finished
    for _ in range(2):
        clock.now += 30
        model.tick()
    assert ollama.sent[-1]["keep_alive"] == -1
    assert "gemma4:12b" in ollama.resident


def host_keeper(
    monkeypatch: pytest.MonkeyPatch,
    ollama: FakeOllama,
    free: list[int],
    host: list[int],
    clock: Clock,
) -> OllamaDefaultModel:
    model = OllamaDefaultModel(
        "gemma4:12b",
        num_ctx=8192,
        check_seconds=30,
        yield_free_bytes=int(1.5 * GIB),
        restore_headroom_bytes=2 * GIB,
        restore_stable_checks=2,
        yield_host_available_bytes=8 * GIB,
        restore_host_available_bytes=12 * GIB,
        host_yield_hold_seconds=600,
        sample=lambda: {"free_vram_bytes": free[0]},
        host_sample=lambda: host[0],
        clock=clock,
    )
    monkeypatch.setattr(model, "_request", ollama.request)
    return model


def test_yields_to_host_memory_pressure_while_the_gpu_has_room(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ollama = FakeOllama(["gemma4:12b"], {"gemma4:12b": 8 * GIB})
    clock, free, host = Clock(), [6 * GIB], [12 * GIB]
    model = host_keeper(monkeypatch, ollama, free, host, clock)
    model.tick()
    assert ollama.sent == []  # 12 GiB available: above the yield threshold
    host[0] = 5 * GIB  # another workload claims host RAM
    clock.now += 30
    model.tick()
    assert ollama.sent == [{"model": "gemma4:12b", "keep_alive": 0}]
    assert ollama.resident == []


def test_restores_only_once_host_memory_is_back_above_the_restore_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ollama = FakeOllama([], {"gemma4:12b": 8 * GIB})
    clock, free, host = Clock(), [14 * GIB], [10 * GIB]
    model = host_keeper(monkeypatch, ollama, free, host, clock)
    for _ in range(4):  # GPU has room, host is between the thresholds: no flapping reload
        model.tick()
        clock.now += 30
    assert ollama.sent == []
    host[0] = 20 * GIB  # 12 GiB remain once the 8 GiB model is loaded
    for _ in range(2):
        model.tick()
        clock.now += 30
    assert ollama.sent == [{"model": "gemma4:12b", "keep_alive": -1, "options": {"num_ctx": 8192}}]


def test_does_not_restore_when_loading_would_drop_the_host_under_the_yield_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # GPU Node on 2026-11-20: about 14 GiB available without the model, and the loaded model takes
    # about 8.5 GiB of host RAM. Restoring at 14 GiB left 5.5 GiB and the next check unloaded it.
    ollama = FakeOllama([], {"gemma4:12b": 8 * GIB})
    clock, free, host = Clock(), [14 * GIB], [14 * GIB]
    model = host_keeper(monkeypatch, ollama, free, host, clock)
    for _ in range(40):  # twenty minutes, well past the hold
        model.tick()
        clock.now += 30
    assert ollama.sent == []


def test_a_measured_host_cost_above_the_stored_size_raises_the_restore_bar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ollama = FakeOllama([], {"gemma4:12b": 8 * GIB})
    clock, free, host = Clock(), [14 * GIB], [21 * GIB]
    model = host_keeper(monkeypatch, ollama, free, host, clock)
    for _ in range(2):
        model.tick()
        clock.now += 30
    assert ollama.sent[-1]["keep_alive"] == -1
    host[0] = 11 * GIB  # the load took 10 GiB of host RAM, more than the stored 8 GiB
    model.tick()  # resident, 11 GiB: above the yield threshold, so it stays
    assert len(ollama.sent) == 1
    ollama.resident.clear()  # unloaded elsewhere (a Portfolio restart, an operator)
    host[0] = 21 * GIB  # 21 - 8 would pass, 21 - 10 does not
    for _ in range(4):
        clock.now += 30
        model.tick()
    assert len(ollama.sent) == 1
    host[0] = 22 * GIB
    for _ in range(2):
        clock.now += 30
        model.tick()
    assert ollama.sent[-1]["keep_alive"] == -1


def test_an_implausible_host_drop_is_not_learned(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama = FakeOllama([], {"gemma4:12b": 8 * GIB})
    clock, free, host = Clock(), [14 * GIB], [40 * GIB]
    model = host_keeper(monkeypatch, ollama, free, host, clock)
    for _ in range(2):
        model.tick()
        clock.now += 30
    host[0] = 15 * GIB  # a 25 GiB drop: another workload started during the load
    model.tick()
    ollama.resident.clear()
    host[0] = 20 * GIB  # judged on the stored 8 GiB, not on 25 GiB
    for _ in range(2):
        clock.now += 30
        model.tick()
    assert ollama.sent[-1]["keep_alive"] == -1
    assert len(ollama.sent) == 2


def test_after_a_host_yield_the_model_stays_out_for_the_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ollama = FakeOllama(["gemma4:12b"], {"gemma4:12b": 8 * GIB})
    clock, free, host = Clock(), [14 * GIB], [6 * GIB]
    model = host_keeper(monkeypatch, ollama, free, host, clock)
    model.tick()
    assert ollama.sent == [{"model": "gemma4:12b", "keep_alive": 0}]
    host[0] = 21 * GIB  # memory back above the restore threshold right away
    for _ in range(18):  # nine minutes: still inside the ten-minute hold
        clock.now += 30
        model.tick()
    assert len(ollama.sent) == 1
    for _ in range(3):
        clock.now += 30
        model.tick()
    assert ollama.sent[-1]["keep_alive"] == -1


def test_host_thresholds_must_leave_a_gap() -> None:
    with pytest.raises(ValueError):
        OllamaDefaultModel(
            "gemma4:12b", num_ctx=8192, check_seconds=30, yield_free_bytes=0,
            restore_headroom_bytes=0, restore_stable_checks=1,
            yield_host_available_bytes=8 * GIB, restore_host_available_bytes=8 * GIB,
        )


def test_an_unreadable_host_sample_never_escapes_the_worker_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = Clock()
    model = host_keeper(monkeypatch, FakeOllama(["gemma4:12b"], {}), [14 * GIB], [0], clock)

    def unreadable() -> int:
        raise OSError("no /proc/meminfo")

    monkeypatch.setattr(model, "_host_sample", unreadable)
    model.tick()


def test_host_available_bytes_reads_memavailable(tmp_path: Path) -> None:
    from modelforge_runtime_worker.default_model import host_available_bytes

    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 65536000 kB\nMemAvailable: 13783248 kB\n", encoding="ascii")
    assert host_available_bytes(str(meminfo)) == 13783248 * 1024


def test_an_underreported_residency_does_not_cause_a_reload_into_a_full_gpu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class UnderReporting(FakeOllama):
        def request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            if path == "/api/ps":  # Ollama 0.40.8 reports 1.3 GB for a model that uses 9.3 GB
                reported = int(1.3 * GIB)
                return {"models": [{"name": name, "size_vram": reported} for name in self.resident]}
            return super().request(path, payload)

    ollama = UnderReporting(["gemma4:12b"], {"gemma4:12b": 8 * GIB})
    clock, free = Clock(), [GIB]
    model = keeper(monkeypatch, ollama, free, clock)
    model.tick()  # yields: only 1 GiB free
    assert ollama.sent == [{"model": "gemma4:12b", "keep_alive": 0}]
    free[0] = 6 * GIB  # enough for the reported 1.3 GB, not for the real ~10.8 GB
    for _ in range(4):
        clock.now += 30
        model.tick()
    assert len(ollama.sent) == 1


def test_make_room_unloads_only_the_default_when_it_is_in_the_way(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approved = "modelforge-" + "a" * 64 + ":approved"
    ollama = FakeOllama(["gemma4:12b", "nomic-embed-text:v1.5"], {approved: 3 * GIB})
    clock, free = Clock(), [5 * GIB]
    model = keeper(monkeypatch, ollama, free, clock)
    model.make_room(model.required_bytes(approved))
    assert ollama.sent == [{"model": "gemma4:12b", "keep_alive": 0}]
    assert ollama.resident == ["nomic-embed-text:v1.5"]
    # The following load is not interrupted by an immediate restore.
    free[0] = 14 * GIB
    model.tick()
    assert len(ollama.sent) == 1


def test_make_room_keeps_the_default_when_both_fit(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama = FakeOllama(["gemma4:12b"], {})
    clock, free = Clock(), [8 * GIB]
    model = keeper(monkeypatch, ollama, free, clock)
    model.make_room(4 * GIB)
    assert ollama.sent == []


def test_ollama_failures_never_escape_the_worker_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    model = keeper(monkeypatch, FakeOllama([], {}), [14 * GIB], clock)

    def unavailable(path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        raise ProbeFailure("RUNTIME_UNAVAILABLE", "local Ollama request failed")

    monkeypatch.setattr(model, "_request", unavailable)
    model.tick()
    model.make_room(GIB)


def test_serving_load_lets_the_default_model_make_room_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from modelforge_runtime_worker.contracts import AgentServingJobLease
    from modelforge_runtime_worker.serving import ServingEngine
    from tests.test_ollama_assistant import profile
    from tests.test_worker import serving_lease_payload

    order: list[str] = []

    class Adapter:
        def inspect_support(self, lease: dict[str, Any]) -> None:
            pass

        def prepare(self) -> None:
            order.append("prepare")

        def start(self, model_path: Path, selected: dict[str, Any]) -> None:
            order.append("start")
            raise ProbeFailure("MODEL_LOAD_FAILED", "stop after start")

        def stop(self) -> None:
            pass

        def unload(self) -> None:
            pass

    raw = serving_lease_payload()
    raw.update(
        capability="assistant.ops", artifact_root=str(tmp_path), artifact_relative_path="model",
        runtime_profile=profile(), embedding_space_id=None, expected_dimension=None,
    )
    (tmp_path / "model").mkdir()
    engine = ServingEngine(
        tmp_path, reclaim_tolerance_bytes=0,
        before_ollama_load=lambda selected: order.append("make_room"),
    )
    monkeypatch.setattr("modelforge_runtime_worker.serving.adapter_for", lambda name: Adapter())
    monkeypatch.setattr("modelforge_runtime_worker.serving.verify_artifacts", lambda *args: None)
    with pytest.raises(ProbeFailure):
        engine._load(AgentServingJobLease.model_validate(raw))
    assert order == ["prepare", "make_room", "start"]


def demanding_keeper(
    monkeypatch: pytest.MonkeyPatch,
    ollama: FakeOllama,
    free: list[int],
    clock: Clock,
    demand: list[ExternalDemand],
) -> OllamaDefaultModel:
    model = OllamaDefaultModel(
        "gemma4:12b",
        num_ctx=8192,
        check_seconds=30,
        yield_free_bytes=int(1.5 * GIB),
        restore_headroom_bytes=2 * GIB,
        restore_stable_checks=2,
        sample=lambda: {"free_vram_bytes": free[0]},
        external_demand=lambda: demand[0],
        clock=clock,
    )
    monkeypatch.setattr(model, "_request", ollama.request)
    return model


def test_a_queued_allocation_makes_the_resident_default_yield_despite_free_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ollama = FakeOllama(["gemma4:12b", "other-app:latest"], {"gemma4:12b": 8 * GIB})
    clock, free, demand = Clock(), [5 * GIB], [ExternalDemand(queued=1)]
    model = demanding_keeper(monkeypatch, ollama, free, clock, demand)
    model.tick()
    assert ollama.sent == [{"model": "gemma4:12b", "keep_alive": 0}]
    assert ollama.resident == ["other-app:latest"]


def test_the_default_stays_out_while_an_allocation_is_queued_or_granted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ollama = FakeOllama([], {"gemma4:12b": 8 * GIB})
    clock, free, demand = Clock(), [20 * GIB], [ExternalDemand(queued=1)]
    model = demanding_keeper(monkeypatch, ollama, free, clock, demand)
    for state in (ExternalDemand(queued=1), ExternalDemand(granted=1), ExternalDemand(1, 1)):
        demand[0] = state
        for _ in range(4):
            model.tick()
            clock.now += 30
    assert ollama.sent == []


def test_a_granted_allocation_does_not_evict_a_default_that_fits_beside_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ollama = FakeOllama(["gemma4:12b"], {"gemma4:12b": 8 * GIB})
    clock, free, demand = Clock(), [5 * GIB], [ExternalDemand(granted=1)]
    model = demanding_keeper(monkeypatch, ollama, free, clock, demand)
    model.tick()
    assert ollama.sent == []
    assert ollama.resident == ["gemma4:12b"]


def test_after_the_demand_ends_the_default_returns_after_the_usual_stable_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ollama = FakeOllama([], {"gemma4:12b": 8 * GIB})
    clock, free, demand = Clock(), [20 * GIB], [ExternalDemand(granted=1)]
    model = demanding_keeper(monkeypatch, ollama, free, clock, demand)
    model.tick()  # the hold does not count towards the stable checks
    clock.now += 30
    demand[0] = ExternalDemand()
    model.tick()
    assert ollama.sent == []
    clock.now += 30
    model.tick()
    assert ollama.sent == [{"model": "gemma4:12b", "keep_alive": -1, "options": {"num_ctx": 8192}}]


def test_empty_demand_keeps_the_portfolio_default_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama = FakeOllama(["gemma4:12b"], {"gemma4:12b": 8 * GIB})
    clock, free, demand = Clock(), [5 * GIB], [ExternalDemand()]
    model = demanding_keeper(monkeypatch, ollama, free, clock, demand)
    for _ in range(3):
        model.tick()
        clock.now += 30
    assert ollama.sent == []
    assert ollama.resident == ["gemma4:12b"]


def test_a_failing_demand_source_leaves_the_keeper_on_its_memory_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail() -> ExternalDemand:
        raise ProbeFailure("RUNTIME_UNAVAILABLE", "control plane unavailable")

    ollama = FakeOllama([], {"gemma4:12b": 8 * GIB})
    clock = Clock()
    model = OllamaDefaultModel(
        "gemma4:12b",
        num_ctx=8192,
        check_seconds=30,
        yield_free_bytes=int(1.5 * GIB),
        restore_headroom_bytes=2 * GIB,
        restore_stable_checks=2,
        sample=lambda: {"free_vram_bytes": 14 * GIB},
        external_demand=fail,
        clock=clock,
    )
    monkeypatch.setattr(model, "_request", ollama.request)
    model.tick()
    clock.now += 30
    model.tick()
    assert ollama.sent == [{"model": "gemma4:12b", "keep_alive": -1, "options": {"num_ctx": 8192}}]


def test_one_check_asks_ollama_for_its_stored_models_once(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama = FakeOllama(resident=[], stored={"gemma4:12b": 8 * GIB})
    paths: list[str] = []
    original = ollama.request

    def counting(path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        paths.append(path)
        return original(path, payload)

    clock = Clock()
    model = keeper(monkeypatch, ollama, [16 * GIB], clock)
    monkeypatch.setattr(model, "_request", counting)
    model.tick()
    assert paths.count("/api/tags") == 1
    clock.now += 30
    model.tick()
    assert paths.count("/api/tags") == 2


def test_an_empty_default_model_disables_the_keeper(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compose passes an unset model as an empty string; that must disable the keeper, not crash."""
    from modelforge_runtime_worker.settings import RuntimeWorkerSettings

    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_DEFAULT_MODEL", "")
    settings = RuntimeWorkerSettings(_env_file=None)
    assert settings.ollama_default_model is None
    keeper = OllamaDefaultModel(
        settings.ollama_default_model,
        num_ctx=8192,
        check_seconds=30,
        yield_free_bytes=0,
        restore_headroom_bytes=0,
        restore_stable_checks=1,
    )
    assert keeper.enabled is False
