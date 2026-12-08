from __future__ import annotations

from dataclasses import dataclass

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_CONSECUTIVE_EMPTY_REQUEST_EVENTS = 32
MAX_TOTAL_EMPTY_REQUEST_EVENTS = 128
MAX_REQUEST_BODY_EVENTS = 4096


@dataclass(frozen=True, slots=True)
class RequestBodyTooLarge(Exception):
    limit_bytes: int


@dataclass(frozen=True, slots=True)
class RequestBodyProgressExhausted(Exception):
    received_events: int
    empty_events: int


@dataclass(frozen=True, slots=True)
class InvalidContentLength(Exception):
    message: str


class RequestBodyLimitMiddleware:
    """Reject declared or streamed oversized bodies before application parsing.

    The receive wrapper forwards chunks only while the cumulative size is within the configured
    boundary. It raises as soon as the next chunk crosses the limit and never drains or buffers the
    remaining request body. It also rejects a body stream that exceeds the fixed request-event or
    empty-progress budgets, preventing an immediately-ready sequence of empty ASGI frames from
    spinning indefinitely without yielding useful input.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _declared_length(scope: Scope) -> int | None:
        values = [
            value for name, value in scope.get("headers", []) if name.lower() == b"content-length"
        ]
        if not values:
            return None
        if len(values) != 1:
            raise ValueError("multiple content-length headers are not accepted")
        try:
            rendered = values[0].decode("ascii")
            if not rendered.isdecimal():
                raise ValueError("content-length must be an unsigned decimal integer")
            return int(rendered)
        except UnicodeDecodeError as exc:
            raise ValueError("content-length must be ASCII") from exc

    @staticmethod
    async def _error_response(
        scope: Scope,
        receive: Receive,
        send: Send,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, int] | None = None,
    ) -> None:
        state = scope.get("state", {})
        correlation_id = state.get("correlation_id", "unknown")
        response = JSONResponse(
            status_code=status_code,
            content={
                "error": {
                    "code": code,
                    "message": message,
                    "correlation_id": correlation_id,
                    "details": details or {},
                }
            },
            headers={
                "X-Correlation-ID": str(correlation_id),
                **(
                    {"Cache-Control": "no-store"}
                    if scope.get("path") == "/api/v1/operator/login"
                    else {}
                ),
            },
        )
        await response(scope, receive, send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        configured_limit: int | None = None
        headers_checked = False
        received_bytes = 0
        received_events = 0
        empty_events = 0
        consecutive_empty_events = 0
        request_error: (
            InvalidContentLength | RequestBodyTooLarge | RequestBodyProgressExhausted | None
        ) = None

        async def limited_receive() -> Message:
            nonlocal configured_limit, headers_checked
            nonlocal consecutive_empty_events, empty_events, received_bytes
            nonlocal received_events, request_error
            if not headers_checked:
                candidate_limit = state.get("request_body_limit_bytes")
                if not isinstance(candidate_limit, int) or candidate_limit < 0:
                    raise RuntimeError("request body limit was not established before routing")
                configured_limit = candidate_limit
                headers_checked = True
                try:
                    declared_length = self._declared_length(scope)
                except ValueError as exc:
                    request_error = InvalidContentLength(str(exc))
                    state["request_body_error_status_code"] = 400
                    raise request_error from exc
                if declared_length is not None and declared_length > configured_limit:
                    request_error = RequestBodyTooLarge(configured_limit)
                    state["request_body_error_status_code"] = 413
                    raise request_error
            message = await receive()
            if message["type"] == "http.request":
                if configured_limit is None:  # pragma: no cover - guarded before receive
                    raise RuntimeError("request body limit was not established before routing")
                received_events += 1
                body = message.get("body", b"")
                received_bytes += len(body)
                if received_bytes > configured_limit:
                    request_error = RequestBodyTooLarge(configured_limit)
                    state["request_body_error_status_code"] = 413
                    raise request_error
                if body:
                    consecutive_empty_events = 0
                elif message.get("more_body", False):
                    empty_events += 1
                    consecutive_empty_events += 1
                else:
                    consecutive_empty_events = 0
                if (
                    received_events > MAX_REQUEST_BODY_EVENTS
                    or empty_events > MAX_TOTAL_EMPTY_REQUEST_EVENTS
                    or consecutive_empty_events > MAX_CONSECUTIVE_EMPTY_REQUEST_EVENTS
                ):
                    request_error = RequestBodyProgressExhausted(
                        received_events=received_events,
                        empty_events=empty_events,
                    )
                    state["request_body_error_status_code"] = 400
                    raise request_error
            return message

        response_started = False

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            # FastAPI deliberately converts arbitrary request-body receive failures to a generic
            # 400. Once this middleware has observed a boundary violation, suppress that parser
            # response and emit the boundary's typed response after the inner app unwinds.
            if request_error is not None:
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except (InvalidContentLength, RequestBodyProgressExhausted, RequestBodyTooLarge) as exc:
            request_error = exc
        if request_error is not None:
            if response_started:
                raise request_error
            if isinstance(request_error, InvalidContentLength):
                await self._error_response(
                    scope,
                    receive,
                    send,
                    status_code=400,
                    code="invalid_content_length",
                    message=request_error.message,
                )
            elif isinstance(request_error, RequestBodyTooLarge):
                await self._error_response(
                    scope,
                    receive,
                    send,
                    status_code=413,
                    code="request_body_too_large",
                    message="Request body exceeds the permitted boundary",
                    details={"limit_bytes": request_error.limit_bytes},
                )
            else:
                await self._error_response(
                    scope,
                    receive,
                    send,
                    status_code=400,
                    code="request_body_progress_exhausted",
                    message="Request body made insufficient bounded progress",
                    details={
                        "max_consecutive_empty_events": MAX_CONSECUTIVE_EMPTY_REQUEST_EVENTS,
                        "max_empty_events": MAX_TOTAL_EMPTY_REQUEST_EVENTS,
                        "max_request_events": MAX_REQUEST_BODY_EVENTS,
                    },
                )
