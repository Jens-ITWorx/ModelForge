"""The public OpenAI-format routes: /v1/chat/completions (plain and streamed) and /v1/models.

The full gateway path runs: the route, the pre-body credential check, the GPU lease and the
serving job, with the runtime worker's side inline (tests.test_chat_streaming).
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from starlette.requests import ClientDisconnect

from modelforge_api.api.routes.serving import get_serving_service
from modelforge_api.domain.projects import ProjectCreate, ProjectRequirementCreate
from modelforge_api.domain.serving import ServiceClientCreate
from modelforge_api.main import app
from modelforge_api.persistence.models import Base, GatewayRequest, ServiceClient
from modelforge_api.services.projects import ProjectService
from modelforge_api.settings import get_settings
from tests.test_chat_serving import DEFAULT_REPLY
from tests.test_chat_streaming import FakeStreamWorker, StreamEnv, StreamInlineService

pytest_plugins = ["tests.test_serving"]

TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "lookup",
        "description": "Zoek iets op",
        "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
    },
}
TOOL_CALL: dict[str, Any] = {
    "id": "call_0",
    "type": "function",
    "function": {"name": "lookup", "arguments": "{\"q\":\"x\"}"},
}
CONCRETE_NAMES = ("gemma", "qwen", "modelforge-")
PROVENANCE = (
    "X-ModelForge-Request-Id",
    "X-ModelForge-Deployment",
    "X-ModelForge-Model-Revision",
    "X-ModelForge-Artifact-Digest",
)
LEAKY_MESSAGE = "ollama: model modelforge-6666:approved (gemma4:12b) failed"


def body(model: str, **fields: Any) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": "Hoi"}], **fields}


class RouteStreamService(StreamInlineService):
    """Holds the stream after the first delta until `release_hold` is set (real time)."""

    hold: threading.Event | None = None

    def _stream_wait(self, timeout: float) -> None:
        if SCOPE_EVENTS:
            STREAM_SAW_SCOPE.append(SCOPE_EVENTS[-1])
        if self.hold is not None and self.worker.posted >= 1:
            assert self.hold.wait(10), "the test never released the held stream"
        super()._stream_wait(timeout)


@dataclass
class RouteEnv:
    stream: StreamEnv
    client: TestClient
    keys: dict[str, str]
    scope_events: list[str]

    @property
    def service(self) -> RouteStreamService:
        service = self.stream.service
        assert isinstance(service, RouteStreamService)
        return service

    def headers(self, model: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.keys[model]}"}

    def post(self, model: str, **fields: Any) -> Any:
        return self.client.post(
            "/v1/chat/completions", headers=self.headers(model), json=body(model, **fields)
        )


def _project_client(
    service: StreamInlineService, project: str, capability: str, *, production: bool = True
) -> str:
    created = service.create_client(
        ServiceClientCreate(
            name=f"{project}-" + capability.replace(".", "-").replace("@", "-v"),
            allowed_capabilities=[capability],
            project_key=project,
            integration_environment="lab",
            purpose="OpenAI route test",
            credential_expires_at=datetime.now(UTC) + timedelta(days=30),
            workload_priority="interactive",
        )
    )
    if production:
        row = service.session.get(ServiceClient, created.id)
        assert row is not None
        row.integration_environment = "production"
        service.session.commit()
    return created.credential


@pytest.fixture
def session() -> Iterator[Session]:
    """Own engine: the app runs the route in worker threads, so the in-memory SQLite connection
    must be shareable across threads (another module's `session` fixture can win in a full run).
    """

    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as value:
        yield value
    engine.dispose()


SCOPE_EVENTS: list[str] = []
STREAM_SAW_SCOPE: list[str] = []
_SCOPED: dict[str, Any] = {}


def request_scope() -> Iterator[None]:
    SCOPE_EVENTS.append("open")
    yield
    SCOPE_EVENTS.append("closed")


def scoped_service(_scope: Annotated[None, Depends(request_scope, scope="request")] = None) -> Any:
    """Stands where get_serving_service stands: its session is a request-scoped yield dependency.

    Callable without arguments too: the pre-body credential check calls the override directly.
    """

    return _SCOPED["service"]


@pytest.fixture
def route_env(session: Session) -> Iterator[RouteEnv]:
    env = StreamEnv(session)
    base = env.service
    service = RouteStreamService(session, base.settings, base.manifests, base.payload_store)
    service.seen_payloads = []
    service.reply = dict(DEFAULT_REPLY)
    service.now = base.now
    service.worker = env.worker
    env.lab.service = env.service = service
    env.lab.promote("assistant.code@1")
    projects = ProjectService(service)
    for key in ("portfolio", "privatemuse"):
        projects.create(ProjectCreate(key=key, name=key, description="route test", owner="Alice"))
    bindings = (
        ("portfolio", "assistant.general@2"),
        ("portfolio", "assistant.code@1"),
        ("privatemuse", "assistant.creative@1"),
    )
    keys: dict[str, str] = {}
    for project, capability in bindings:
        projects.bind(
            project, ProjectRequirementCreate(capability=capability, migration_support="reindex")
        )
        keys[capability] = _project_client(service, project, capability)
    SCOPE_EVENTS.clear()
    STREAM_SAW_SCOPE.clear()
    _SCOPED["service"] = service
    app.dependency_overrides[get_settings] = lambda: service.settings
    app.dependency_overrides[get_serving_service] = scoped_service
    try:
        yield RouteEnv(env, TestClient(app), keys, SCOPE_EVENTS)
    finally:
        app.dependency_overrides.clear()
        _SCOPED.clear()
        env.close()


def sse_data(lines: list[str]) -> list[dict[str, Any]]:
    return [
        json.loads(line[len("data: ") :])
        for line in lines
        if line.startswith("data: ") and line != "data: [DONE]"
    ]


def assert_no_concrete_name(text: str) -> None:
    lowered = text.lower()
    for name in CONCRETE_NAMES:
        assert name not in lowered, f"{name!r} leaked into the body"


# --- brief tests -------------------------------------------------------------------------------


def test_non_streaming_completion_shape(route_env: RouteEnv) -> None:
    r = route_env.post("assistant.general@2")
    assert r.status_code == 200 and r.json()["model"] == "assistant.general@2"
    assert r.json()["choices"][0]["message"]["content"] == "Klaar."
    assert "gemma" not in r.text and r.headers["X-ModelForge-Deployment"]


def test_streaming_completion_is_sse(route_env: RouteEnv) -> None:
    with route_env.client.stream(
        "POST",
        "/v1/chat/completions",
        headers=route_env.headers("assistant.general@2"),
        json=body("assistant.general@2", stream=True),
    ) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        assert [line for line in r.iter_lines() if line][-1] == "data: [DONE]"


def test_tool_call_round_trip(route_env: RouteEnv) -> None:
    route_env.service.reply = {
        **DEFAULT_REPLY,
        "content": None,
        "finish_reason": "tool_calls",
        "tool_calls": [TOOL_CALL],
    }
    r = route_env.post("assistant.code@1", tools=[TOOL])
    assert r.status_code == 200, r.text
    choice = r.json()["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"]["tool_calls"] == [TOOL_CALL]
    assert choice["message"]["content"] is None
    assert route_env.service.seen_payloads[-1]["tools"] == [TOOL]


def test_unknown_capability_is_404(route_env: RouteEnv) -> None:
    r = route_env.client.post(
        "/v1/chat/completions",
        headers=route_env.headers("assistant.general@2"),
        json=body("gemma4:12b"),
    )
    assert r.status_code == 404 and r.json()["error"]["code"] == "CAPABILITY_NOT_FOUND"
    assert_no_concrete_name(r.text)


def test_creative_with_tools_is_422(route_env: RouteEnv) -> None:
    r = route_env.post("assistant.creative@1", tools=[TOOL])
    assert r.status_code == 422
    error = r.json()["error"]
    assert error["code"] and error["message"] and error["correlation_id"]


# --- non-streaming -----------------------------------------------------------------------------


def test_non_streaming_body_and_provenance(route_env: RouteEnv) -> None:
    r = route_env.post("assistant.general@2")
    assert r.status_code == 200
    payload = r.json()
    request_id = r.headers["X-ModelForge-Request-Id"]
    assert payload["id"] == f"chatcmpl-{request_id.replace('-', '')}"
    assert payload["object"] == "chat.completion" and isinstance(payload["created"], int)
    assert payload["choices"] == [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "Klaar."},
            "finish_reason": "stop",
        }
    ]
    assert payload["usage"] == {"prompt_tokens": 15, "completion_tokens": 3, "total_tokens": 18}
    assert r.headers["X-ModelForge-Deployment"] == str(route_env.stream.deployment.id)
    assert r.headers["X-ModelForge-Artifact-Digest"].startswith("sha256:")
    assert all(r.headers[name] for name in PROVENANCE)
    assert_no_concrete_name(r.text)


def test_gateway_record_names_the_capability_not_the_model(route_env: RouteEnv) -> None:
    r = route_env.post("assistant.general@2")
    record = route_env.stream.gateway_request()
    assert str(record.request_id) == r.headers["X-ModelForge-Request-Id"]
    assert record.status == "completed"
    assert (record.capability_key, record.capability_version) == ("assistant.general", 2)


def test_request_fields_reach_the_worker(route_env: RouteEnv) -> None:
    r = route_env.post(
        "assistant.general@2",
        temperature=0.2,
        max_tokens=64,
        stop=["\n\n"],
        response_format={"type": "json_object"},
    )
    assert r.status_code == 200
    payload = route_env.service.seen_payloads[-1]
    assert payload["capability"] == "assistant.general"
    assert payload["temperature"] == 0.2 and payload["max_tokens"] == 64
    assert payload["stop"] == ["\n\n"]
    assert payload["response_format"] == {"type": "json_object"}


def test_unsupported_field_is_422(route_env: RouteEnv) -> None:
    r = route_env.post("assistant.general@2", logprobs=True)
    assert r.status_code == 422
    assert route_env.service.seen_payloads == []


def test_image_content_is_422(route_env: RouteEnv) -> None:
    r = route_env.client.post(
        "/v1/chat/completions",
        headers=route_env.headers("assistant.general@2"),
        json={
            "model": "assistant.general@2",
            "messages": [
                {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "x"}}]}
            ],
        },
    )
    assert r.status_code == 422


def test_capability_not_granted_is_401(route_env: RouteEnv) -> None:
    r = route_env.client.post(
        "/v1/chat/completions",
        headers=route_env.headers("assistant.general@2"),
        json=body("assistant.code@1"),
    )
    assert r.status_code == 401 and r.json()["error"]["code"] == "CAPABILITY_NOT_AUTHORIZED"


def test_missing_credential_is_401(route_env: RouteEnv) -> None:
    r = route_env.client.post("/v1/chat/completions", json=body("assistant.general@2"))
    assert r.status_code == 401


def test_input_over_the_context_budget_is_413_before_gpu_work(route_env: RouteEnv) -> None:
    # The gateway body limit equals the input budget by default, so raise it to reach the
    # budget check itself.
    wider = route_env.service.settings.model_copy(update={"gateway_max_payload_bytes": 200_000})
    app.dependency_overrides[get_settings] = lambda: wider
    r = route_env.client.post(
        "/v1/chat/completions",
        headers=route_env.headers("assistant.general@2"),
        json={
            "model": "assistant.general@2",
            "messages": [{"role": "user", "content": "woord " * 12_000}],
        },
    )
    assert r.status_code == 413 and r.json()["error"]["code"] == "INPUT_TOO_LONG"
    assert route_env.service.seen_payloads == []
    assert route_env.stream.session.scalars(select(GatewayRequest)).all() == []


def test_body_over_the_gateway_limit_is_413(route_env: RouteEnv) -> None:
    r = route_env.client.post(
        "/v1/chat/completions",
        headers=route_env.headers("assistant.general@2"),
        json={
            "model": "assistant.general@2",
            "messages": [{"role": "user", "content": "woord " * 12_000}],
        },
    )
    assert r.status_code == 413
    assert route_env.service.seen_payloads == []


# --- worker failure codes reach the caller with their own status -------------------------------

WORKER_STATUS = [
    ("INPUT_TOO_LONG", 413),
    ("INVALID_INPUT", 422),
    ("MODEL_OUTPUT_REJECTED", 502),
    ("GENERATION_TIMEOUT", 504),
    ("STREAM_DELIVERY_FAILED", 502),
    ("RUNTIME_UNAVAILABLE", 503),
]


@pytest.mark.parametrize(("code", "status"), WORKER_STATUS)
def test_worker_failure_status_non_streaming(route_env: RouteEnv, code: str, status: int) -> None:
    route_env.service.worker_failure = code
    route_env.service.worker_failure_message = LEAKY_MESSAGE
    r = route_env.post("assistant.general@2")
    assert r.status_code == status
    assert r.json()["error"]["code"] == code
    assert_no_concrete_name(r.text)
    assert route_env.stream.gpu_lease().state != "active"


@pytest.mark.parametrize(("code", "status"), WORKER_STATUS)
def test_worker_failure_status_before_stream_output(
    route_env: RouteEnv, code: str, status: int
) -> None:
    route_env.service.worker.fail_after = 0
    route_env.service.worker.failure_code = code
    route_env.service.worker.failure_message = LEAKY_MESSAGE
    r = route_env.post("assistant.general@2", stream=True)
    assert r.status_code == status
    assert r.headers["content-type"].startswith("application/json")
    assert r.json()["error"]["code"] == code
    assert_no_concrete_name(r.text)
    assert route_env.stream.active_requests() == 0
    assert route_env.stream.gpu_lease().state != "active"


# --- streaming ---------------------------------------------------------------------------------


def test_streaming_headers_frames_and_provenance(route_env: RouteEnv) -> None:
    with route_env.client.stream(
        "POST",
        "/v1/chat/completions",
        headers=route_env.headers("assistant.general@2"),
        json=body("assistant.general@2", stream=True),
    ) as r:
        assert r.status_code == 200
        assert r.headers["Cache-Control"] == "no-cache"
        assert r.headers["X-Accel-Buffering"] == "no"
        assert r.headers["X-ModelForge-Deployment"] == str(route_env.stream.deployment.id)
        assert all(r.headers[name] for name in PROVENANCE)
        lines = [line for line in r.iter_lines() if line]
    chunks = sse_data(lines)
    request_id = r.headers["X-ModelForge-Request-Id"]
    assert {chunk["id"] for chunk in chunks} == {f"chatcmpl-{request_id.replace('-', '')}"}
    assert {chunk["model"] for chunk in chunks} == {"assistant.general@2"}
    text = "".join(chunk["choices"][0]["delta"].get("content") or "" for chunk in chunks)
    assert text == "Hallo daar"
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
    assert_no_concrete_name("\n".join(lines))
    record = route_env.stream.gateway_request()
    assert str(record.request_id) == request_id and record.status == "completed"
    assert route_env.stream.gpu_lease().state == "released"
    assert route_env.stream.active_requests() == 0


def test_streaming_error_after_output_is_a_sanitized_frame(route_env: RouteEnv) -> None:
    route_env.service.worker.fail_after = 1
    route_env.service.worker.failure_code = "RUNTIME_UNAVAILABLE"
    route_env.service.worker.failure_message = LEAKY_MESSAGE
    with route_env.client.stream(
        "POST",
        "/v1/chat/completions",
        headers=route_env.headers("assistant.general@2"),
        json=body("assistant.general@2", stream=True),
    ) as r:
        assert r.status_code == 200
        lines = [line for line in r.iter_lines() if line]
    assert lines[-1] == "data: [DONE]"
    error = json.loads(lines[-2][len("data: ") :])["error"]
    assert error["code"] == "RUNTIME_UNAVAILABLE" and error["message"]
    assert_no_concrete_name("\n".join(lines))
    assert route_env.stream.active_requests() == 0


def test_db_session_stays_open_while_the_stream_runs(route_env: RouteEnv) -> None:
    with route_env.client.stream(
        "POST",
        "/v1/chat/completions",
        headers=route_env.headers("assistant.general@2"),
        json=body("assistant.general@2", stream=True),
    ) as r:
        lines = [line for line in r.iter_lines() if line]
    assert lines[-1] == "data: [DONE]"
    assert route_env.stream.gateway_request().status == "completed"
    # The request-scoped dependency (where get_session sits) was open at every stream tick and
    # closed once, after the stream.
    assert STREAM_SAW_SCOPE and set(STREAM_SAW_SCOPE) == {"open"}
    assert route_env.scope_events[-2:] == ["open", "closed"]


# --- client disconnect through the real ASGI app ----------------------------------------------


async def _drive_and_disconnect(
    route_env: RouteEnv, *, spec_version: str | None, observed: dict[str, Any]
) -> None:
    hold = route_env.service.hold
    assert hold is not None
    request_body = json.dumps(body("assistant.general@2", stream=True)).encode()
    first_data = asyncio.Event()
    body_sent = False
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0", **({"spec_version": spec_version} if spec_version else {})},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/v1/chat/completions",
        "raw_path": b"/v1/chat/completions",
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(request_body)).encode()),
            (
                b"authorization",
                f"Bearer {route_env.keys['assistant.general@2']}".encode(),
            ),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
        "state": {},
    }

    async def receive() -> dict[str, Any]:
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": request_body, "more_body": False}
        await first_data.wait()
        # The worker may continue now: its next delta lets the held next() return, and the
        # stream then sees the disconnect instead of a further frame.
        hold.set()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            observed["status"] = message["status"]
            return
        chunk = message.get("body", b"")
        if first_data.is_set():
            if spec_version == "2.4":
                raise OSError("client went away")
            observed["after_disconnect"].append(chunk)
            return
        observed["frames"].append(chunk)
        if chunk.startswith(b"data: "):
            first_data.set()
            if spec_version == "2.4":
                # No disconnect message on 2.4: the next send fails instead.
                hold.set()

    try:
        await asyncio.wait_for(app(scope, receive, send), timeout=20)
    except (OSError, ClientDisconnect):
        # The server's failed send surfaces to the server, which drops the connection.
        assert spec_version == "2.4"
        observed["send_failed"] = True


@pytest.mark.parametrize("spec_version", [None, "2.4"])
def test_client_disconnect_through_the_route_cancels_and_releases(
    route_env: RouteEnv, spec_version: str | None
) -> None:
    before = route_env.stream.active_requests()
    route_env.service.hold = threading.Event()
    observed: dict[str, Any] = {"frames": [], "after_disconnect": []}
    asyncio.run(_drive_and_disconnect(route_env, spec_version=spec_version, observed=observed))
    assert observed["status"] == 200
    assert observed["frames"][-1].startswith(b"data: {")
    assert b"data: [DONE]" not in b"".join(observed["after_disconnect"])
    assert route_env.stream.cancellation_requested()
    lease = route_env.stream.gpu_lease()
    assert lease.state != "active" and lease.released_at is not None
    assert route_env.stream.active_requests() == before
    record = route_env.stream.gateway_request()
    assert record.status == "cancelled" and record.failure_code == "CANCELLED"


# --- cold load header and the primed generator ------------------------------------------------


def test_cold_load_header_non_streaming(route_env: RouteEnv) -> None:
    first = route_env.post("assistant.general@2")
    second = route_env.post("assistant.general@2")
    assert first.status_code == second.status_code == 200
    assert first.headers["X-ModelForge-Cold-Load"] == "true"
    assert second.headers["X-ModelForge-Cold-Load"] == "false"


def _streamed_cold_header(route_env: RouteEnv) -> str:
    route_env.service.worker = route_env.stream.worker = FakeStreamWorker()
    with route_env.client.stream(
        "POST",
        "/v1/chat/completions",
        headers=route_env.headers("assistant.general@2"),
        json=body("assistant.general@2", stream=True),
    ) as r:
        assert r.status_code == 200
        list(r.iter_lines())
        return str(r.headers["X-ModelForge-Cold-Load"])


def test_cold_load_header_streaming(route_env: RouteEnv) -> None:
    assert _streamed_cold_header(route_env) == "true"
    assert _streamed_cold_header(route_env) == "false"


def test_primed_stream_is_closed_when_the_response_cannot_be_built(
    route_env: RouteEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    import modelforge_api.api.routes.serving as serving_routes

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("response construction failed")

    before = route_env.stream.active_requests()
    monkeypatch.setattr(serving_routes, "_ChatEventStream", broken)
    with pytest.raises(RuntimeError):
        route_env.post("assistant.general@2", stream=True)
    assert route_env.stream.active_requests() == before
    lease = route_env.stream.gpu_lease()
    assert lease.state != "active" and lease.released_at is not None
    assert route_env.stream.gateway_request().status == "cancelled"


# --- /v1/models --------------------------------------------------------------------------------


def test_models_lists_the_granted_capability(route_env: RouteEnv) -> None:
    r = route_env.client.get("/v1/models", headers=route_env.headers("assistant.code@1"))
    assert r.status_code == 200
    assert r.json() == {
        "object": "list",
        "data": [
            {"id": "assistant.code@1", "object": "model", "owned_by": "modelforge"}
        ],
    }
    assert_no_concrete_name(r.text)


def test_models_lists_creative_for_privatemuse(route_env: RouteEnv) -> None:
    r = route_env.client.get("/v1/models", headers=route_env.headers("assistant.creative@1"))
    assert [item["id"] for item in r.json()["data"]] == ["assistant.creative@1"]


def test_fresh_worker_after_stream(route_env: RouteEnv) -> None:
    """A second streamed request after a completed one is served (no leftover state)."""

    for _ in range(2):
        route_env.service.worker = route_env.stream.worker = FakeStreamWorker()
        r = route_env.post("assistant.general@2", stream=True)
        assert r.status_code == 200 and r.text.rstrip().endswith("data: [DONE]")
