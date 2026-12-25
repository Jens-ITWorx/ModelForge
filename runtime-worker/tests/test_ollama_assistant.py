from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from urllib.request import ProxyHandler

import pytest

from modelforge_runtime_worker.ollama_assistant import OllamaAssistantAdapter
from modelforge_runtime_worker.probe import ProbeFailure


def profile() -> dict:
    return {
        "adapter": "ollama",
        "trust_remote_code": False,
        "network_egress": False,
        "device_policy": "cuda_required",
        "max_sequence_length": 4096,
        "artifact_sha256": "b" * 64,
        "launch_parameters": {"ollama_model": "gpt-oss:20b", "ollama_manifest_digest": "a" * 64},
    }


def test_missing_or_untrusted_origin_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    for origin in (
        "",
        "https://public.example",
        "http://user:secret@ollama:11434",
        "http://ollama:11434/path",
    ):
        monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", origin)
        with pytest.raises(ProbeFailure):
            OllamaAssistantAdapter().prepare()


def test_environment_proxy_cannot_receive_local_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://outside.example:8080")
    monkeypatch.setenv("HTTPS_PROXY", "http://outside.example:8080")
    monkeypatch.setenv("ALL_PROXY", "http://outside.example:8080")
    adapter = OllamaAssistantAdapter()
    assert not any(
        isinstance(handler, ProxyHandler) and handler.proxies
        for handler in adapter._opener.handlers
    )


def test_digest_drift_is_rejected_before_inference(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "http://ollama:11434")
    adapter = OllamaAssistantAdapter()
    adapter.prepare()
    adapter.profile = profile()
    monkeypatch.setattr(
        adapter,
        "_request",
        lambda path, payload=None: {"models": [{"name": "gpt-oss:20b", "digest": "c" * 64}]},
    )
    with pytest.raises(ProbeFailure) as raised:
        adapter._assert_identity()
    assert raised.value.code == "MODEL_IDENTITY_CHANGED"


def test_manifest_requires_the_exact_verified_weight(tmp_path: Path) -> None:
    manifest = {
        "layers": [
            {"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:" + "b" * 64}
        ]
    }
    raw = json.dumps(manifest).encode()
    (tmp_path / "ollama-manifest.json").write_bytes(raw)
    selected = profile()
    selected["launch_parameters"]["ollama_manifest_digest"] = hashlib.sha256(raw).hexdigest()
    adapter = OllamaAssistantAdapter()
    adapter._verify_manifest(tmp_path, selected)
    selected["artifact_sha256"] = "c" * 64
    with pytest.raises(ProbeFailure) as raised:
        adapter._verify_manifest(tmp_path, selected)
    assert raised.value.code == "MODEL_IDENTITY_CHANGED"


def test_residency_sample_records_actual_ollama_size_for_gpu_qualification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = OllamaAssistantAdapter()
    adapter.profile = profile()
    monkeypatch.setattr(
        "modelforge_runtime_worker.ollama_assistant.gpu_sample",
        lambda: {"gpu_uuid": "GPU-test", "used_vram_bytes": 3000},
    )
    monkeypatch.setattr(adapter, "_request", lambda path: {"models": [{
        "name": "gpt-oss:20b", "digest": "a" * 64, "size": 2000, "size_vram": 2000,
    }]})
    sample = adapter._sample()
    assert sample["used_vram_bytes"] == 3000
    assert sample["process_used_vram_bytes"] == 2000
    assert sample["resident_model_size_bytes"] == 2000
    assert sample["process_vram_source"] == "dedicated_ollama_reported_residency"


@pytest.mark.parametrize("parameters,expected_think", [
    ({}, "low"), ({"ollama_think": False}, False), ({"ollama_think": True}, True),
    ({"ollama_think": "low"}, "low"), ({"ollama_think": "medium"}, "medium"),
    ({"ollama_think": "high"}, "high"),
])
def test_output_has_no_reasoning_and_has_usage(
    monkeypatch: pytest.MonkeyPatch, parameters: dict, expected_think: bool | str,
) -> None:
    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "http://ollama:11434")
    adapter = OllamaAssistantAdapter()
    adapter.prepare()
    adapter.profile = profile()
    adapter.profile["launch_parameters"].update(parameters)
    adapter.model = object()
    monkeypatch.setattr(adapter, "_assert_identity", lambda **_: None)
    monkeypatch.setattr(adapter, "_sample", lambda: {"used_vram_bytes": 123})
    sent = []

    def request(path, payload=None):
        sent.append((path, payload))
        return {
            "done": True,
            "message": {"content": "Het platform is gezond.", "thinking": "private chain"},
            "prompt_eval_count": 7,
            "eval_count": 5,
        }

    monkeypatch.setattr(adapter, "_request", request)
    output = adapter.invoke_modality(
        {
            "messages": [{"role": "user", "content": "status?"}],
            "max_output_tokens": 32,
            "temperature": 0,
        }
    )
    assert output["content"] == "Het platform is gezond."
    assert output["usage"] == {"input_tokens": 7, "output_tokens": 5}
    assert "thinking" not in output
    assert sent[0][1]["stream"] is False
    assert sent[0][1]["think"] == expected_think
    assert type(sent[0][1]["think"]) is type(expected_think)
    assert sent[0][1]["options"]["num_predict"] == 32


@pytest.mark.parametrize("think", [False, True, "low", "medium", "high"])
def test_worker_accepts_only_explicit_supported_thinking_modes(think: bool | str) -> None:
    selected = profile()
    selected["launch_parameters"]["ollama_model"] = "modelforge-" + "a" * 64 + ":approved"
    selected["launch_parameters"]["ollama_think"] = think
    OllamaAssistantAdapter().inspect_support({
        "runtime_profile": selected, "runtime_environment": {"runtime_version": "0.13.0"},
    })


@pytest.mark.parametrize("think", [0, 1, 0.0, 1.0, "false", "true", "unknown", "", None, [], {}])
def test_worker_rejects_coerced_or_unknown_thinking_modes(think: object) -> None:
    selected = profile()
    selected["launch_parameters"]["ollama_model"] = "modelforge-" + "a" * 64 + ":approved"
    selected["launch_parameters"]["ollama_think"] = think
    with pytest.raises(ProbeFailure) as raised:
        OllamaAssistantAdapter().inspect_support({
            "runtime_profile": selected, "runtime_environment": {"runtime_version": "0.13.0"},
        })
    assert raised.value.code == "RUNTIME_INCOMPATIBLE"


def test_probe_failure_always_releases_external_residency(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from modelforge_runtime_worker.probe import run_sentence_transformers_probe
    from tests.test_worker import lease_payload

    class FailingAdapter:
        load_time_ms = 1
        released = False

        def inspect_support(self, lease):
            pass

        def prepare(self):
            pass

        def start(self, model_path, selected):
            pass

        def probe(self, text):
            raise ProbeFailure("INVALID_OUTPUT", "invalid health output")

        def stop(self):
            pass

        def unload(self):
            self.released = True

    adapter = FailingAdapter()
    monkeypatch.setattr("modelforge_runtime_worker.adapters.adapter_for", lambda name: adapter)
    with pytest.raises(ProbeFailure):
        run_sentence_transformers_probe(tmp_path, lease_payload())
    assert adapter.released is True


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_serving_health_failure_reclaims_or_retains_owned_adapter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cleanup_fails: bool
) -> None:
    from modelforge_runtime_worker.contracts import AgentServingJobLease
    from modelforge_runtime_worker.serving import ServingEngine
    from tests.test_worker import serving_lease_payload

    class FailingAdapter:
        def inspect_support(self, lease):
            pass

        def prepare(self):
            pass

        def start(self, model_path, selected):
            pass

        def probe(self, text):
            raise ProbeFailure("INVALID_OUTPUT", "invalid health output")

        def stop(self):
            pass

        def unload(self):
            if cleanup_fails:
                raise ProbeFailure("GPU_MEMORY_NOT_RECLAIMED", "still resident")

    adapter = FailingAdapter()
    raw = serving_lease_payload()
    raw.update(
        capability="assistant.ops",
        artifact_root=str(tmp_path),
        artifact_relative_path="model",
        embedding_space_id=None,
        expected_dimension=None,
    )
    (tmp_path / "model").mkdir()
    engine = ServingEngine(tmp_path, reclaim_tolerance_bytes=0)
    monkeypatch.setattr("modelforge_runtime_worker.serving.adapter_for", lambda name: adapter)
    lease = AgentServingJobLease.model_validate(raw)
    with pytest.raises(ProbeFailure) as raised:
        engine._load(lease)
    assert not engine.slots
    assert (lease.deployment_id in engine._failed_adapters) is cleanup_fails
    assert raised.value.code == ("RESIDENCY_UNCERTAIN" if cleanup_fails else "INVALID_OUTPUT")
    if cleanup_fails:
        report = engine.state_report()
        assert report.deployment_id == lease.deployment_id
        assert report.residencies[0].state == "failed"
        assert (
            report.residencies[0].runtime_profile_id == lease.runtime_profile["id"]
            or str(report.residencies[0].runtime_profile_id) == lease.runtime_profile["id"]
        )
        monkeypatch.setattr(adapter, "unload", lambda: None)
        monkeypatch.setattr(
            "modelforge_runtime_worker.serving.gpu_sample", lambda: {"used_vram_bytes": 0}
        )
        assert engine._unload(lease)[0]["reclaimed"] is True
        assert not engine._failed_adapters and not engine.state_report().residencies


def test_cold_old_deployment_cannot_unload_same_alias_owned_by_production(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from modelforge_runtime_worker.contracts import AgentServingJobLease
    from modelforge_runtime_worker.serving import ResidentSlot, ServingEngine
    from tests.test_worker import serving_lease_payload

    raw = serving_lease_payload("unload")
    raw.update(
        capability="assistant.ops",
        artifact_root=str(tmp_path),
        runtime_profile=profile(),
        embedding_space_id=None,
        expected_dimension=None,
    )
    lease = AgentServingJobLease.model_validate(raw)
    engine = ServingEngine(tmp_path, reclaim_tolerance_bytes=0)
    production_id = uuid.uuid4()
    engine.slots[production_id] = ResidentSlot(
        deployment_id=production_id,
        adapter=SimpleNamespace(profile=profile()),
        artifact_set_id=lease.artifact_set_id,
        runtime_profile_id=str(uuid.uuid4()),
        runtime_environment_fingerprint="a" * 64,
        revision_sha="b" * 64,
    )
    with pytest.raises(ProbeFailure) as raised:
        engine._unload(lease)
    assert raised.value.code == "RESIDENCY_CONFLICT"
    assert production_id in engine.slots


def _shared_ollama(
    monkeypatch: pytest.MonkeyPatch, adapter: OllamaAssistantAdapter, resident: list
) -> list:
    """A shared Ollama with another application's model; records the requests the adapter sends."""
    sent: list = []
    timeouts = adapter.generate_timeouts = []  # type: ignore[attr-defined]
    monkeypatch.setattr(adapter, "_verify_manifest", lambda path, selected: None)
    monkeypatch.setattr(adapter, "_assert_identity", lambda **_: None)
    monkeypatch.setattr(
        "modelforge_runtime_worker.ollama_assistant.gpu_sample",
        lambda: {"gpu_uuid": "GPU-test", "used_vram_bytes": 12000},
    )
    own = {"name": "gpt-oss:20b", "digest": "a" * 64, "size": 2000, "size_vram": 2000}

    def request(path: str, payload: dict | None = None, timeout: float = 55) -> dict:
        if path == "/api/generate":
            sent.append(payload)
            timeouts.append(timeout)
            if payload and payload.get("keep_alive") == 0:
                resident[:] = [item for item in resident if item["name"] != own["name"]]
            elif all(item["name"] != own["name"] for item in resident):
                resident.append(own)
            return {}
        return {"models": list(resident)}

    monkeypatch.setattr(adapter, "_request", request)
    return sent


OTHER_APPLICATION_MODEL = {
    "name": "gemma4:12b", "digest": "d" * 64, "size": 8000, "size_vram": 8000,
}


def test_shared_ollama_loads_beside_other_models_with_bounded_keep_alive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from modelforge_runtime_worker.ollama_assistant import OLLAMA_KEEP_ALIVE

    adapter = OllamaAssistantAdapter()
    sent = _shared_ollama(monkeypatch, adapter, [OTHER_APPLICATION_MODEL])
    adapter.start(tmp_path, profile())
    assert sent[0]["keep_alive"] == OLLAMA_KEEP_ALIVE
    assert OLLAMA_KEEP_ALIVE != -1
    assert adapter.loaded["process_used_vram_bytes"] == 2000


def test_loading_the_alias_may_outlast_the_ordinary_request_bound(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A 12B model loads cold in more than 55 s; the load gets its own bound below the 120 s
    non-chat job lease, while unload keeps the ordinary request bound."""
    from modelforge_runtime_worker.ollama_assistant import OLLAMA_LOAD_TIMEOUT_SECONDS

    adapter = OllamaAssistantAdapter()
    _shared_ollama(monkeypatch, adapter, [OTHER_APPLICATION_MODEL])
    adapter.start(tmp_path, profile())
    adapter.stop()
    adapter.unload()
    assert adapter.generate_timeouts == [OLLAMA_LOAD_TIMEOUT_SECONDS, 55]  # type: ignore[attr-defined]
    assert 55 < OLLAMA_LOAD_TIMEOUT_SECONDS < 330


def test_shared_ollama_refuses_an_approved_alias_that_is_already_resident(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adapter = OllamaAssistantAdapter()
    own = {"name": "gpt-oss:20b", "digest": "a" * 64, "size": 2000, "size_vram": 2000}
    sent = _shared_ollama(monkeypatch, adapter, [OTHER_APPLICATION_MODEL, own])
    with pytest.raises(ProbeFailure) as raised:
        adapter.start(tmp_path, profile())
    assert raised.value.code == "RESIDENCY_OWNERSHIP_UNKNOWN"
    assert sent == []


@pytest.mark.parametrize("own_resident", [False, True])
def test_failed_probe_cleanup_only_reclaims_its_own_alias(
    monkeypatch: pytest.MonkeyPatch, own_resident: bool
) -> None:
    adapter = OllamaAssistantAdapter()
    own = {"name": "gpt-oss:20b", "digest": "a" * 64, "size": 2000, "size_vram": 2000}
    resident = [OTHER_APPLICATION_MODEL, own] if own_resident else [OTHER_APPLICATION_MODEL]
    sent = _shared_ollama(monkeypatch, adapter, resident)
    adapter.cleanup_failed_probe(profile())
    assert [payload["keep_alive"] for payload in sent] == ([0] if own_resident else [])
    assert resident == [OTHER_APPLICATION_MODEL]


def test_unload_after_ollama_dropped_the_alias_does_not_reload_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """After an Ollama restart the owned alias is gone; unload must confirm that, not reload it."""
    adapter = OllamaAssistantAdapter()
    resident = [OTHER_APPLICATION_MODEL]
    sent = _shared_ollama(monkeypatch, adapter, resident)
    adapter.start(tmp_path, profile())
    resident[:] = [OTHER_APPLICATION_MODEL]
    sent.clear()
    adapter.stop()
    adapter.unload()
    assert sent == []
    assert resident == [OTHER_APPLICATION_MODEL]
    assert adapter._owns_residency is False and adapter.model is None


@pytest.mark.parametrize("suffix", [":approved", "-fast:approved", "-general2:approved"])
def test_worker_accepts_the_digest_alias_with_an_optional_label(suffix: str) -> None:
    selected = profile()
    selected["launch_parameters"]["ollama_model"] = "modelforge-" + "a" * 64 + suffix
    OllamaAssistantAdapter().inspect_support({
        "runtime_profile": selected, "runtime_environment": {"runtime_version": "0.13.0"},
    })


@pytest.mark.parametrize(
    "alias",
    [
        "modelforge-" + "b" * 64 + ":approved",
        "modelforge-" + "a" * 64 + "-Fast:approved",
        "modelforge-" + "a" * 64 + "-1fast:approved",
        "modelforge-" + "a" * 64 + "-fast:latest",
        "modelforge-" + "a" * 64 + "--fast:approved",
        "modelforge-" + "a" * 64 + "-" + "f" * 25 + ":approved",
        "qwen3.5:4b",
    ],
)
def test_worker_rejects_aliases_outside_the_digest_pattern(alias: str) -> None:
    selected = profile()
    selected["launch_parameters"]["ollama_model"] = alias
    with pytest.raises(ProbeFailure) as raised:
        OllamaAssistantAdapter().inspect_support({
            "runtime_profile": selected, "runtime_environment": {"runtime_version": "0.13.0"},
        })
    assert raised.value.code == "RUNTIME_INCOMPATIBLE"


@pytest.mark.parametrize("own_resident", [False, True])
def test_a_deployment_approved_on_an_older_ollama_can_still_be_released(
    monkeypatch: pytest.MonkeyPatch, own_resident: bool
) -> None:
    """After an Ollama upgrade the old version check made every unload fail, so a failed residency
    could never return to cold. Releasing skips the version check; loading still requires it."""
    adapter = OllamaAssistantAdapter()
    adapter.expected_version = "0.40.8"
    own = {"name": "gpt-oss:20b", "digest": "a" * 64, "size": 2000, "size_vram": 2000}
    resident = [OTHER_APPLICATION_MODEL, own] if own_resident else [OTHER_APPLICATION_MODEL]
    sent: list = []

    def request(path: str, payload: dict | None = None, timeout: float = 55) -> dict:
        if path == "/api/version":
            return {"version": "0.40.24"}
        if path == "/api/generate":
            sent.append(payload)
            if payload and payload.get("keep_alive") == 0:
                resident[:] = [item for item in resident if item["name"] != own["name"]]
            return {}
        return {"models": list(resident)}

    monkeypatch.setattr(adapter, "_request", request)
    adapter.cleanup_failed_probe(profile())
    assert [payload["keep_alive"] for payload in sent] == ([0] if own_resident else [])
    assert resident == [OTHER_APPLICATION_MODEL]

    with pytest.raises(ProbeFailure) as raised:
        adapter._assert_identity()
    assert raised.value.code == "RUNTIME_IDENTITY_CHANGED"


def test_release_never_unloads_a_same_named_alias_with_another_manifest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = OllamaAssistantAdapter()
    adapter.expected_version = "0.40.8"
    foreign = {"name": "gpt-oss:20b", "digest": "e" * 64, "size": 2000, "size_vram": 2000}
    sent: list = []

    def request(path: str, payload: dict | None = None, timeout: float = 55) -> dict:
        if path == "/api/generate":
            sent.append(payload)
            return {}
        return {"models": [foreign]}

    monkeypatch.setattr(adapter, "_request", request)
    with pytest.raises(ProbeFailure) as raised:
        adapter.cleanup_failed_probe(profile())
    assert raised.value.code == "MODEL_IDENTITY_CHANGED"
    assert sent == []
