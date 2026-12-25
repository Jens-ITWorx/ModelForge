"""Streaming chat: the worker posts deltas, the gateway tails them as server-sent events.

A fake worker runs inline on a fake clock: every gateway wait advances the clock and lets the
worker take one step (claim, post one delta, or complete), so keep-alive timing is exact and no
test sleeps.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any, Self

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.domain.serving import (
    AgentServingJobCancellationAck,
    AgentServingJobCancellationCheck,
    AgentServingJobChunk,
    AgentServingJobComplete,
    AgentServingJobFailure,
    AgentServingJobLease,
)
from modelforge_api.persistence.models import (
    ComputeNode,
    GatewayRequest,
    ServingGpuLease,
    ServingJob,
)
from modelforge_api.services.serving import (
    CLIENT_INPUT_FAILURE_CODES,
    STREAM_HEARTBEAT_SECONDS,
    ServingError,
)
from modelforge_api.services.transient_payloads import MemoryPayloadStore, RedisPayloadStore
from tests.test_chat_serving import (
    DEFAULT_REPLY,
    ChatInlineService,
    ChatLab,
    RecordingPayloadStore,
    request,
)

pytest_plugins = ["tests.test_serving"]

TERMINAL = {"completed", "failed", "cancelled"}
KEEP_ALIVE = b": keep-alive\n\n"
DONE = b"data: [DONE]\n\n"


class StreamRecordingStore(RecordingPayloadStore):
    def __init__(self) -> None:
        super().__init__()
        self.chunk_ttls: list[int] = []

    def append_chunk(self, stream_ref: str, chunk: dict[str, Any], ttl_seconds: int) -> int:
        self.chunk_ttls.append(ttl_seconds)
        return super().append_chunk(stream_ref, chunk, ttl_seconds)


class FakeStreamWorker:
    """The runtime worker's streaming side: claim, one delta per step, then complete or fail."""

    def __init__(self) -> None:
        self.deltas: list[dict[str, Any]] = [{"content": "Hallo"}, {"content": " daar"}]
        self.reply: dict[str, Any] = {
            **DEFAULT_REPLY,
            "content": "Hallo daar",
            "usage": {"input_tokens": 15, "output_tokens": 2},
        }
        self.first_delay = 0.0
        self.fail_after: int | None = None
        self.failure_code = "RUNTIME_UNAVAILABLE"
        self.failure_message = "local Ollama request failed"
        self.paused = False
        self.lease: AgentServingJobLease | None = None
        self.claimed_at = 0.0
        self.posted = 0
        self.stopped_by_cancellation = False

    def delay_first_chunk(self, seconds: float) -> None:
        self.first_delay = seconds

    def step(self, service: StreamInlineService, job: ServingJob) -> None:
        node = service.repo.node(job.compute_node_id)
        if self.lease is None:
            if job.status != "queued":
                return
            self.lease = service.claim_next(node)
            assert self.lease is not None and self.lease.job_id == job.id
            assert self.lease.modality_payload is not None
            assert self.lease.modality_payload["stream_ref"]
            self.claimed_at = service.now
            return
        if self.paused or self.stopped_by_cancellation or job.status in TERMINAL:
            return
        if service.check_lab_cancellation(
            job.id, node, AgentServingJobCancellationCheck(lease_token=self.lease.lease_token)
        ).cancel_requested:
            self.stopped_by_cancellation = True
            return
        if service.now - self.claimed_at < self.first_delay:
            return
        if self.fail_after is not None and self.posted >= self.fail_after:
            service.fail_job(
                job.id,
                node,
                AgentServingJobFailure(
                    lease_token=self.lease.lease_token,
                    worker_instance_id="stream-inline",
                    failure_code=self.failure_code,
                    failure_message=self.failure_message,
                    state="failed",
                ),
            )
            return
        if self.posted < len(self.deltas):
            service.append_job_chunk(
                job.id,
                node,
                AgentServingJobChunk(
                    lease_token=self.lease.lease_token,
                    sequence=self.posted,
                    delta=self.deltas[self.posted],
                ),
            )
            self.posted += 1
            return
        service.complete_job(
            job.id,
            node,
            AgentServingJobComplete(
                lease_token=self.lease.lease_token,
                worker_instance_id="stream-inline",
                state="warm",
                result=dict(self.reply),
                metrics={"inference_time_ms": 20},
                health={
                    "process": "healthy",
                    "runtime": "healthy",
                    "model": "healthy",
                    "capability": "healthy",
                },
                runtime_facts={"offline_local_only": True},
            ),
        )


class StreamInlineService(ChatInlineService):
    now: float
    worker: FakeStreamWorker
    job_row_checks = 0
    load_seconds = 0.0
    load_started: float | None = None

    def _clock(self) -> float:
        return self.now

    def _poll_job(self, job_id: uuid.UUID, timeout: float) -> ServingJob | None:
        """The load wait: the load takes `load_seconds` on the fake clock, then runs inline."""

        self.session.expire_all()
        job = self.repo.job(job_id)
        assert job is not None and job.operation != "invoke"
        if job.status in TERMINAL:
            return job
        if self.load_started is None:
            self.load_started = self.now
        if self.now - self.load_started < self.load_seconds:
            self.now += timeout
            return None
        ChatInlineService._wait_job(self, job_id, 1e18)
        return self.repo.job(job_id)

    def _terminal_job(self, job_id: uuid.UUID) -> ServingJob | None:
        self.job_row_checks += 1
        return super()._terminal_job(job_id)

    def _stream_wait(self, timeout: float) -> None:
        """One tick on the fake clock; the fake worker takes one step on the streaming job."""

        self.now += timeout
        self.session.expire_all()
        job = self.session.scalars(
            select(ServingJob).where(ServingJob.operation == "invoke")
        ).all()[-1]
        self.worker.step(self, job)


class StreamEnv:
    def __init__(self, session: Session) -> None:
        self.lab = ChatLab(session)
        self.session = session
        base = self.lab.service
        service = StreamInlineService(
            session, base.settings, base.manifests, StreamRecordingStore()
        )
        service.seen_payloads = []
        service.reply = dict(DEFAULT_REPLY)
        service.now = 1000.0
        service.worker = FakeStreamWorker()
        self.lab.service = service
        self.service = service
        self.worker = service.worker
        self.client = self.lab.client
        self.general = self.lab.general
        self.deployment = self.lab.promote()
        self._generator: Iterator[bytes] | None = None

    def stream(self) -> Iterator[bytes]:
        return self.service.stream_chat(
            request("assistant.general@2", stream=True), self.client, self.general
        )

    def _started(self) -> None:
        if self._generator is None:
            self._generator = self.stream()
            first = next(self._generator)
            assert first.startswith(b"data: {")

    @property
    def job_id(self) -> uuid.UUID:
        self._started()
        assert self.worker.lease is not None
        return self.worker.lease.job_id

    @property
    def lease_token(self) -> str:
        self._started()
        assert self.worker.lease is not None
        return self.worker.lease.lease_token

    @property
    def node(self) -> ComputeNode:
        node = self.service.repo.node(self.deployment.compute_node_id)
        assert node is not None
        return node

    def job(self) -> ServingJob:
        self.session.expire_all()
        jobs = self.session.scalars(
            select(ServingJob).where(ServingJob.operation == "invoke")
        ).all()
        return jobs[-1]

    def cancellation_requested(self) -> bool:
        assert self.worker.lease is not None
        return self.service.check_lab_cancellation(
            self.worker.lease.job_id,
            self.node,
            AgentServingJobCancellationCheck(lease_token=self.worker.lease.lease_token),
        ).cancel_requested

    def active_requests(self) -> int:
        self.session.expire_all()
        residency = self.service.repo.residency(self.deployment.id)
        assert residency is not None
        return residency.active_requests

    def gateway_request(self) -> GatewayRequest:
        self.session.expire_all()
        return self.session.scalars(select(GatewayRequest)).all()[-1]

    def gpu_lease(self) -> ServingGpuLease:
        self.session.expire_all()
        return self.session.scalars(select(ServingGpuLease)).all()[-1]

    def close(self) -> None:
        if self._generator is not None:
            self._generator.close()  # type: ignore[attr-defined]


@pytest.fixture
def stream_env(session: Session) -> Iterator[StreamEnv]:
    env = StreamEnv(session)
    yield env
    env.close()


def chunk(sequence: int, lease_token: str, delta: dict[str, Any] | None = None) -> AgentServingJobChunk:
    return AgentServingJobChunk(
        lease_token=lease_token, sequence=sequence, delta=delta or {"content": "x"}
    )


def data(frame: bytes) -> dict[str, Any] | None:
    if not frame.startswith(b"data: ") or frame == DONE:
        return None
    assert frame.endswith(b"\n\n")
    decoded = json.loads(frame[len(b"data: ") : -2])
    assert isinstance(decoded, dict)
    return decoded


def delta_text(frame: bytes) -> str:
    value = data(frame)
    if value is None or "choices" not in value:
        return ""
    return str(value["choices"][0]["delta"].get("content") or "")


def take_until_first_data(env: StreamEnv) -> list[bytes]:
    frames: list[bytes] = []
    for frame in env.stream():
        frames.append(frame)
        if frame.startswith(b"data: "):
            break
    return frames


# --- brief tests -------------------------------------------------------------------------------


def test_stream_emits_chunks_then_done(stream_env: StreamEnv) -> None:
    frames = list(stream_env.service.stream_chat(request("assistant.general@2", stream=True), stream_env.client, stream_env.general))
    assert frames[-1] == b"data: [DONE]\n\n"
    assert "".join(delta_text(f) for f in frames[:-2]) == "Hallo daar"


def test_heartbeat_before_first_token(stream_env: StreamEnv) -> None:
    stream_env.worker.delay_first_chunk(seconds=31)
    frames = take_until_first_data(stream_env)
    assert frames.count(b": keep-alive\n\n") >= 2


def test_client_disconnect_cancels_and_releases(stream_env: StreamEnv) -> None:
    generator = stream_env.service.stream_chat(request("assistant.general@2", stream=True), stream_env.client, stream_env.general)
    next(generator); generator.close()
    assert stream_env.cancellation_requested() and stream_env.active_requests() == 0
    assert stream_env.gateway_request().status == "cancelled"


def test_out_of_order_chunk_is_refused(stream_env: StreamEnv) -> None:
    with pytest.raises(ServingError) as error:
        stream_env.service.append_job_chunk(
            stream_env.job_id, stream_env.node, chunk(sequence=5, lease_token=stream_env.lease_token)
        )
    assert error.value.status_code == 409
    assert error.value.code == "CHUNK_OUT_OF_ORDER"


# --- frames ------------------------------------------------------------------------------------


def test_frames_are_openai_chunks_with_a_final_finish_and_usage(stream_env: StreamEnv) -> None:
    frames = list(stream_env.stream())
    chunks = [value for value in map(data, frames) if value is not None]
    assert all(item["object"] == "chat.completion.chunk" for item in chunks)
    assert {item["model"] for item in chunks} == {"assistant.general@2"}
    assert len({item["id"] for item in chunks}) == 1
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    final = chunks[-1]
    assert final["choices"][0]["finish_reason"] == "stop"
    assert final["choices"][0]["delta"] == {}
    assert final["usage"] == {"prompt_tokens": 15, "completion_tokens": 2, "total_tokens": 17}
    assert all("usage" not in item for item in chunks[:-1])
    assert stream_env.gateway_request().status == "completed"
    assert stream_env.gpu_lease().state == "released"
    assert stream_env.active_requests() == 0


def test_tool_call_deltas_pass_through(stream_env: StreamEnv) -> None:
    call = {"index": 0, "id": "call_0", "type": "function",
            "function": {"name": "lookup", "arguments": "{\"q\":\"x\"}"}}
    stream_env.worker.deltas = [{"tool_calls": [call]}]
    stream_env.worker.reply = {
        **DEFAULT_REPLY, "content": None, "finish_reason": "tool_calls",
        "tool_calls": [{key: value for key, value in call.items() if key != "index"}],
    }
    frames = list(stream_env.stream())
    chunks = [value for value in map(data, frames) if value is not None]
    assert chunks[0]["choices"][0]["delta"]["tool_calls"] == [call]
    assert chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"


def test_the_worker_receives_a_streaming_payload(stream_env: StreamEnv) -> None:
    list(stream_env.stream())
    assert stream_env.worker.lease is not None
    payload = stream_env.worker.lease.modality_payload
    assert payload is not None and payload["stream"] is True and payload["kind"] == "chat"
    assert isinstance(payload["stream_ref"], str) and len(payload["stream_ref"]) >= 32


def test_no_keep_alive_once_data_flows(stream_env: StreamEnv) -> None:
    stream_env.worker.delay_first_chunk(seconds=16)
    stream_env.worker.deltas = [{"content": "a"}] * 3
    stream_env.worker.reply = {**stream_env.worker.reply, "content": "aaa"}
    frames = list(stream_env.stream())
    first_data = next(index for index, frame in enumerate(frames) if frame.startswith(b"data: "))
    assert frames[:first_data] == [KEEP_ALIVE]
    assert KEEP_ALIVE not in frames[first_data:]
    assert STREAM_HEARTBEAT_SECONDS == 15


def test_stream_requires_stream_true(stream_env: StreamEnv) -> None:
    with pytest.raises(ServingError) as raised:
        next(stream_env.service.stream_chat(
            request("assistant.general@2"), stream_env.client, stream_env.general
        ))
    assert raised.value.code == "UNSUPPORTED_FIELD"
    assert stream_env.session.scalars(select(GatewayRequest)).all() == []


# --- release on every exit path ----------------------------------------------------------------


def test_disconnect_stops_the_worker_and_releases_once(stream_env: StreamEnv) -> None:
    generator = stream_env.stream()
    next(generator)
    generator.close()
    job = stream_env.job()
    assert job.status == "running"
    assert stream_env.gpu_lease().state == "released"
    assert stream_env.gpu_lease().released_at is not None
    record = stream_env.gateway_request()
    assert record.failure_code == "CANCELLED" and record.finished_at is not None
    # The worker observes the cancellation at its next delta and stops posting.
    stream_env.worker.step(stream_env.service, job)
    assert stream_env.worker.stopped_by_cancellation
    assert stream_env.worker.posted == 1
    assert stream_env.worker.lease is not None
    stream_env.service.acknowledge_lab_cancellation(
        job.id,
        stream_env.node,
        AgentServingJobCancellationAck(
            lease_token=stream_env.worker.lease.lease_token,
            worker_instance_id="stream-inline",
            state="warm",
        ),
    )
    job = stream_env.job()
    assert job.status == "cancelled" and job.failure_code == "CANCELLED"
    assert job.lease_token_hash is None
    residency = stream_env.service.repo.residency(stream_env.deployment.id)
    assert residency.active_requests == 0 and residency.state == "warm"


def test_disconnect_cleans_the_payload_and_the_stream_key(stream_env: StreamEnv) -> None:
    store = stream_env.service.payload_store
    generator = stream_env.stream()
    next(generator)
    assert store.streams and store.values
    generator.close()
    assert store.streams == {}
    assert [value for value in store.values.values() if "messages" in value] == []


def test_chunk_answer_reports_cancellation_and_stores_nothing(stream_env: StreamEnv) -> None:
    job_id, token = stream_env.job_id, stream_env.lease_token
    assert stream_env.service.append_job_chunk(
        job_id, stream_env.node, chunk(1, token)
    ).cancel_requested is False
    stream_env.close()
    answer = stream_env.service.append_job_chunk(job_id, stream_env.node, chunk(2, token))
    assert answer.cancel_requested is True
    assert stream_env.service.payload_store.streams == {}


def test_tail_reads_the_job_row_about_once_a_second_while_chunks_flow(
    stream_env: StreamEnv,
) -> None:
    """60 chunks at one per 100 ms tick: about 6 s of stream, so about 6 job-row reads, not 60."""

    stream_env.worker.deltas = [{"content": "a"}] * 60
    stream_env.worker.reply = {
        **stream_env.worker.reply,
        "content": "a" * 60,
        "usage": {"input_tokens": 15, "output_tokens": 60},
    }
    frames = list(stream_env.stream())
    assert "".join(delta_text(frame) for frame in frames) == "a" * 60
    assert stream_env.service.job_row_checks <= 10


def test_tail_reads_the_job_row_on_every_tick_without_chunks(stream_env: StreamEnv) -> None:
    stream_env.worker.delay_first_chunk(seconds=2)
    list(stream_env.stream())
    assert stream_env.service.job_row_checks >= 20


def test_a_completion_after_cancellation_is_discarded(stream_env: StreamEnv) -> None:
    job_id, token = stream_env.job_id, stream_env.lease_token
    stream_env.close()
    stream_env.service.complete_job(
        job_id,
        stream_env.node,
        AgentServingJobComplete(
            lease_token=token,
            worker_instance_id="stream-inline",
            state="warm",
            result=dict(stream_env.worker.reply),
            metrics={},
            health={},
            runtime_facts={},
        ),
    )
    job = stream_env.job()
    assert job.status == "cancelled" and job.result_reference is None
    assert stream_env.active_requests() == 0
    assert stream_env.gateway_request().status == "cancelled"


def test_completed_stream_cleans_payload_result_and_stream_key(stream_env: StreamEnv) -> None:
    store = stream_env.service.payload_store
    list(stream_env.stream())
    assert store.streams == {}
    assert store.values == {}


def test_stream_key_ttl_is_the_chat_payload_ttl(stream_env: StreamEnv) -> None:
    list(stream_env.stream())
    store = stream_env.service.payload_store
    deployment = stream_env.service.repo.deployment(stream_env.deployment.id)
    expected = stream_env.service._payload_ttl_seconds(deployment)
    assert store.chunk_ttls == [expected, expected]
    (payload_ttl,) = [ttl for payload, ttl in store.ttls if "messages" in payload]
    assert payload_ttl == expected


def test_worker_failure_before_the_first_frame_raises(stream_env: StreamEnv) -> None:
    stream_env.worker.fail_after = 0
    with pytest.raises(ServingError) as raised:
        list(stream_env.stream())
    assert raised.value.code == "RUNTIME_UNAVAILABLE"
    assert stream_env.gpu_lease().state == "failed"
    assert stream_env.active_requests() == 0
    assert stream_env.gateway_request().status == "failed"
    assert stream_env.service.payload_store.streams == {}


def test_worker_failure_after_a_frame_ends_with_an_error_frame(stream_env: StreamEnv) -> None:
    stream_env.worker.fail_after = 1
    frames = list(stream_env.stream())
    assert frames[-1] == DONE
    error = data(frames[-2])
    # The worker's own message never reaches the caller (it can name the concrete model).
    assert error == {
        "error": {
            "code": "RUNTIME_UNAVAILABLE",
            "message": "the local model could not answer this request",
        }
    }
    assert delta_text(frames[0]) == "Hallo"
    assert stream_env.gpu_lease().state == "failed"
    assert stream_env.active_requests() == 0
    record = stream_env.gateway_request()
    assert record.status == "failed" and record.failure_code == "RUNTIME_UNAVAILABLE"


def test_heartbeat_then_failure_is_an_error_frame(stream_env: StreamEnv) -> None:
    """Once a keep-alive went out the HTTP status is sent too: the error becomes a frame."""

    stream_env.worker.delay_first_chunk(seconds=20)
    stream_env.worker.fail_after = 0
    frames = list(stream_env.stream())
    assert frames[0] == KEEP_ALIVE and frames[-1] == DONE
    assert data(frames[-2]) == {
        "error": {
            "code": "RUNTIME_UNAVAILABLE",
            "message": "the local model could not answer this request",
        }
    }
    assert stream_env.active_requests() == 0


def test_gateway_deadline_cancels_the_job_and_releases(stream_env: StreamEnv) -> None:
    stream_env.worker.paused = True
    frames = list(stream_env.stream())
    assert frames[-1] == DONE
    assert data(frames[-2])["error"]["code"] == "REQUEST_TIMEOUT"  # type: ignore[index]
    assert stream_env.cancellation_requested()
    assert stream_env.gpu_lease().state == "failed"
    assert stream_env.active_requests() == 0
    assert stream_env.gateway_request().status == "failed"


def test_disconnect_while_failure_frame_is_pending_releases_once(stream_env: StreamEnv) -> None:
    stream_env.worker.fail_after = 1
    generator = stream_env.stream()
    assert delta_text(next(generator)) == "Hallo"
    error_frame = next(generator)
    assert data(error_frame)["error"]["code"] == "RUNTIME_UNAVAILABLE"  # type: ignore[index]
    generator.close()
    assert stream_env.active_requests() == 0
    assert stream_env.gateway_request().status == "failed"
    assert stream_env.gpu_lease().state == "failed"


def test_invalid_delta_is_refused_at_the_chunk_endpoint(stream_env: StreamEnv) -> None:
    for delta in ({"content": 5}, {"role": "user"}, {"made_up": "x"}):
        with pytest.raises(ServingError) as raised:
            stream_env.service.append_job_chunk(
                stream_env.job_id, stream_env.node, chunk(1, stream_env.lease_token, delta)
            )
        assert raised.value.code == "INVALID_OUTPUT"


def test_chunk_endpoint_accepts_only_the_leased_node_and_token(stream_env: StreamEnv) -> None:
    job_id = stream_env.job_id
    with pytest.raises(ServingError) as raised:
        stream_env.service.append_job_chunk(job_id, stream_env.node, chunk(1, "w" * 32))
    assert (raised.value.status_code, raised.value.code) == (409, "LEASE_TIMEOUT")
    other = ComputeNode(
        key="other-node", hostname="other-node", display_name="other", enabled=True,
        liveness_state="online",
    )
    stream_env.session.add(other)
    stream_env.session.flush()
    with pytest.raises(ServingError) as raised:
        stream_env.service.append_job_chunk(job_id, other, chunk(1, stream_env.lease_token))
    assert raised.value.status_code == 403
    stream_env.session.rollback()
    stream_env.service.append_job_chunk(job_id, stream_env.node, chunk(1, stream_env.lease_token))


def test_chunk_endpoint_refuses_a_non_streaming_job(stream_env: StreamEnv) -> None:
    deployment = stream_env.service.repo.deployment(stream_env.deployment.id)
    node = stream_env.node
    reference = stream_env.service.payload_store.put({"kind": "chat", "messages": []}, 60)
    job = stream_env.service._enqueue_job(
        deployment, "invoke", payload_reference=reference, key_suffix=f"plain-{uuid.uuid4()}"
    )
    lease = stream_env.service.claim_next(node)
    assert lease is not None and lease.job_id == job.id
    with pytest.raises(ServingError) as raised:
        stream_env.service.append_job_chunk(job.id, node, chunk(0, lease.lease_token))
    assert (raised.value.status_code, raised.value.code) == (409, "STREAM_NOT_REQUESTED")


# --- ruling 1: one owner decrements the residency counter --------------------------------------


def test_worker_failure_does_not_decrement_the_counter_itself(stream_env: StreamEnv) -> None:
    """Two admitted requests; one fails at the worker. The counter ends at exactly 1."""

    deployment = stream_env.service.repo.deployment(stream_env.deployment.id)
    deployment.max_concurrency = 2
    stream_env.session.commit()
    generator = stream_env.stream()
    assert delta_text(next(generator)) == "Hallo"
    assert stream_env.active_requests() == 1
    # Scheduling is not under test: the first request's reservation is made small enough that the
    # measured card admits a second request on the same resident deployment.
    first_lease = stream_env.gpu_lease()
    first_lease.reserved_vram_bytes = 0
    first_lease.materialized_vram_bytes = 0
    stream_env.session.commit()
    stream_env.service.worker_failure = "RUNTIME_UNAVAILABLE"
    with pytest.raises(ServingError) as raised:
        stream_env.lab.invoke("assistant.general@2")
    assert raised.value.code == "RUNTIME_UNAVAILABLE"
    assert stream_env.active_requests() == 1
    generator.close()
    assert stream_env.active_requests() == 0


def test_fail_job_leaves_the_counter_to_its_owner(stream_env: StreamEnv) -> None:
    job_id, token = stream_env.job_id, stream_env.lease_token
    assert stream_env.active_requests() == 1
    stream_env.service.fail_job(
        job_id,
        stream_env.node,
        AgentServingJobFailure(
            lease_token=token,
            worker_instance_id="stream-inline",
            failure_code="INPUT_TOO_LONG",
            failure_message="too long",
        ),
    )
    assert stream_env.active_requests() == 1


def test_generation_timeout_is_request_scoped() -> None:
    assert "GENERATION_TIMEOUT" in CLIENT_INPUT_FAILURE_CODES


def test_generation_timeout_leaves_the_deployment_servable(stream_env: StreamEnv) -> None:
    stream_env.worker.fail_after = 1
    stream_env.worker.failure_code = "GENERATION_TIMEOUT"
    frames = list(stream_env.stream())
    assert data(frames[-2])["error"]["code"] == "GENERATION_TIMEOUT"  # type: ignore[index]
    residency = stream_env.service.repo.residency(stream_env.deployment.id)
    assert residency.state == "warm" and residency.failure_code is None


# --- payload store ----------------------------------------------------------------------------


def test_memory_store_appends_and_reads_chunks_from_an_offset() -> None:
    store = MemoryPayloadStore()
    assert store.append_chunk("ref", {"content": "a"}, 60) == 1
    assert store.append_chunk("ref", {"content": "b"}, 60) == 2
    assert store.chunk_count("ref") == 2
    assert store.read_chunks("ref", 0) == [{"content": "a"}, {"content": "b"}]
    assert store.read_chunks("ref", 1) == [{"content": "b"}]
    assert store.read_chunks("ref", 2) == []
    store.delete_stream("ref")
    assert store.read_chunks("ref", 0) == [] and store.chunk_count("ref") == 0


class FakeRedis:
    def __init__(self) -> None:
        self.lists: dict[str, list[str]] = {}
        self.expiries: dict[str, int] = {}
        self.calls: list[str] = []

    def pipeline(self) -> FakeRedis:
        return self

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def rpush(self, key: str, value: str) -> FakeRedis:
        self.calls.append("rpush")
        self.lists.setdefault(key, []).append(value)
        return self

    def expire(self, key: str, seconds: int) -> FakeRedis:
        self.calls.append("expire")
        self.expiries[key] = seconds
        return self

    def execute(self) -> list[Any]:
        return [len(next(iter(self.lists.values()))), True]

    def lrange(self, key: str, start: int, end: int) -> list[str]:
        assert end == -1
        return self.lists.get(key, [])[start:]

    def llen(self, key: str) -> int:
        return len(self.lists.get(key, []))

    def delete(self, key: str) -> None:
        self.lists.pop(key, None)


def test_redis_store_uses_a_list_key_with_rpush_expire_and_lrange() -> None:
    store = RedisPayloadStore.__new__(RedisPayloadStore)
    fake = FakeRedis()
    store.client = fake  # type: ignore[assignment]
    assert store.append_chunk("abc", {"content": "Hallo"}, 210) == 1
    assert fake.calls == ["rpush", "expire"]
    assert fake.expiries == {"modelforge:serving-stream:abc": 210}
    assert store.read_chunks("abc", 0) == [{"content": "Hallo"}]
    assert store.chunk_count("abc") == 1
    store.delete_stream("abc")
    assert fake.lists == {}


# --- review round 1 ----------------------------------------------------------------------------


def test_cold_load_longer_than_30_seconds_sends_keep_alives(stream_env: StreamEnv) -> None:
    """Review focus 2: a 77 s class cold load keeps the client's connection alive."""

    residency = stream_env.service.repo.residency(stream_env.deployment.id)
    assert residency is not None and residency.state == "cold"
    stream_env.service.load_seconds = 31
    frames = list(stream_env.stream())
    first_data = next(index for index, frame in enumerate(frames) if frame.startswith(b"data: "))
    assert frames[:first_data].count(KEEP_ALIVE) >= 2
    assert set(frames[:first_data]) == {KEEP_ALIVE}
    assert "".join(delta_text(frame) for frame in frames) == "Hallo daar"
    assert frames[-1] == DONE
    record = stream_env.gateway_request()
    assert record.status == "completed" and record.cold is True


def test_delivery_failure_is_request_scoped(stream_env: StreamEnv) -> None:
    """A chunk the control plane could not take fails that request only; the next is served."""

    assert "STREAM_DELIVERY_FAILED" in CLIENT_INPUT_FAILURE_CODES
    stream_env.worker.fail_after = 1
    stream_env.worker.failure_code = "STREAM_DELIVERY_FAILED"
    frames = list(stream_env.stream())
    assert data(frames[-2])["error"]["code"] == "STREAM_DELIVERY_FAILED"  # type: ignore[index]
    residency = stream_env.service.repo.residency(stream_env.deployment.id)
    assert residency.state == "warm" and residency.failure_code is None
    assert stream_env.active_requests() == 0
    stream_env.service.worker = stream_env.worker = FakeStreamWorker()
    frames = list(stream_env.stream())
    assert "".join(delta_text(frame) for frame in frames) == "Hallo daar"
    assert stream_env.gateway_request().status == "completed"


def test_stream_ref_is_read_from_the_job_not_the_payload(stream_env: StreamEnv) -> None:
    job_id, token = stream_env.job_id, stream_env.lease_token
    job = stream_env.job()
    assert job.result_summary["stream_ref"] == stream_env.worker.lease.modality_payload["stream_ref"]  # type: ignore[union-attr]
    store = stream_env.service.payload_store
    store.values.clear()  # the chat payload is not needed to take a chunk
    answer = stream_env.service.append_job_chunk(job_id, stream_env.node, chunk(1, token))
    assert answer.cancel_requested is False
