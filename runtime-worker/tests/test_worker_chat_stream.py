"""Streaming chat on the worker: ordered deltas to the control plane, stopped by cancellation."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from modelforge_runtime_worker import ollama_assistant
from modelforge_runtime_worker import worker as worker_module
from modelforge_runtime_worker.adapters import SentenceTransformersAdapter
from modelforge_runtime_worker.contracts import AgentServingJobComplete
from modelforge_runtime_worker.ollama_assistant import OllamaAssistantAdapter
from modelforge_runtime_worker.probe import ProbeFailure
from modelforge_runtime_worker.serving import (
    CLIENT_INPUT_FAILURES,
    ResidentSlot,
    ServingEngine,
)
from modelforge_runtime_worker.settings import RuntimeWorkerSettings
from modelforge_runtime_worker.transport import RuntimeTransport
from modelforge_runtime_worker.worker import RuntimeWorker

JOB_ID = "00000000-0000-0000-0000-000000000010"
TOKEN = "s" * 32
DEPLOYMENT_ID = "00000000-0000-0000-0000-000000000011"


def chat_payload(*, stream_ref: str | None = "ref-" + "r" * 40) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": "chat",
        "messages": [{"role": "user", "content": "Hoi"}],
        "tools": None,
        "tool_choice": None,
        "response_format": None,
        "temperature": None,
        "top_p": None,
        "max_tokens": 64,
        "stop": None,
        "stream": stream_ref is not None,
    }
    if stream_ref is not None:
        payload["stream_ref"] = stream_ref
    return payload


def chat_lease(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "job_id": JOB_ID,
        "lease_token": TOKEN,
        "lease_expires_at": "2030-01-01T00:00:00Z",
        "operation": "invoke",
        "deployment_id": DEPLOYMENT_ID,
        "artifact_set_id": "00000000-0000-0000-0000-000000000002",
        "revision_sha": "a" * 40,
        "artifact_root": "/models",
        "artifact_relative_path": "repositories/model/" + "a" * 40,
        "expected_manifest": {"files": []},
        "runtime_profile": {
            "id": "00000000-0000-0000-0000-000000000003",
            "adapter": "ollama",
            "max_sequence_length": 4096,
            "trust_remote_code": False,
            "network_egress": False,
        },
        "runtime_environment": {
            "image_digest": "sha256:" + "b" * 64,
            "fingerprint": "c" * 64,
        },
        "capability": "assistant.general",
        "modality_payload": payload,
        "request_id": "00000000-0000-0000-0000-000000000013",
    }


class StreamTransport:
    """Records the order of every serving call; cancellation answers come from a script."""

    def __init__(
        self,
        lease: dict[str, Any],
        *,
        cancel_on_post: int | None = None,
        cancel_on_check: bool = False,
    ) -> None:
        self.serving_lease: dict[str, Any] | None = lease
        self.cancel_on_post = cancel_on_post
        self.cancel_on_check = cancel_on_check
        self.calls: list[str] = []
        self.chunks: list[dict[str, Any]] = []
        self.acks: list[dict[str, Any]] = []
        self.completions: list[dict[str, Any]] = []
        self.failures: list[dict[str, Any]] = []
        self.refuse_chunks = False
        self.refuse_status = 409

    def next_probe(self, _credential: str) -> None:
        return None

    def next_serving_job(self, _credential: str, *, wait_seconds: float = 1.0):
        del wait_seconds
        value, self.serving_lease = self.serving_lease, None
        return value

    def check_serving_job_cancellation(
        self, job_id: str, _credential: str, payload: dict[str, Any]
    ) -> dict[str, bool]:
        assert job_id == JOB_ID and payload == {"lease_token": TOKEN}
        self.calls.append("check")
        return {"cancel_requested": self.cancel_on_check}

    def post_serving_job_chunk(
        self, job_id: str, _credential: str, payload: dict[str, Any]
    ) -> dict[str, bool]:
        assert job_id == JOB_ID
        if self.refuse_chunks:
            request = httpx.Request("POST", f"https://cp/api/v1/agent/serving-jobs/{job_id}/chunks")
            raise httpx.HTTPStatusError(
                "refused",
                request=request,
                response=httpx.Response(self.refuse_status, request=request),
            )
        self.calls.append("chunk")
        if self.cancel_on_post is not None and payload["sequence"] >= self.cancel_on_post:
            return {"cancel_requested": True}
        self.chunks.append(payload)
        return {"cancel_requested": False}

    def acknowledge_serving_job_cancellation(
        self, _job_id: str, _credential: str, payload: dict[str, Any]
    ) -> dict[str, str]:
        self.calls.append("ack")
        self.acks.append(payload)
        return {"status": "accepted"}

    def complete_serving_job(self, _job_id: str, _credential: str, payload: dict[str, Any]):
        self.calls.append("complete")
        self.completions.append(payload)
        return {"status": "accepted"}

    def fail_serving_job(self, _job_id: str, _credential: str, payload: dict[str, Any]):
        self.calls.append("fail")
        self.failures.append(payload)
        return {"status": "accepted"}

    def close(self) -> None:
        pass


def make_settings(tmp_path: Path) -> RuntimeWorkerSettings:
    credential = tmp_path / "credential"
    credential.write_text("credential", encoding="utf-8")
    return RuntimeWorkerSettings(
        credential_file=credential, artifact_root=tmp_path / "models", tls_verify=False
    )


def completed(state: str = "warm") -> AgentServingJobComplete:
    return AgentServingJobComplete(
        lease_token=TOKEN,
        worker_instance_id="worker-test",
        state=state,
        result={"output_type": "chat_completion", "content": "abc"},
        metrics={},
        health={},
        runtime_facts={},
    )


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The worker's delta clock, in seconds; tests move it between deltas."""

    now = [100.0]
    monkeypatch.setattr(worker_module, "_delta_clock", lambda: now[0])
    return now


def streaming_execute(
    clock: list[float], deltas: list[dict[str, Any]], gap: float
) -> Callable[..., AgentServingJobComplete]:
    """A model that emits `deltas`, `gap` seconds apart."""

    def execute(
        raw_lease: dict[str, Any],
        on_delta: Callable[[dict[str, Any]], None] | None = None,
    ) -> AgentServingJobComplete:
        assert on_delta is not None
        for delta in deltas:
            on_delta(delta)
            clock[0] += gap
        return completed()

    return execute


def run_stream(
    tmp_path: Path,
    clock: list[float],
    deltas: list[dict[str, Any]],
    gap: float,
    **script: Any,
) -> StreamTransport:
    transport = StreamTransport(chat_lease(chat_payload()), **script)
    worker = RuntimeWorker(make_settings(tmp_path), transport)
    worker.serving.worker_instance_id = "worker-test"
    worker.serving.execute = streaming_execute(clock, deltas, gap)  # type: ignore[method-assign]
    assert worker.run_once()
    return transport


def posted_text(transport: StreamTransport) -> str:
    return "".join(chunk["delta"].get("content", "") for chunk in transport.chunks)


# --- worker loop -------------------------------------------------------------------------------


def test_rapid_deltas_are_bundled_into_few_ordered_posts(
    tmp_path: Path, clock: list[float]
) -> None:
    """50 tokens 10 ms apart (100 tok/s): one post per 100 ms window, not one per token."""

    deltas = [{"content": f"t{index} "} for index in range(50)]
    transport = run_stream(tmp_path, clock, deltas, 0.01)
    assert posted_text(transport) == "".join(delta["content"] for delta in deltas)
    assert len(transport.chunks) <= 7
    assert [chunk["sequence"] for chunk in transport.chunks] == list(range(len(transport.chunks)))
    assert {chunk["lease_token"] for chunk in transport.chunks} == {TOKEN}
    # The chunk answers carry the cancellation state: no separate checks; completion comes last.
    assert transport.calls == ["chunk"] * len(transport.chunks) + ["complete"]
    assert transport.failures == [] and transport.acks == []


def test_first_token_is_posted_at_once(tmp_path: Path, clock: list[float]) -> None:
    deltas = [{"content": "Hallo"}, {"content": " daar"}]
    posted_at: list[float] = []
    transport = StreamTransport(chat_lease(chat_payload()))
    original = transport.post_serving_job_chunk

    def record(job_id: str, credential: str, payload: dict[str, Any]) -> dict[str, bool]:
        posted_at.append(clock[0])
        return original(job_id, credential, payload)

    transport.post_serving_job_chunk = record  # type: ignore[method-assign]
    worker = RuntimeWorker(make_settings(tmp_path), transport)
    worker.serving.execute = streaming_execute(clock, deltas, 0.01)  # type: ignore[method-assign]
    assert worker.run_once()
    assert transport.chunks[0]["delta"] == {"content": "Hallo"}
    assert posted_at[0] == 100.0


def test_slow_tokens_are_each_posted_on_arrival(tmp_path: Path, clock: list[float]) -> None:
    deltas = [{"content": "a"}, {"content": "b"}, {"content": "c"}]
    transport = run_stream(tmp_path, clock, deltas, 0.15)
    assert [chunk["delta"] for chunk in transport.chunks] == deltas
    assert [chunk["sequence"] for chunk in transport.chunks] == [0, 1, 2]


def test_tool_call_delta_goes_at_once_after_pending_content(
    tmp_path: Path, clock: list[float]
) -> None:
    call = {"index": 0, "id": "call_0", "type": "function",
            "function": {"name": "lookup", "arguments": "{}"}}
    deltas = [{"content": "a"}, {"content": "b"}, {"tool_calls": [call]}]
    transport = run_stream(tmp_path, clock, deltas, 0.01)
    assert [chunk["delta"] for chunk in transport.chunks] == [
        {"content": "a"}, {"content": "b"}, {"tool_calls": [call]}
    ]


def test_cancellation_is_seen_in_the_chunk_answer(tmp_path: Path, clock: list[float]) -> None:
    deltas = [{"content": "a"}] * 50
    transport = run_stream(tmp_path, clock, deltas, 0.01, cancel_on_post=1)
    assert [chunk["sequence"] for chunk in transport.chunks] == [0]
    assert transport.calls == ["chunk", "chunk", "ack"]
    assert transport.acks[0]["lease_token"] == TOKEN
    assert transport.completions == [] and transport.failures == []


def test_idle_window_without_content_checks_cancellation(
    tmp_path: Path, clock: list[float]
) -> None:
    """A due window with nothing to post asks the cancellation endpoint instead."""

    deltas = [{"content": "a"}] + [{}] * 30
    transport = run_stream(tmp_path, clock, deltas, 0.05, cancel_on_check=True)
    assert transport.calls == ["chunk", "check", "ack"]


def test_final_flush_cancellation_is_acknowledged(tmp_path: Path, clock: list[float]) -> None:
    deltas = [{"content": "a"}, {"content": "b"}]
    transport = run_stream(tmp_path, clock, deltas, 0.01, cancel_on_post=1)
    assert transport.calls == ["chunk", "chunk", "ack"]
    assert transport.completions == []


def test_refused_chunk_after_cancellation_is_a_cancellation(
    tmp_path: Path, clock: list[float]
) -> None:
    transport = StreamTransport(chat_lease(chat_payload()), cancel_on_check=True)
    transport.refuse_chunks = True
    worker = RuntimeWorker(make_settings(tmp_path), transport)
    worker.serving.execute = streaming_execute(  # type: ignore[method-assign]
        clock, [{"content": "a"}], 0.01
    )
    assert worker.run_once()
    assert transport.calls == ["check", "ack"]
    assert transport.failures == []


def test_refused_chunk_without_cancellation_fails_the_job(
    tmp_path: Path, clock: list[float]
) -> None:
    transport = StreamTransport(chat_lease(chat_payload()))
    transport.refuse_chunks = True
    worker = RuntimeWorker(make_settings(tmp_path), transport)
    worker.serving.execute = streaming_execute(  # type: ignore[method-assign]
        clock, [{"content": "a"}], 0.01
    )
    assert worker.run_once()
    assert transport.acks == []
    assert [failure["failure_code"] for failure in transport.failures] == [
        "STREAM_DELIVERY_FAILED"
    ]


def test_non_streaming_lease_gets_no_delta_callback(tmp_path: Path) -> None:
    transport = StreamTransport(chat_lease(chat_payload(stream_ref=None)))
    worker = RuntimeWorker(make_settings(tmp_path), transport)
    calls: list[tuple[Any, ...]] = []

    def execute(*args: Any, **kwargs: Any) -> AgentServingJobComplete:
        calls.append((*args, *kwargs.values()))
        return completed()

    worker.serving.execute = execute  # type: ignore[method-assign]
    assert worker.run_once()
    assert len(calls) == 1 and len(calls[0]) == 1
    assert transport.calls == ["complete"]


def test_transport_posts_chunks_to_the_job_route() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "accepted"})

    transport = RuntimeTransport("https://control-plane", 5, True)
    transport.client = httpx.Client(
        base_url="https://control-plane", transport=httpx.MockTransport(respond)
    )
    body = {"lease_token": TOKEN, "sequence": 0, "delta": {"content": "a"}}
    assert transport.post_serving_job_chunk(JOB_ID, "node-secret", body) == {
        "status": "accepted"
    }
    assert seen[0].method == "POST"
    assert seen[0].url.path == f"/api/v1/agent/serving-jobs/{JOB_ID}/chunks"
    assert seen[0].headers["authorization"] == "Bearer node-secret"


# --- serving engine ----------------------------------------------------------------------------


class FakeChatAdapter(SentenceTransformersAdapter):
    def __init__(
        self,
        failure: ProbeFailure | None = None,
        deltas: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__()
        self.deltas = deltas if deltas is not None else [{"content": "abc"}]
        self.during = {"used_vram_bytes": 1, "temperature_c": 40, "power_draw_w": 100}
        self.failure = failure
        self.streamed_with: Callable[[dict[str, Any]], None] | None = None
        self.plain_calls = 0

    def invoke_chat(
        self,
        payload: dict[str, Any],
        on_delta: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        self.streamed_with = on_delta
        if on_delta is not None:
            for delta in self.deltas:
                on_delta(delta)
        if self.failure is not None:
            raise self.failure
        return {
            "output_type": "chat_completion",
            "content": "abc",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"input_tokens": 1, "output_tokens": 1},
            "inference_time_ms": 5.0,
        }

    def invoke_modality(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.plain_calls += 1
        return self.invoke_chat(payload)

    def collect_runtime_facts(self, _lease: dict[str, Any]) -> dict[str, Any]:
        return {"offline_local_only": True}


def engine_with(adapter: FakeChatAdapter, tmp_path: Path) -> ServingEngine:
    engine = ServingEngine(tmp_path, 0)
    engine.slots[uuid.UUID(DEPLOYMENT_ID)] = ResidentSlot(
        deployment_id=uuid.UUID(DEPLOYMENT_ID),
        adapter=adapter,
        artifact_set_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
        runtime_profile_id="00000000-0000-0000-0000-000000000003",
        runtime_environment_fingerprint="c" * 64,
        revision_sha="a" * 40,
    )
    return engine


def test_engine_streams_a_chat_lease_through_the_delta_callback(tmp_path: Path) -> None:
    adapter = FakeChatAdapter()
    engine = engine_with(adapter, tmp_path)
    deltas: list[dict[str, Any]] = []
    result = engine.execute(chat_lease(chat_payload()), on_delta=deltas.append)
    assert deltas == [{"content": "abc"}] and adapter.plain_calls == 0
    assert result.result["content"] == "abc" and result.state == "warm"


def test_engine_without_callback_keeps_the_plain_path(tmp_path: Path) -> None:
    adapter = FakeChatAdapter()
    engine = engine_with(adapter, tmp_path)
    engine.execute(chat_lease(chat_payload(stream_ref=None)))
    assert adapter.plain_calls == 1 and adapter.streamed_with is None


@pytest.mark.parametrize(
    "failure",
    [ProbeFailure("CANCELLED", "stream cancelled"), ProbeFailure("GENERATION_TIMEOUT", "slow")],
)
def test_cancelled_or_overlong_stream_leaves_the_slot_warm(
    tmp_path: Path, failure: ProbeFailure
) -> None:
    from modelforge_runtime_worker.serving import StreamCancelled

    raised = StreamCancelled() if failure.code == "CANCELLED" else failure
    engine = engine_with(FakeChatAdapter(raised), tmp_path)
    with pytest.raises(ProbeFailure) as error:
        engine.execute(chat_lease(chat_payload()), on_delta=lambda _delta: None)
    assert error.value.code == failure.code
    assert engine.state == "warm"


def test_runtime_failure_mid_stream_still_fails_closed(tmp_path: Path) -> None:
    engine = engine_with(
        FakeChatAdapter(ProbeFailure("RUNTIME_UNAVAILABLE", "gone")), tmp_path
    )
    with pytest.raises(ProbeFailure):
        engine.execute(chat_lease(chat_payload()), on_delta=lambda _delta: None)
    assert engine.state == "busy"


def test_generation_timeout_is_request_scoped() -> None:
    assert "GENERATION_TIMEOUT" in CLIENT_INPUT_FAILURES


# --- Ollama adapter ----------------------------------------------------------------------------


class ClosingStream:
    """An Ollama NDJSON stream that records whether the HTTP response was closed."""

    def __init__(self, chunks: list[dict[str, Any]], clock: list[float], step: float) -> None:
        self.chunks = chunks
        self.clock = clock
        self.step = step
        self.closed = False
        self.read = 0

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return self

    def __next__(self) -> dict[str, Any]:
        if self.read >= len(self.chunks):
            raise StopIteration
        self.clock[0] += self.step
        chunk = self.chunks[self.read]
        self.read += 1
        return chunk

    def close(self) -> None:
        self.closed = True


def ollama_chunks(count: int) -> list[dict[str, Any]]:
    pieces: list[dict[str, Any]] = [
        {"message": {"role": "assistant", "content": f"w{index} "}, "done": False}
        for index in range(count)
    ]
    pieces.append(
        {
            "message": {"role": "assistant", "content": ""},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 10,
            "eval_count": count,
        }
    )
    return pieces


def chat_adapter(
    monkeypatch: pytest.MonkeyPatch, stream: ClosingStream, clock: list[float]
) -> OllamaAssistantAdapter:
    monkeypatch.setenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "http://ollama:11434")
    selected = OllamaAssistantAdapter()
    selected.prepare()
    selected.profile = {
        "adapter": "ollama",
        "max_sequence_length": 8192,
        "launch_parameters": {"ollama_model": "modelforge-" + "a" * 64 + ":approved"},
    }
    selected.model = object()
    monkeypatch.setattr(selected, "_request_stream", lambda _path, _body: stream)
    monkeypatch.setattr(selected, "_assert_identity", lambda: None)
    monkeypatch.setattr(selected, "_sample", lambda: {"used_vram_bytes": 1})
    monkeypatch.setattr(ollama_assistant, "_stream_clock", lambda: clock[0])
    return selected


def test_stream_payload_with_stream_ref_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]
    stream = ClosingStream(ollama_chunks(2), clock, 0.1)
    adapter = chat_adapter(monkeypatch, stream, clock)
    deltas: list[dict[str, Any]] = []
    result = adapter.invoke_chat(chat_payload(), deltas.append)
    assert [delta["content"] for delta in deltas] == ["w0 ", "w1 "]
    assert result["finish_reason"] == "stop" and stream.closed


def test_generation_past_the_chat_deadline_stops_the_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [0.0]
    deadline = ollama_assistant.OLLAMA_CHAT_STREAM_DEADLINE_SECONDS
    assert deadline == 180
    stream = ClosingStream(ollama_chunks(10), clock, deadline / 4)
    adapter = chat_adapter(monkeypatch, stream, clock)
    deltas: list[dict[str, Any]] = []
    with pytest.raises(ProbeFailure) as error:
        adapter.invoke_chat(chat_payload(), deltas.append)
    assert error.value.code == "GENERATION_TIMEOUT"
    assert stream.closed and stream.read == 4
    assert len(deltas) == 3


def test_cancellation_inside_the_delta_callback_closes_the_ollama_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modelforge_runtime_worker.serving import StreamCancelled

    clock = [0.0]
    stream = ClosingStream(ollama_chunks(10), clock, 0.1)
    adapter = chat_adapter(monkeypatch, stream, clock)
    received: list[dict[str, Any]] = []

    def on_delta(delta: dict[str, Any]) -> None:
        received.append(delta)
        if len(received) == 2:
            raise StreamCancelled()

    with pytest.raises(StreamCancelled):
        adapter.invoke_chat(chat_payload(), on_delta)
    assert stream.closed and stream.read == 2


# --- review round 1 ----------------------------------------------------------------------------


def test_chunk_post_503_fails_only_that_request_and_the_next_is_served(tmp_path: Path) -> None:
    """A Redis blip or API restart is request-scoped: the slot stays warm and serves on."""

    assert "STREAM_DELIVERY_FAILED" in CLIENT_INPUT_FAILURES
    transport = StreamTransport(chat_lease(chat_payload()))
    transport.refuse_chunks = True
    transport.refuse_status = 503
    worker = RuntimeWorker(make_settings(tmp_path), transport)
    worker.serving = engine_with(FakeChatAdapter(), tmp_path)
    assert worker.run_once()
    assert [failure["failure_code"] for failure in transport.failures] == [
        "STREAM_DELIVERY_FAILED"
    ]
    assert transport.failures[0]["state"] == "warm"
    assert worker.serving.state == "warm"
    transport.refuse_chunks = False
    transport.serving_lease = chat_lease(chat_payload())
    assert worker.run_once()
    assert len(transport.completions) == 1
    assert transport.chunks[-1]["delta"] == {"content": "abc"}


def test_failed_final_flush_is_request_scoped(tmp_path: Path, clock: list[float]) -> None:
    """The engine already set the slot warm when the last bundled content fails to post."""

    transport = StreamTransport(chat_lease(chat_payload()))
    worker = RuntimeWorker(make_settings(tmp_path), transport)
    adapter = FakeChatAdapter(deltas=[{"content": "a"}, {"content": "b"}])
    worker.serving = engine_with(adapter, tmp_path)

    def refuse_later(job_id: str, credential: str, payload: dict[str, Any]) -> dict[str, bool]:
        transport.refuse_chunks = payload["sequence"] >= 1
        return StreamTransport.post_serving_job_chunk(transport, job_id, credential, payload)

    transport.post_serving_job_chunk = refuse_later  # type: ignore[method-assign]
    transport.refuse_status = 503
    assert worker.run_once()
    assert [chunk["delta"] for chunk in transport.chunks] == [{"content": "a"}]
    assert transport.failures[0]["failure_code"] == "STREAM_DELIVERY_FAILED"
    assert transport.failures[0]["state"] == "warm"
    assert worker.serving.state == "warm"


def test_tick_posts_buffered_content_once_its_window_passed(clock: list[float]) -> None:
    transport = StreamTransport(chat_lease(chat_payload()))
    poster = worker_module.DeltaPoster(transport, JOB_ID, TOKEN, "credential", threading.Event())
    poster({"content": "a"})
    poster({"content": "b"})
    poster.tick()
    assert [chunk["delta"] for chunk in transport.chunks] == [{"content": "a"}]
    clock[0] += 0.15
    poster.tick()
    assert [chunk["delta"] for chunk in transport.chunks] == [{"content": "a"}, {"content": "b"}]
    poster.tick()
    assert len(transport.chunks) == 2


def test_burst_before_a_pause_is_delivered_within_the_window(tmp_path: Path) -> None:
    """Real time: five tokens at once, then Ollama pauses 2 s; the burst does not wait for it."""

    transport = StreamTransport(chat_lease(chat_payload()))
    posted_at: list[float] = []
    original = transport.post_serving_job_chunk

    def record(job_id: str, credential: str, payload: dict[str, Any]) -> dict[str, bool]:
        posted_at.append(time.monotonic())
        return original(job_id, credential, payload)

    transport.post_serving_job_chunk = record  # type: ignore[method-assign]
    burst_end: list[float] = []

    def execute(
        raw_lease: dict[str, Any],
        on_delta: Callable[[dict[str, Any]], None] | None = None,
    ) -> AgentServingJobComplete:
        assert on_delta is not None
        for index in range(5):
            on_delta({"content": f"t{index} "})
        burst_end.append(time.monotonic())
        time.sleep(2)
        on_delta({"content": "end"})
        return completed()

    worker = RuntimeWorker(make_settings(tmp_path), transport)
    worker.serving.execute = execute  # type: ignore[method-assign]
    assert worker.run_once()
    assert "".join(chunk["delta"]["content"] for chunk in transport.chunks) == (
        "t0 t1 t2 t3 t4 end"
    )
    assert transport.chunks[1]["delta"] == {"content": "t1 t2 t3 t4 "}
    assert posted_at[1] - burst_end[0] < 0.3


def test_unexpected_timer_error_surfaces_as_a_delivery_failure(clock: list[float]) -> None:
    """A non-ProbeFailure in the timer's post must not kill the thread and lose the text."""

    transport = StreamTransport(chat_lease(chat_payload()))
    poster = worker_module.DeltaPoster(transport, JOB_ID, TOKEN, "credential", threading.Event())
    poster({"content": "a"})
    poster({"content": "b"})

    def broken(job_id: str, credential: str, payload: dict[str, Any]) -> dict[str, bool]:
        raise ValueError("unexpected answer shape")

    transport.post_serving_job_chunk = broken  # type: ignore[method-assign]
    clock[0] += 0.15
    poster.tick()  # does not raise: the timer thread keeps running
    with pytest.raises(ProbeFailure) as raised:
        poster.flush()
    assert raised.value.code == "STREAM_DELIVERY_FAILED"
    with pytest.raises(ProbeFailure) as again:
        poster({"content": "c"})
    assert again.value.code == "STREAM_DELIVERY_FAILED"


def test_timer_thread_survives_an_unexpected_error(clock: list[float]) -> None:
    transport = StreamTransport(chat_lease(chat_payload()))
    poster = worker_module.DeltaPoster(transport, JOB_ID, TOKEN, "credential", threading.Event())
    calls: list[int] = []

    def broken(job_id: str, credential: str, payload: dict[str, Any]) -> dict[str, bool]:
        calls.append(1)
        raise KeyError("sequence")

    poster({"content": "a"})
    transport.post_serving_job_chunk = broken  # type: ignore[method-assign]
    poster({"content": "b"})
    clock[0] += 0.15
    poster.start()
    try:
        deadline = time.monotonic() + 2
        while not calls and time.monotonic() < deadline:
            time.sleep(0.01)
        assert poster._timer is not None and poster._timer.is_alive()
    finally:
        poster.close()
    with pytest.raises(ProbeFailure) as raised:
        poster.flush()
    assert raised.value.code == "STREAM_DELIVERY_FAILED"
