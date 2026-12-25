from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from modelforge_runtime_worker import ollama_assistant
from modelforge_runtime_worker.ollama_assistant import (
    OLLAMA_CHAT_TIMEOUT_SECONDS,
    OllamaAssistantAdapter,
)
from modelforge_runtime_worker.probe import ProbeFailure

CALL_ID = re.compile(r"call_[0-9a-f]{8}_[0-9]+")
TOOL = {
    "type": "function",
    "function": {
        "name": "service_status",
        "description": "Status van een dienst",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}},
    },
}


def chat_payload(
    content: str = "Zeg hallo",
    *,
    messages: list[dict[str, Any]] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": "chat",
        "messages": [{"role": "user", "content": content}] if messages is None else messages,
        "tools": None,
        "tool_choice": None,
        "response_format": None,
        "temperature": None,
        "top_p": None,
        "max_tokens": 256,
        "stop": None,
        "stream": False,
    }
    payload.update(fields)
    return payload


def ops_payload() -> dict[str, Any]:
    return {
        "messages": [{"role": "user", "content": "status?"}],
        "max_output_tokens": 32,
        "temperature": 0,
    }


def chat_profile() -> dict[str, Any]:
    return {
        "adapter": "ollama",
        "trust_remote_code": False,
        "network_egress": False,
        "device_policy": "cuda_required",
        "max_sequence_length": 8192,
        "artifact_sha256": "b" * 64,
        "launch_parameters": {
            "ollama_model": "modelforge-" + "a" * 64 + ":approved",
            "ollama_manifest_digest": "a" * 64,
        },
    }


class Calls:
    """Counts identity checks; compares equal to an int."""

    def __init__(self) -> None:
        self.count = 0

    def __eq__(self, other: object) -> bool:
        return self.count == other

    def __repr__(self) -> str:
        return f"Calls({self.count})"


class FakeOllama:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.paths: list[tuple[str, str, float | None]] = []
        self.identity = Calls()
        self.reply: dict[str, Any] = {
            "done": True,
            "done_reason": "stop",
            "message": {"role": "assistant", "content": "Klaar."},
            "prompt_eval_count": 12,
            "eval_count": 3,
        }
        self.chunks: list[dict[str, Any]] = []

    def request(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
        chat: bool = False,
    ) -> dict[str, Any]:
        self.paths.append(("request", path, timeout))
        if path == "/api/chat" and payload is not None:
            self.sent.append(payload)
            return self.reply
        return {}

    def stream(self, path: str, payload: dict[str, Any]) -> Any:
        self.paths.append(("stream", path, None))
        self.sent.append(payload)
        yield from self.chunks

    def assert_identity(self) -> None:
        self.identity.count += 1


@pytest.fixture
def fake() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch, fake: FakeOllama) -> OllamaAssistantAdapter:
    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "http://ollama:11434")
    selected = OllamaAssistantAdapter()
    selected.prepare()
    selected.profile = chat_profile()
    selected.model = object()
    monkeypatch.setattr(selected, "_request", fake.request)
    monkeypatch.setattr(selected, "_request_stream", fake.stream)
    monkeypatch.setattr(selected, "_assert_identity", fake.assert_identity)
    monkeypatch.setattr(selected, "_sample", lambda: {"used_vram_bytes": 123})
    return selected


@pytest.fixture
def sent(fake: FakeOllama) -> list[dict[str, Any]]:
    return fake.sent


@pytest.fixture
def identity_calls(fake: FakeOllama) -> Calls:
    return fake.identity


@pytest.fixture
def ollama_reply_with_tool_call(fake: FakeOllama) -> None:
    fake.reply = {
        "done": True,
        "done_reason": "stop",
        "message": {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": "service_status", "arguments": {"name": "mediarr"}}}
            ],
        },
        "prompt_eval_count": 40,
        "eval_count": 9,
    }


@pytest.fixture
def ollama_stream(fake: FakeOllama) -> None:
    fake.chunks = [
        {"message": {"role": "assistant", "content": "", "thinking": "privé"}, "done": False},
        {"message": {"role": "assistant", "content": "Hallo"}, "done": False},
        {"message": {"role": "assistant", "content": " daar"}, "done": False},
        {
            "message": {"role": "assistant", "content": ""},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 10,
            "eval_count": 2,
        },
    ]


# --- brief tests -------------------------------------------------------------------------------


def test_chat_sends_tools_format_and_context(adapter, sent):
    adapter.invoke_chat(chat_payload(tools=[TOOL], response_format={"type": "json_object"}))
    assert sent[-1]["tools"] == [TOOL] and sent[-1]["format"] == "json"
    assert sent[-1]["options"]["num_ctx"] == 8192 and sent[-1]["think"] is False


def test_tool_call_arguments_become_a_json_string(adapter, ollama_reply_with_tool_call):
    result = adapter.invoke_chat(chat_payload(tools=[TOOL]))
    call = result["tool_calls"][0]
    assert CALL_ID.fullmatch(call["id"]) and call["id"].endswith("_0")
    assert json.loads(call["function"]["arguments"]) == {"name": "mediarr"}
    assert result["finish_reason"] == "tool_calls"


def test_stream_deltas_arrive_in_order(adapter, ollama_stream):
    deltas = []
    adapter.invoke_chat(chat_payload(), on_delta=deltas.append)
    assert "".join(d["content"] for d in deltas if d.get("content")) == "Hallo daar"


def test_identity_checked_before_and_after(adapter, identity_calls):
    adapter.invoke_chat(chat_payload())
    assert identity_calls == 2


def test_input_over_budget_refused_before_ollama(adapter, sent, identity_calls):
    # ceil(40000 bytes / 2) = 20000 estimated tokens, far over the 8192 context.
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(content="x" * 40000))
    assert raised.value.code == "INPUT_TOO_LONG"
    assert sent == [] and identity_calls == 0


def test_ops_payload_still_takes_the_bounded_path(adapter, sent):
    adapter.invoke_modality(ops_payload())
    assert "tools" not in sent[-1] and sent[-1]["stream"] is False


# --- additional behaviour ----------------------------------------------------------------------


def test_chat_request_shape_and_result(adapter, sent, fake):
    result = adapter.invoke_chat(
        chat_payload(temperature=0.3, top_p=0.9, max_tokens=300, stop="\n\n")
    )
    body = sent[-1]
    assert body["model"] == "modelforge-" + "a" * 64 + ":approved"
    assert body["stream"] is False and body["keep_alive"] == "30m"
    assert "tools" not in body and "format" not in body
    assert body["options"] == {
        "temperature": 0.3,
        "top_p": 0.9,
        "num_predict": 300,
        "stop": ["\n\n"],
        "num_ctx": 8192,
        "num_gpu": 999,
    }
    assert ("request", "/api/chat", OLLAMA_CHAT_TIMEOUT_SECONDS) in fake.paths
    assert set(result) == {
        "output_type", "content", "tool_calls", "finish_reason", "usage", "inference_time_ms",
    }
    assert result["output_type"] == "chat_completion" and result["content"] == "Klaar."
    assert result["tool_calls"] == [] and result["finish_reason"] == "stop"
    assert result["usage"] == {"input_tokens": 12, "output_tokens": 3}


def test_unset_sampling_fields_are_not_sent(adapter, sent):
    adapter.invoke_chat(chat_payload())
    assert set(sent[-1]["options"]) == {"num_predict", "num_ctx", "num_gpu"}


def test_think_follows_the_profile(adapter, sent):
    adapter.profile["launch_parameters"]["ollama_think"] = "low"
    adapter.invoke_chat(chat_payload())
    assert sent[-1]["think"] == "low"


def test_tool_call_result_shape(adapter, ollama_reply_with_tool_call):
    result = adapter.invoke_chat(chat_payload(tools=[TOOL]))
    assert result["content"] is None
    assert CALL_ID.fullmatch(result["tool_calls"][0]["id"])
    assert result["tool_calls"] == [
        {
            "id": result["tool_calls"][0]["id"],
            "type": "function",
            "function": {"name": "service_status", "arguments": '{"name":"mediarr"}'},
        }
    ]


def test_length_finish_reason(adapter, fake):
    fake.reply["done_reason"] = "length"
    assert adapter.invoke_chat(chat_payload())["finish_reason"] == "length"


def test_tool_choice_none_sends_no_tools(adapter, sent):
    adapter.invoke_chat(chat_payload(tools=[TOOL], tool_choice="none"))
    assert "tools" not in sent[-1]


def test_named_tool_choice_sends_only_that_tool(adapter, sent, ollama_reply_with_tool_call):
    other = {"type": "function", "function": {"name": "other", "parameters": {}}}
    adapter.invoke_chat(
        chat_payload(
            tools=[other, TOOL],
            tool_choice={"type": "function", "function": {"name": "service_status"}},
        )
    )
    assert sent[-1]["tools"] == [TOOL]


def test_history_tool_calls_and_tool_results_reach_ollama_in_its_shape(adapter, sent):
    messages = [
        {"role": "system", "content": "Je bent behulpzaam."},
        {"role": "user", "content": "Hoe staat mediarr?"},
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "call_0",
                    "type": "function",
                    "function": {"name": "service_status", "arguments": '{"name":"mediarr"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_0", "content": '{"status":"up"}'},
    ]
    adapter.invoke_chat(chat_payload(messages=messages, tools=[TOOL]))
    assert sent[-1]["messages"] == [
        {"role": "system", "content": "Je bent behulpzaam."},
        {"role": "user", "content": "Hoe staat mediarr?"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": "service_status", "arguments": {"name": "mediarr"}}}
            ],
        },
        {"role": "tool", "content": '{"status":"up"}', "tool_name": "service_status"},
    ]


def test_history_tool_call_with_non_object_arguments_is_invalid_input(adapter, sent):
    messages = [
        {"role": "user", "content": "x"},
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "c", "type": "function", "function": {"name": "f", "arguments": "[1]"}}
            ],
        },
    ]
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(messages=messages))
    assert raised.value.code == "INVALID_INPUT" and sent == []


def test_budget_counts_tools_and_tool_call_arguments(adapter, sent):
    # 256 max_tokens + 512 margin leaves 7424 estimated tokens, i.e. 14848 bytes, for input.
    big_tool = {
        "type": "function",
        "function": {"name": "f", "description": "d" * 15000, "parameters": {}},
    }
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(tools=[big_tool]))
    assert raised.value.code == "INPUT_TOO_LONG" and sent == []
    messages = [
        {"role": "user", "content": "x"},
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "c",
                    "type": "function",
                    "function": {"name": "f", "arguments": json.dumps({"a": "y" * 15000})},
                }
            ],
        },
    ]
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(messages=messages))
    assert raised.value.code == "INPUT_TOO_LONG" and sent == []


def test_input_that_just_fits_is_sent(adapter, sent):
    # 14848 bytes -> 7424 estimated tokens; 7424 + 256 + 512 == 8192 fits exactly.
    adapter.invoke_chat(chat_payload(content="x" * 14848))
    assert len(sent) == 1
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(content="x" * 14850))
    assert raised.value.code == "INPUT_TOO_LONG"


def test_suspected_silent_truncation_fails_after_the_answer(adapter, fake):
    # Ollama counted more prompt tokens than the context leaves room for: it may have truncated.
    fake.reply["prompt_eval_count"] = 8192 - 256 + 1
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload())
    assert raised.value.code == "INPUT_TOO_LONG"
    fake.reply["prompt_eval_count"] = 8192 - 256
    assert adapter.invoke_chat(chat_payload())["content"] == "Klaar."


def test_suspected_silent_truncation_fails_a_stream_too(adapter, fake, ollama_stream):
    fake.chunks[-1]["prompt_eval_count"] = 8000
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(), on_delta=lambda delta: None)
    assert raised.value.code == "INPUT_TOO_LONG"


def test_stream_request_and_result(adapter, sent, fake, ollama_stream, identity_calls):
    deltas: list[dict[str, Any]] = []
    result = adapter.invoke_chat(chat_payload(), on_delta=deltas.append)
    assert sent[-1]["stream"] is True and fake.paths[-1] == ("stream", "/api/chat", None)
    assert deltas == [{"content": "Hallo"}, {"content": " daar"}]
    assert result["content"] == "Hallo daar" and result["finish_reason"] == "stop"
    assert result["usage"] == {"input_tokens": 10, "output_tokens": 2}
    assert result["output_type"] == "chat_completion" and identity_calls == 2


def test_stream_tool_calls_are_emitted_and_returned(adapter, fake):
    fake.chunks = [
        {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "service_status", "arguments": {"name": "mediarr"}}}
                ],
            },
            "done": False,
        },
        {"message": {"content": ""}, "done": True, "done_reason": "stop",
         "prompt_eval_count": 30, "eval_count": 8},
    ]
    deltas: list[dict[str, Any]] = []
    result = adapter.invoke_chat(chat_payload(tools=[TOOL]), on_delta=deltas.append)
    assert CALL_ID.fullmatch(result["tool_calls"][0]["id"])
    call = {
        "id": result["tool_calls"][0]["id"],
        "type": "function",
        "function": {"name": "service_status", "arguments": '{"name":"mediarr"}'},
    }
    assert deltas == [{"tool_calls": [{"index": 0, **call}]}]
    assert result["tool_calls"] == [call] and result["finish_reason"] == "tool_calls"
    assert result["content"] is None


def test_stream_without_done_is_invalid_output(adapter, fake, ollama_stream):
    fake.chunks = fake.chunks[:-1]
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(), on_delta=lambda delta: None)
    assert raised.value.code == "INVALID_OUTPUT"


def test_incomplete_reply_is_invalid_output(adapter, fake):
    fake.reply["done"] = False
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload())
    assert raised.value.code == "INVALID_OUTPUT"


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "other"},
        {"messages": []},
        {"messages": [{"role": "developer", "content": "x"}]},
        {"max_tokens": 0},
        {"max_tokens": True},
        {"temperature": float("nan")},
        {"unexpected": 1},
    ],
)
def test_malformed_chat_payload_is_invalid_input(adapter, sent, change):
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(**change))
    assert raised.value.code == "INVALID_INPUT" and sent == []


def test_invoke_modality_dispatches_chat(adapter, sent):
    result = adapter.invoke_modality(chat_payload())
    assert result["output_type"] == "chat_completion" and "options" in sent[-1]


def test_chat_requires_an_owned_model(adapter):
    adapter.model = None
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload())
    assert raised.value.code == "MODEL_LOAD_FAILED"


# --- streaming transport -----------------------------------------------------------------------


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.lines = body.splitlines(keepends=True)

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def readline(self, limit: int = -1) -> bytes:
        if not self.lines:
            return b""
        line = self.lines.pop(0)
        if 0 <= limit < len(line):
            self.lines.insert(0, line[limit:])
            return line[:limit]
        return line


def streaming_adapter(monkeypatch: pytest.MonkeyPatch, body: bytes, seen: list) -> Any:
    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "http://ollama:11434")
    selected = OllamaAssistantAdapter()
    selected.prepare()

    def open_(request: Any, timeout: float) -> FakeResponse:
        seen.append((request.full_url, request.get_method(), timeout))
        return FakeResponse(body)

    monkeypatch.setattr(selected._opener, "open", open_)
    return selected


def test_request_stream_reads_ndjson_through_the_private_opener(monkeypatch):
    seen: list = []
    body = b'{"message":{"content":"a"},"done":false}\n\n{"done":true}\n'
    selected = streaming_adapter(monkeypatch, body, seen)
    assert list(selected._request_stream("/api/chat", {"model": "m"})) == [
        {"message": {"content": "a"}, "done": False},
        {"done": True},
    ]
    assert seen == [("http://ollama:11434/api/chat", "POST", OLLAMA_CHAT_TIMEOUT_SECONDS)]
    assert OLLAMA_CHAT_TIMEOUT_SECONDS == 170


def test_request_stream_refuses_routes_outside_the_allowlist(monkeypatch):
    seen: list = []
    selected = streaming_adapter(monkeypatch, b"{}\n", seen)
    with pytest.raises(ProbeFailure) as raised:
        list(selected._request_stream("/api/pull", {"model": "m"}))
    assert raised.value.code == "RUNTIME_INCOMPATIBLE" and seen == []


def test_request_stream_caps_the_total_response(monkeypatch):
    line = json.dumps({"message": {"content": "x" * 1000}, "done": False}).encode() + b"\n"
    body = line * (4 * 1024 * 1024 // len(line) + 2)
    selected = streaming_adapter(monkeypatch, body, [])
    with pytest.raises(ProbeFailure) as raised:
        list(selected._request_stream("/api/chat", {"model": "m"}))
    assert raised.value.code == "INVALID_OUTPUT"


@pytest.mark.parametrize("body", [b"not json\n", b"[1]\n"])
def test_request_stream_rejects_non_object_lines(monkeypatch, body):
    selected = streaming_adapter(monkeypatch, body, [])
    with pytest.raises(ProbeFailure) as raised:
        list(selected._request_stream("/api/chat", {"model": "m"}))
    assert raised.value.code in {"INVALID_OUTPUT", "RUNTIME_UNAVAILABLE"}


def test_request_stream_transport_error_is_runtime_unavailable(monkeypatch):
    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "http://ollama:11434")
    selected = OllamaAssistantAdapter()
    selected.prepare()

    def refuse(request: Any, timeout: float) -> None:
        raise OSError("refused")

    monkeypatch.setattr(selected._opener, "open", refuse)
    with pytest.raises(ProbeFailure) as raised:
        list(selected._request_stream("/api/chat", {"model": "m"}))
    assert raised.value.code == "RUNTIME_UNAVAILABLE"


# --- serving engine ----------------------------------------------------------------------------


def chat_lease(tmp_path: Path, operation: str = "invoke") -> Any:
    from modelforge_runtime_worker.contracts import AgentServingJobLease
    from tests.test_worker import serving_lease_payload

    raw = serving_lease_payload(operation)
    raw.update(
        capability="assistant.general",
        artifact_root=str(tmp_path),
        runtime_profile={**chat_profile(), "id": "00000000-0000-0000-0000-000000000003"},
        runtime_environment={**raw["runtime_environment"], "runtime_version": "0.13.0"},
        embedding_space_id=None,
        expected_dimension=None,
        input=None,
        modality_payload=chat_payload() if operation == "invoke" else None,
    )
    return AgentServingJobLease.model_validate(raw)


def test_lease_accepts_chat_capability_keys(tmp_path):
    assert chat_lease(tmp_path).capability == "assistant.general"


def test_engine_expects_a_chat_completion_for_a_chat_payload(tmp_path):
    from modelforge_runtime_worker.serving import ResidentSlot, ServingEngine

    lease = chat_lease(tmp_path)
    outputs = {"output_type": "chat_completion"}

    class ChatAdapter:
        during = {"used_vram_bytes": 1, "temperature_c": 40, "power_draw_w": 100}

        def invoke_modality(self, payload: dict[str, Any]) -> dict[str, Any]:
            assert payload["kind"] == "chat"
            return {**outputs, "inference_time_ms": 1.0}

    engine = ServingEngine(tmp_path, reclaim_tolerance_bytes=0)
    engine.slots[lease.deployment_id] = ResidentSlot(
        deployment_id=lease.deployment_id,
        adapter=ChatAdapter(),  # type: ignore[arg-type]
        artifact_set_id=lease.artifact_set_id,
        runtime_profile_id=str(uuid.uuid4()),
        runtime_environment_fingerprint="a" * 64,
        revision_sha="b" * 64,
    )
    result, _metrics = engine._invoke(lease)
    assert result["output_type"] == "chat_completion"
    outputs["output_type"] = "assistant_text"
    with pytest.raises(ProbeFailure) as raised:
        engine._invoke(lease)
    assert raised.value.code == "INVALID_OUTPUT"


def test_cold_unload_of_a_chat_capability_reclaims_through_ollama(monkeypatch, tmp_path):
    from modelforge_runtime_worker.serving import ServingEngine

    lease = chat_lease(tmp_path, "unload")
    reclaimed: list = []
    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "http://ollama:11434")
    monkeypatch.setattr(
        OllamaAssistantAdapter,
        "cleanup_failed_probe",
        lambda self, profile: reclaimed.append(profile["launch_parameters"]["ollama_model"]),
    )
    monkeypatch.setattr(
        "modelforge_runtime_worker.serving.gpu_sample", lambda: {"used_vram_bytes": 0}
    )
    engine = ServingEngine(tmp_path, reclaim_tolerance_bytes=0)
    assert engine._unload(lease)[0]["reclaimed"] is True
    assert reclaimed == ["modelforge-" + "a" * 64 + ":approved"]


def test_cold_unload_of_a_chat_capability_respects_another_owner(tmp_path):
    from modelforge_runtime_worker.serving import ResidentSlot, ServingEngine

    lease = chat_lease(tmp_path, "unload")
    engine = ServingEngine(tmp_path, reclaim_tolerance_bytes=0)
    other = uuid.uuid4()
    engine.slots[other] = ResidentSlot(
        deployment_id=other,
        adapter=SimpleNamespace(profile=chat_profile()),  # type: ignore[arg-type]
        artifact_set_id=lease.artifact_set_id,
        runtime_profile_id=str(uuid.uuid4()),
        runtime_environment_fingerprint="a" * 64,
        revision_sha="b" * 64,
    )
    with pytest.raises(ProbeFailure) as raised:
        engine._unload(lease)
    assert raised.value.code == "RESIDENCY_CONFLICT"


# --- client-input failures release the slot; runtime failures fail closed -------------------


@pytest.mark.parametrize(
    "choice", ["required", {"type": "function", "function": {"name": "service_status"}}]
)
def test_required_tool_choice_without_a_tool_call_is_rejected(adapter, choice):
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(tools=[TOOL], tool_choice=choice))
    assert raised.value.code == "MODEL_OUTPUT_REJECTED"


def test_required_tool_choice_without_a_tool_call_is_rejected_in_a_stream(adapter, ollama_stream):
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(
            chat_payload(tools=[TOOL], tool_choice="required"), on_delta=lambda delta: None
        )
    assert raised.value.code == "MODEL_OUTPUT_REJECTED"


def test_required_tool_choice_with_a_tool_call_is_served(adapter, ollama_reply_with_tool_call):
    result = adapter.invoke_chat(chat_payload(tools=[TOOL], tool_choice="required"))
    assert result["finish_reason"] == "tool_calls"


def resident_chat_engine(tmp_path: Path, adapter: OllamaAssistantAdapter) -> tuple[Any, Any]:
    from modelforge_runtime_worker.serving import ResidentSlot, ServingEngine

    lease = chat_lease(tmp_path)
    adapter.during = {
        "gpu_uuid": "GPU-test", "used_vram_bytes": 1, "temperature_c": 40, "power_draw_w": 100,
    }
    engine = ServingEngine(tmp_path, reclaim_tolerance_bytes=0)
    engine.slots[lease.deployment_id] = ResidentSlot(
        deployment_id=lease.deployment_id,
        adapter=adapter,
        artifact_set_id=lease.artifact_set_id,
        runtime_profile_id=str(uuid.uuid4()),
        runtime_environment_fingerprint="a" * 64,
        revision_sha="b" * 64,
    )
    return engine, lease


def invoke_raw(lease: Any, payload: dict[str, Any]) -> dict[str, Any]:
    raw = lease.model_dump(mode="json")
    raw["modality_payload"] = payload
    return raw


@pytest.mark.parametrize(
    "bad_payload,code",
    [
        (chat_payload(content="x" * 40000), "INPUT_TOO_LONG"),
        (chat_payload(max_tokens=0), "INVALID_INPUT"),
    ],
)
def test_client_input_failure_returns_the_slot_and_the_next_job_is_served(
    monkeypatch, tmp_path, adapter, sent, bad_payload, code
):
    monkeypatch.setattr(adapter, "_sample", lambda: dict(adapter.during))
    engine, lease = resident_chat_engine(tmp_path, adapter)
    raw = invoke_raw(lease, bad_payload)
    with pytest.raises(ProbeFailure) as raised:
        engine.execute(raw)
    assert raised.value.code == code
    assert engine.slots[lease.deployment_id].state == "warm"
    assert engine.failure(raw, raised.value).state == "warm"
    completed = engine.execute(invoke_raw(lease, chat_payload()))
    assert completed.result["output_type"] == "chat_completion"
    assert completed.result["content"] == "Klaar." and completed.state == "warm"


def test_input_too_long_after_the_answer_also_returns_the_slot(
    monkeypatch, tmp_path, adapter, fake
):
    monkeypatch.setattr(adapter, "_sample", lambda: dict(adapter.during))
    engine, lease = resident_chat_engine(tmp_path, adapter)
    fake.reply = {**fake.reply, "prompt_eval_count": 8100}
    with pytest.raises(ProbeFailure) as raised:
        engine.execute(invoke_raw(lease, chat_payload()))
    assert raised.value.code == "INPUT_TOO_LONG"
    assert engine.slots[lease.deployment_id].state == "warm"
    fake.reply = {**fake.reply, "prompt_eval_count": 12}
    assert engine.execute(invoke_raw(lease, chat_payload())).result["content"] == "Klaar."


def test_identity_mismatch_still_fails_closed(monkeypatch, tmp_path, adapter):
    engine, lease = resident_chat_engine(tmp_path, adapter)

    def changed() -> None:
        raise ProbeFailure("MODEL_IDENTITY_CHANGED", "approved manifest changed")

    monkeypatch.setattr(adapter, "_assert_identity", changed)
    raw = invoke_raw(lease, chat_payload())
    with pytest.raises(ProbeFailure) as raised:
        engine.execute(raw)
    assert raised.value.code == "MODEL_IDENTITY_CHANGED"
    assert engine.slots[lease.deployment_id].state == "busy"
    assert engine.failure(raw, raised.value).state == "busy"


def test_runtime_failure_still_fails_closed(monkeypatch, tmp_path, adapter):
    engine, lease = resident_chat_engine(tmp_path, adapter)

    def unavailable(path, payload=None, timeout=None, chat=False):
        raise ProbeFailure("RUNTIME_UNAVAILABLE", "local Ollama request failed")

    monkeypatch.setattr(adapter, "_request", unavailable)
    with pytest.raises(ProbeFailure) as raised:
        engine.execute(invoke_raw(lease, chat_payload()))
    assert raised.value.code == "RUNTIME_UNAVAILABLE"
    assert engine.slots[lease.deployment_id].state == "busy"


# --- request-scoped model output, Ollama 400, malformed history ----------------------------------


def _reply_with_calls(fake: FakeOllama, calls: list[Any]) -> None:
    fake.reply = {
        **fake.reply,
        "message": {"role": "assistant", "content": "", "tool_calls": calls},
    }


GOOD_CALL = {"function": {"name": "service_status", "arguments": {"name": "mediarr"}}}
MODEL_OUTPUT_CASES = {
    "text-under-required": ("required", None),
    "unparsable-arguments": (None, [{"function": {"name": "service_status", "arguments": "{x"}}]),
    "non-object-arguments": (None, [{"function": {"name": "service_status", "arguments": [1]}}]),
    "too-many-calls": (None, [GOOD_CALL] * 33),
}


@pytest.mark.parametrize("case", list(MODEL_OUTPUT_CASES))
def test_rejected_model_output_is_request_scoped(monkeypatch, tmp_path, adapter, fake, case):
    choice, calls = MODEL_OUTPUT_CASES[case]
    monkeypatch.setattr(adapter, "_sample", lambda: dict(adapter.during))
    engine, lease = resident_chat_engine(tmp_path, adapter)
    if calls is not None:
        _reply_with_calls(fake, calls)
    raw = invoke_raw(lease, chat_payload(tools=[TOOL], tool_choice=choice))
    with pytest.raises(ProbeFailure) as raised:
        engine.execute(raw)
    assert raised.value.code == "MODEL_OUTPUT_REJECTED"
    assert engine.slots[lease.deployment_id].state == "warm"
    assert engine.failure(raw, raised.value).state == "warm"
    _reply_with_calls(fake, [GOOD_CALL])
    completed = engine.execute(invoke_raw(lease, chat_payload(tools=[TOOL])))
    assert completed.result["finish_reason"] == "tool_calls"


def test_rejected_model_output_in_a_stream(adapter, fake):
    fake.chunks = [
        {"message": {"content": "", "tool_calls": [GOOD_CALL] * 33}, "done": False},
        {"message": {"content": ""}, "done": True, "prompt_eval_count": 3, "eval_count": 3},
    ]
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(tools=[TOOL]), on_delta=lambda delta: None)
    assert raised.value.code == "MODEL_OUTPUT_REJECTED"


class StatusOpener:
    """Chat POSTs answer from a queue: an int raises that HTTP status, a dict is the body.
    GET routes (version, tags) answer an empty object."""

    def __init__(self, replies: list[Any]) -> None:
        self.replies = replies

    def open(self, request: Any, timeout: float) -> FakeResponse:
        from io import BytesIO
        from urllib.error import HTTPError

        reply = self.replies.pop(0) if request.get_method() == "POST" else {}
        if isinstance(reply, int):
            raise HTTPError(request.full_url, reply, "status", {}, BytesIO(b"{}"))  # type: ignore[arg-type]
        return _ReadableResponse(json.dumps(reply).encode() + b"\n")


class _ReadableResponse(FakeResponse):
    def read(self, limit: int = -1) -> bytes:
        return b"".join(self.lines)


def ollama_http_adapter(monkeypatch, replies: list[Any]) -> OllamaAssistantAdapter:
    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "http://ollama:11434")
    selected = OllamaAssistantAdapter()
    selected.prepare()
    selected.profile = chat_profile()
    selected.model = object()
    monkeypatch.setattr(selected._opener, "open", StatusOpener(replies).open)
    monkeypatch.setattr(selected, "_assert_identity", lambda: None)
    monkeypatch.setattr(selected, "_sample", lambda: dict(selected.during))
    return selected


GOOD_REPLY = {
    "done": True, "done_reason": "stop", "message": {"content": "Klaar."},
    "prompt_eval_count": 12, "eval_count": 3,
}


def test_ollama_400_on_chat_is_invalid_input_and_the_next_job_is_served(monkeypatch, tmp_path):
    selected = ollama_http_adapter(monkeypatch, [400, GOOD_REPLY])
    engine, lease = resident_chat_engine(tmp_path, selected)
    raw = invoke_raw(lease, chat_payload(tools=[TOOL]))
    with pytest.raises(ProbeFailure) as raised:
        engine.execute(raw)
    assert raised.value.code == "INVALID_INPUT"
    assert engine.slots[lease.deployment_id].state == "warm"
    assert engine.execute(invoke_raw(lease, chat_payload())).result["content"] == "Klaar."


def test_ollama_400_on_a_chat_stream_is_invalid_input(monkeypatch):
    selected = ollama_http_adapter(monkeypatch, [400])
    with pytest.raises(ProbeFailure) as raised:
        selected.invoke_chat(chat_payload(), on_delta=lambda delta: None)
    assert raised.value.code == "INVALID_INPUT"


@pytest.mark.parametrize("status", [500, 404])
def test_other_ollama_http_errors_on_chat_fail_closed(monkeypatch, tmp_path, status):
    selected = ollama_http_adapter(monkeypatch, [status])
    engine, lease = resident_chat_engine(tmp_path, selected)
    with pytest.raises(ProbeFailure) as raised:
        engine.execute(invoke_raw(lease, chat_payload()))
    assert raised.value.code == "RUNTIME_UNAVAILABLE"
    assert engine.slots[lease.deployment_id].state == "busy"


def test_ollama_400_outside_chat_stays_runtime_unavailable(monkeypatch):
    selected = ollama_http_adapter(monkeypatch, [400])
    with pytest.raises(ProbeFailure) as raised:
        selected._request("/api/chat", {"model": "m"})
    assert raised.value.code == "RUNTIME_UNAVAILABLE"


@pytest.mark.parametrize(
    "message",
    [
        {"role": "user", "content": "x", "tool_calls": "not-a-list"},
        {"role": "user", "content": "x", "tool_calls": [1]},
        {"role": "tool", "tool_call_id": "c", "content": "x", "tool_calls": [{"function": 1}]},
        {"role": "assistant", "content": "x", "tool_calls": "not-a-list"},
        {"role": "assistant", "content": "x", "tool_calls": [{"function": "f"}]},
    ],
)
def test_malformed_tool_calls_in_history_are_invalid_input(adapter, sent, message):
    with pytest.raises(ProbeFailure) as raised:
        adapter.invoke_chat(chat_payload(messages=[{"role": "user", "content": "x"}, message]))
    assert raised.value.code == "INVALID_INPUT" and sent == []


def test_tool_call_ids_do_not_repeat_across_turns(adapter, ollama_reply_with_tool_call):
    """`call_<8 hex>_<n>`: a per-request token, so turn two never reuses turn one's id."""

    first = adapter.invoke_chat(chat_payload(tools=[TOOL]))["tool_calls"][0]["id"]
    second = adapter.invoke_chat(chat_payload(tools=[TOOL]))["tool_calls"][0]["id"]
    assert CALL_ID.fullmatch(first) and CALL_ID.fullmatch(second)
    assert first != second


def test_tool_calls_in_one_answer_share_the_token_and_count_up(adapter, fake):
    fake.reply["message"] = {
        "content": "",
        "tool_calls": [
            {"function": {"name": "service_status", "arguments": {"name": "a"}}},
            {"function": {"name": "service_status", "arguments": {"name": "b"}}},
        ],
    }
    ids = [call["id"] for call in adapter.invoke_chat(chat_payload(tools=[TOOL]))["tool_calls"]]
    assert all(CALL_ID.fullmatch(value) for value in ids)
    assert ids[0][:-1] == ids[1][:-1] and ids[0].endswith("_0") and ids[1].endswith("_1")


# Pinned in backend/tests/test_chat_serving.py too: the gateway estimates exactly like this.
ESTIMATE_MESSAGES: list[dict[str, Any]] = [
    {"role": "system", "content": "Je bent kort."},
    {"role": "user", "content": "Hoe gaat het met café Ünïcode?"},
    {
        "role": "assistant",
        "tool_calls": [
            {
                "id": "call_ab12cd34_0",
                "type": "function",
                "function": {"name": "check_status", "arguments": '{"service":"web"}'},
            }
        ],
    },
    {"role": "tool", "tool_call_id": "call_ab12cd34_0", "content": '{"status":"up"}'},
]
ESTIMATE_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "check_status",
            "description": "Status van één dienst",
            "parameters": {"type": "object", "properties": {"service": {"type": "string"}}},
        },
    }
]


def test_context_estimate_matches_the_gateway_vector() -> None:
    estimate = ollama_assistant._estimated_input_tokens
    assert estimate(ESTIMATE_MESSAGES, ESTIMATE_TOOLS) == 128
    assert estimate(ESTIMATE_MESSAGES, None) == 39
