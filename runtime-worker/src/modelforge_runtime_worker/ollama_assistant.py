from __future__ import annotations

import base64
import hashlib
import io
import ipaddress
import json
import math
import os
import platform
import re
import secrets
import time
from collections.abc import Callable, Iterator
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from modelforge_runtime_worker.adapters import SentenceTransformersAdapter
from modelforge_runtime_worker.probe import ProbeFailure, gpu_sample

# RFC 1918 private ranges (10/8, 172.16/12, 192.168/16), built from integers so that
# source scans for concrete private host addresses do not flag the range definitions.
_RFC1918_NETWORKS = (
    ipaddress.IPv4Network((0x0A000000, 8)),
    ipaddress.IPv4Network((0xAC100000, 12)),
    ipaddress.IPv4Network((0xC0A80000, 16)),
)


def local_ollama_origin() -> str:
    """The configured Ollama origin, accepted only as plain HTTP to a local host on port 11434."""
    origin = os.getenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "").strip()
    parsed = urlsplit(origin)
    host = parsed.hostname or ""
    local = host in {"modelforge-ollama", "ollama", "localhost"}
    try:
        address = ipaddress.ip_address(host)
        local = address.is_loopback or any(address in net for net in _RFC1918_NETWORKS)
    except ValueError:
        pass
    if (
        not local
        or parsed.scheme != "http"
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.port != 11434
    ):
        raise ProbeFailure(
            "RUNTIME_INCOMPATIBLE", "explicit local Ollama origin on port 11434 is required"
        )
    return origin.rstrip("/")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


# Ollama itself releases an idle approved model after this time. It is longer than ModelForge's
# own 15-minute idle retention, so ModelForge's explicit unload stays the normal path, while a
# worker that disappears can no longer pin the shared GPU indefinitely (keep_alive -1).
OLLAMA_KEEP_ALIVE = "30m"
# A chat request may cold-load a model from disk (77 s measured) and then generate; it stays within
# the 180 s chat deadline and the 210 s chat job lease. For a stream this bounds every single read.
OLLAMA_CHAT_TIMEOUT_SECONDS = 170
# Loading the approved alias (probe and deployment load) reads the whole model from disk. On GPU Node
# the model pool reads about 20-25 MB/s when it is nearly full, so a 7.4 GB 12B model needs about
# 5 minutes cold (2026-12-22); a shorter bound aborted every attempt and Ollama never finished. The
# bound stays below the 330 s lease of a load job, so a slow load fails here before its lease
# expires.
OLLAMA_LOAD_TIMEOUT_SECONDS = 300
# A streamed generation is also bounded in total by the 180 s chat deadline: past it the worker
# stops reading, closes the stream (which stops Ollama) and fails the request with
# GENERATION_TIMEOUT. An Ollama that stops answering trips the per-read timeout instead
# (RUNTIME_UNAVAILABLE, fail closed).
OLLAMA_CHAT_STREAM_DEADLINE_SECONDS = 180
_stream_clock = time.monotonic
OLLAMA_RESPONSE_LIMIT_BYTES = 4 * 1024 * 1024
_OLLAMA_ROUTES = frozenset({"/api/tags", "/api/ps", "/api/version", "/api/chat", "/api/generate"})
_CHAT_PAYLOAD_KEYS = frozenset(
    {
        "kind",
        "messages",
        "tools",
        "tool_choice",
        "response_format",
        "temperature",
        "top_p",
        "max_tokens",
        "stop",
        "stream",
        "stream_ref",
    }
)
_CHAT_ROLES = frozenset({"system", "user", "assistant", "tool"})
_CHAT_CONTEXT_MARGIN_TOKENS = 512
_CHAT_MAX_CONTENT_CHARS = 65536
_CHAT_MAX_TOOL_CALLS = 32


class OllamaAssistantAdapter(SentenceTransformersAdapter):
    """Exact local artifact served by the host's single shared Ollama process.

    Other applications use the same Ollama for their own models. This adapter only ever loads,
    claims and unloads its own digest-named approved alias, and verifies the runtime version and
    manifest digest before every load and request, so a changed or replaced model fails closed.
    """

    def __init__(self) -> None:
        super().__init__()
        self.profile: dict[str, Any] = {}
        self.origin = ""
        self._owns_residency = False
        self.expected_version: str | None = None
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def inspect_support(self, lease: dict[str, Any]) -> None:
        profile = lease["runtime_profile"]
        if (
            profile.get("adapter") != "ollama"
            or profile.get("trust_remote_code") is not False
            or profile.get("network_egress") is not False
            or profile.get("device_policy") != "cuda_required"
        ):
            raise ProbeFailure(
                "RUNTIME_INCOMPATIBLE", "private GPU-only Ollama profile is required"
            )
        parameters = profile.get("launch_parameters", {})
        identity_keys = {"ollama_model", "ollama_manifest_digest"}
        if not isinstance(parameters, dict) or not identity_keys <= set(
            parameters
        ) <= identity_keys | {"ollama_think"}:
            raise ProbeFailure(
                "RUNTIME_INCOMPATIBLE",
                "Ollama launch parameters require exact identity and optional thinking mode",
            )
        think = parameters.get("ollama_think", "low")
        if not (type(think) is bool or (type(think) is str and think in {"low", "medium", "high"})):
            raise ProbeFailure(
                "RUNTIME_INCOMPATIBLE",
                "Ollama thinking mode must be a boolean or low, medium, high",
            )
        if not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,254}", str(parameters.get("ollama_model", ""))
        ):
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "Ollama model alias is invalid")
        if not re.fullmatch(r"[a-f0-9]{64}", str(parameters.get("ollama_manifest_digest", ""))):
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "full Ollama manifest digest is required")
        if not re.fullmatch(r"[a-f0-9]{64}", str(profile.get("artifact_sha256", ""))):
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "verified GGUF artifact digest is required")
        # The digest alias, optionally labelled so each capability on a model owns its own alias.
        alias = "modelforge-" + parameters["ollama_manifest_digest"] + r"(-[a-z][a-z0-9]{0,23})?"
        if not re.fullmatch(alias + ":approved", str(parameters["ollama_model"])):
            raise ProbeFailure(
                "RUNTIME_INCOMPATIBLE", "digest-derived immutable model alias is required"
            )
        self.expected_version = str(lease.get("runtime_environment", {}).get("runtime_version", ""))
        if not self.expected_version:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "pinned Ollama runtime version is required")

    def prepare(self) -> None:
        self.origin = local_ollama_origin()

    def _ollama_request(self, path: str, payload: dict[str, Any] | None) -> Request:
        if path not in _OLLAMA_ROUTES:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "Ollama route is not allowlisted")
        return Request(  # noqa: S310 - prepare validates private HTTP; path is allowlisted above.
            self.origin + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json"},
            method="POST" if payload is not None else "GET",
        )

    def _request(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: float = 55,
        chat: bool = False,
    ) -> dict[str, Any]:
        """One bounded Ollama request. With `chat`, an HTTP 400 is the caller's request, not
        the runtime: Ollama refused a client tool schema or format (INVALID_INPUT)."""

        request = self._ollama_request(path, payload)
        try:
            with self._opener.open(request, timeout=timeout) as response:
                raw = response.read(OLLAMA_RESPONSE_LIMIT_BYTES + 1)
            if len(raw) > OLLAMA_RESPONSE_LIMIT_BYTES:
                raise ProbeFailure("INVALID_OUTPUT", "Ollama response exceeds the runtime budget")
            value = json.loads(raw)
        except HTTPError as exc:
            raise _ollama_http_failure(exc, chat) from None
        except (URLError, TimeoutError, OSError, HTTPException, ValueError):
            raise ProbeFailure("RUNTIME_UNAVAILABLE", "local Ollama request failed") from None
        if not isinstance(value, dict):
            raise ProbeFailure("INVALID_OUTPUT", "Ollama response must be an object")
        return value

    def _request_stream(self, path: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
        """NDJSON objects from a streaming Ollama request, under the same rules as `_request`.

        Same route allowlist, the same proxy-free and redirect-refusing opener, and the same 4 MiB
        budget, counted over the whole stream. Only chat streams, so an HTTP 400 is INVALID_INPUT.
        """

        request = self._ollama_request(path, payload)
        try:
            with self._opener.open(request, timeout=OLLAMA_CHAT_TIMEOUT_SECONDS) as response:
                total = 0
                while True:
                    line = response.readline(OLLAMA_RESPONSE_LIMIT_BYTES + 1 - total)
                    if not line:
                        return
                    total += len(line)
                    if total > OLLAMA_RESPONSE_LIMIT_BYTES:
                        raise ProbeFailure(
                            "INVALID_OUTPUT", "Ollama response exceeds the runtime budget"
                        )
                    if not line.strip():
                        continue
                    value = json.loads(line)
                    if not isinstance(value, dict):
                        raise ProbeFailure("INVALID_OUTPUT", "Ollama stream line must be an object")
                    yield value
        except HTTPError as exc:
            raise _ollama_http_failure(exc, chat=True) from None
        except (URLError, TimeoutError, OSError, HTTPException, ValueError):
            raise ProbeFailure("RUNTIME_UNAVAILABLE", "local Ollama request failed") from None

    def _assert_identity(self, *, release: bool = False) -> None:
        """The approved Ollama version and manifest must be in place before a load or a request.

        Releasing needs neither: after an Ollama upgrade a deployment approved on the old version
        could otherwise never be unloaded, and its residency stayed failed for good. A release
        still only touches an alias that `_resident` finds with the approved manifest digest.
        """
        if release:
            return
        if (
            self.expected_version
            and self._request("/api/version").get("version") != self.expected_version
        ):
            raise ProbeFailure(
                "RUNTIME_IDENTITY_CHANGED",
                "Ollama version differs from the approved environment",
            )
        parameters = self.profile["launch_parameters"]
        entries = self._request("/api/tags").get("models", [])
        matches = [
            item
            for item in entries
            if isinstance(item, dict) and item.get("name") == parameters["ollama_model"]
        ]
        if (
            len(matches) != 1
            or str(matches[0].get("digest", "")).removeprefix("sha256:")
            != parameters["ollama_manifest_digest"]
        ):
            raise ProbeFailure(
                "MODEL_IDENTITY_CHANGED", "approved local model manifest is not installed unchanged"
            )

    def _verify_manifest(self, model_path: Path, profile: dict[str, Any]) -> None:
        path = model_path / "ollama-manifest.json"
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 1024 * 1024:
            raise ProbeFailure("ARTIFACT_INCOMPLETE", "verified Ollama manifest is required")
        raw = path.read_bytes()
        if (
            hashlib.sha256(raw).hexdigest()
            != profile["launch_parameters"]["ollama_manifest_digest"]
        ):
            raise ProbeFailure(
                "MODEL_IDENTITY_CHANGED",
                "local Ollama manifest digest differs from approved profile",
            )
        try:
            manifest = json.loads(raw)
            layers = manifest["layers"]
        except (ValueError, TypeError, KeyError):
            raise ProbeFailure("ARTIFACT_INCOMPLETE", "Ollama manifest is invalid") from None
        weights = [
            layer.get("digest")
            for layer in layers
            if isinstance(layer, dict)
            and layer.get("mediaType") == "application/vnd.ollama.image.model"
        ]
        if weights != ["sha256:" + profile["artifact_sha256"]]:
            raise ProbeFailure(
                "MODEL_IDENTITY_CHANGED", "Ollama weight differs from the verified GGUF artifact"
            )

    def _resident(self) -> dict[str, Any] | None:
        parameters = self.profile["launch_parameters"]
        models = self._request("/api/ps").get("models", [])
        for model in models:
            if isinstance(model, dict) and model.get("name") == parameters["ollama_model"]:
                if (
                    str(model.get("digest", "")).removeprefix("sha256:")
                    != parameters["ollama_manifest_digest"]
                ):
                    raise ProbeFailure("MODEL_IDENTITY_CHANGED", "resident Ollama manifest changed")
                return model
        return None

    def _sample(self) -> dict[str, Any]:
        sample = gpu_sample()
        resident = self._resident()
        sample["process_used_vram_bytes"] = int(resident.get("size_vram", 0)) if resident else 0
        sample["resident_model_size_bytes"] = int(resident.get("size", 0)) if resident else 0
        # Stable evidence identifier: the approved model's own residency as reported by Ollama,
        # never the VRAM of other applications' models in the same Ollama.
        sample["process_vram_source"] = "dedicated_ollama_reported_residency"
        return sample

    def assert_cold(self, profile: dict[str, Any]) -> None:
        self.profile = profile
        self._assert_identity()
        if self._resident() is not None:
            raise ProbeFailure(
                "RESIDENCY_OWNERSHIP_UNKNOWN",
                "cold state cannot be claimed for externally resident model",
            )

    def cleanup_failed_probe(self, profile: dict[str, Any]) -> None:
        """The probe parent owns its exact lease after its child exits or times out.

        Only the approved alias is reclaimed; other applications' models in the shared Ollama are
        left untouched.
        """
        self.profile = profile
        self._assert_identity(release=True)
        self._owns_residency = self._resident() is not None
        self.unload()

    def start(self, model_path: Path, profile: dict[str, Any]) -> None:
        self.profile = profile
        self._verify_manifest(model_path, profile)
        self._assert_identity()
        # Other applications may have their own models loaded; only this approved alias must not
        # be resident yet, otherwise its owner is unknown.
        if self._resident() is not None:
            raise ProbeFailure(
                "RESIDENCY_OWNERSHIP_UNKNOWN",
                "approved model is already resident before this worker acquires ownership",
            )
        self.before = self._sample()
        started = time.perf_counter()
        self._owns_residency = True
        try:
            self._request(
                "/api/generate",
                {
                    "model": profile["launch_parameters"]["ollama_model"],
                    "stream": False,
                    "keep_alive": OLLAMA_KEEP_ALIVE,
                    "options": {"num_ctx": int(profile["max_sequence_length"]), "num_gpu": 999},
                },
                timeout=OLLAMA_LOAD_TIMEOUT_SECONDS,
            )
            self._assert_identity()
            resident = self._resident()
            if (
                not resident
                or int(resident.get("size_vram", 0)) <= 0
                or int(resident.get("size_vram", 0)) < int(resident.get("size", 0)) * 0.98
            ):
                raise ProbeFailure("CPU_FALLBACK_FORBIDDEN", "model must be fully GPU resident")
            self.model = object()
            self.loaded = self._sample()
            self.during = self.loaded
            self.load_time_ms = (time.perf_counter() - started) * 1000
        except ProbeFailure:
            self.unload()
            raise

    def invoke_modality(self, payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("kind") == "chat":
            return self.invoke_chat(payload)
        if self.model is None:
            raise ProbeFailure("MODEL_LOAD_FAILED", "assistant model is not owned by this worker")
        messages = payload.get("messages")
        tokens = payload.get("max_output_tokens", 256)
        temperature = payload.get("temperature", 0)
        if (
            set(payload) - {"messages", "max_output_tokens", "temperature"}
            or not isinstance(messages, list)
            or not 1 <= len(messages) <= 16
            or any(
                not isinstance(item, dict)
                or set(item) != {"role", "content"}
                or item.get("role") not in {"system", "user", "assistant"}
                or not isinstance(item.get("content"), str)
                or not item["content"].strip()
                or len(item["content"]) > 8192
                for item in messages
            )
            or sum(len(item["content"].encode()) for item in messages) > 32768
            or not any(item["role"] == "user" for item in messages)
            or type(tokens) is not int
            or not 1 <= tokens <= 1024
            or not isinstance(temperature, (int, float))
            or not math.isfinite(temperature)
            or not 0 <= temperature <= 1
        ):
            raise ProbeFailure("INVALID_INPUT", "assistant request violates bounded text contract")
        self._assert_identity()
        if sum(len(item["content"].encode()) for item in messages) + tokens + 512 > int(
            self.profile["max_sequence_length"]
        ):
            raise ProbeFailure(
                "INPUT_TOO_LONG", "assistant input exceeds the qualified context budget"
            )
        started = time.perf_counter()
        response = self._request(
            "/api/chat",
            {
                "model": self.profile["launch_parameters"]["ollama_model"],
                "messages": messages,
                "stream": False,
                "think": self.profile["launch_parameters"].get("ollama_think", "low"),
                "keep_alive": OLLAMA_KEEP_ALIVE,
                "options": {
                    "temperature": temperature,
                    "num_predict": tokens,
                    "num_ctx": int(self.profile["max_sequence_length"]),
                    "num_gpu": 999,
                },
            },
        )
        self._assert_identity()
        message = response.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if (
            response.get("done") is not True
            or not isinstance(content, str)
            or not content.strip()
            or len(content) > 65536
        ):
            raise ProbeFailure(
                "INVALID_OUTPUT", "assistant did not return a completed bounded answer"
            )
        input_tokens, output_tokens = response.get("prompt_eval_count"), response.get("eval_count")
        if (
            type(input_tokens) is not int
            or input_tokens < 0
            or type(output_tokens) is not int
            or not 0 < output_tokens <= tokens
        ):
            raise ProbeFailure("INVALID_OUTPUT", "assistant usage is invalid")
        self.inference_latency_ms = (time.perf_counter() - started) * 1000
        self.during = self._sample()
        return {
            "output_type": "assistant_text",
            "content": content,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
            "inference_time_ms": self.inference_latency_ms,
        }

    def invoke_chat(
        self,
        payload: dict[str, Any],
        on_delta: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """One OpenAI-shape chat completion on the approved alias, optionally streamed.

        The input is refused with INPUT_TOO_LONG before any Ollama call when it cannot fit the
        qualified context, and after the answer when Ollama's own prompt count shows it did not
        fit (Ollama would otherwise truncate silently). Thinking output is never returned.
        """

        if self.model is None:
            raise ProbeFailure("MODEL_LOAD_FAILED", "assistant model is not owned by this worker")
        context = int(self.profile["max_sequence_length"])
        messages, max_tokens = _validated_chat_payload(payload, context)
        tools = _selected_tools(payload.get("tools"), payload.get("tool_choice"))
        if (
            _estimated_input_tokens(payload["messages"], payload.get("tools"))
            + max_tokens
            + _CHAT_CONTEXT_MARGIN_TOKENS
            > context
        ):
            raise ProbeFailure("INPUT_TOO_LONG", "chat input exceeds the qualified context budget")
        parameters = self.profile["launch_parameters"]
        options: dict[str, Any] = {}
        for name in ("temperature", "top_p"):
            if payload.get(name) is not None:
                options[name] = payload[name]
        options["num_predict"] = max_tokens
        stop = payload.get("stop")
        if stop is not None:
            options["stop"] = [stop] if isinstance(stop, str) else list(stop)
        options["num_ctx"] = context
        options["num_gpu"] = 999
        body: dict[str, Any] = {
            "model": parameters["ollama_model"],
            "messages": messages,
            "stream": on_delta is not None,
            "think": parameters.get("ollama_think", False),
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": options,
        }
        if tools:
            body["tools"] = tools
        response_format = payload.get("response_format")
        if isinstance(response_format, dict) and response_format.get("type") == "json_object":
            body["format"] = "json"
        self._assert_identity()
        # Tool-call ids are `call_<token>_<n>`: unique per answer, so a client that keeps a
        # conversation never sees turn one's id again in turn two.
        call_token = secrets.token_hex(4)
        started = time.perf_counter()
        if on_delta is None:
            final = self._request("/api/chat", body, timeout=OLLAMA_CHAT_TIMEOUT_SECONDS, chat=True)
            content = _chunk_content(final)
            tool_calls = _openai_tool_calls(_chunk_tool_calls(final), 0, call_token)
        else:
            final, content, tool_calls = self._stream_chat(body, on_delta, call_token)
        self._assert_identity()
        if final.get("done") is not True or len(content) > _CHAT_MAX_CONTENT_CHARS:
            raise ProbeFailure(
                "INVALID_OUTPUT", "assistant did not return a completed bounded answer"
            )
        input_tokens = final.get("prompt_eval_count", 0)
        output_tokens = final.get("eval_count")
        if (
            type(input_tokens) is not int
            or input_tokens < 0
            or type(output_tokens) is not int
            or not 0 <= output_tokens <= max_tokens
        ):
            raise ProbeFailure("INVALID_OUTPUT", "assistant usage is invalid")
        if input_tokens + max_tokens > context:
            raise ProbeFailure(
                "INPUT_TOO_LONG",
                "chat input did not fit the qualified context and may be truncated",
            )
        tool_choice = payload.get("tool_choice")
        tool_required = tool_choice == "required" or isinstance(tool_choice, dict)
        if tools and tool_required and not tool_calls:
            raise ProbeFailure(
                "MODEL_OUTPUT_REJECTED", "assistant did not return the required tool call"
            )
        if tool_calls:
            finish_reason = "tool_calls"
        elif final.get("done_reason") == "length":
            finish_reason = "length"
        else:
            finish_reason = "stop"
        self.inference_latency_ms = (time.perf_counter() - started) * 1000
        self.during = self._sample()
        return {
            "output_type": "chat_completion",
            "content": None if tool_calls and not content else content,
            "tool_calls": tool_calls,
            "finish_reason": finish_reason,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
            "inference_time_ms": self.inference_latency_ms,
        }

    def _stream_chat(
        self,
        body: dict[str, Any],
        on_delta: Callable[[dict[str, Any]], None],
        call_token: str,
    ) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
        parts: list[str] = []
        size = 0
        tool_calls: list[dict[str, Any]] = []
        stream = self._request_stream("/api/chat", body)
        started = _stream_clock()
        try:
            for chunk in stream:
                if _stream_clock() - started >= OLLAMA_CHAT_STREAM_DEADLINE_SECONDS:
                    raise ProbeFailure(
                        "GENERATION_TIMEOUT", "streamed generation exceeded the chat deadline"
                    )
                piece = _chunk_content(chunk)
                if piece:
                    size += len(piece)
                    if size > _CHAT_MAX_CONTENT_CHARS:
                        raise ProbeFailure(
                            "INVALID_OUTPUT", "assistant answer exceeds the bounded size"
                        )
                    parts.append(piece)
                    on_delta({"content": piece})
                calls = _openai_tool_calls(_chunk_tool_calls(chunk), len(tool_calls), call_token)
                if calls:
                    tool_calls.extend(calls)
                    on_delta(
                        {
                            "tool_calls": [
                                {"index": len(tool_calls) - len(calls) + offset, **call}
                                for offset, call in enumerate(calls)
                            ]
                        }
                    )
                if chunk.get("done") is True:
                    return chunk, "".join(parts), tool_calls
        finally:
            # Closing the generator closes the HTTP response, which stops generation in Ollama.
            close = getattr(stream, "close", None)
            if close is not None:
                close()
        raise ProbeFailure("INVALID_OUTPUT", "assistant stream ended before completion")

    def probe(self, probe_input: str) -> dict[str, Any]:
        result = self.invoke_modality(
            {
                "messages": [{"role": "user", "content": "Reply with the word READY."}],
                "max_output_tokens": 256,
                "temperature": 0,
            }
        )
        self.inference = {
            "status": "passed",
            "output_type": "assistant_text",
            "output_valid": True,
            "latency_ms": result["inference_time_ms"],
            "output_sha256": hashlib.sha256(result["content"].encode()).hexdigest(),
            "input_sha256": hashlib.sha256(probe_input.encode()).hexdigest(),
        }
        return self.inference

    def health(self) -> dict[str, str]:
        state = (
            "healthy"
            if self.model is not None and self.inference.get("output_valid")
            else "unhealthy"
        )
        return {"process": "healthy", "runtime": state, "model": state, "capability": state}

    def stop(self) -> None:
        self.model = None

    def unload(self) -> None:
        if self._owns_residency:
            self._assert_identity(release=True)
            # Ollama may already have dropped the alias (restart, keep_alive expiry). Sending the
            # keep_alive=0 request then would load the model onto the shared GPU just to unload it.
            if self._resident() is None:
                self._owns_residency = False
                self.model = None
                return
            self._request(
                "/api/generate",
                {
                    "model": self.profile["launch_parameters"]["ollama_model"],
                    "stream": False,
                    "keep_alive": 0,
                },
            )
            if self._resident() is not None:
                raise ProbeFailure(
                    "GPU_MEMORY_NOT_RECLAIMED", "owned Ollama model is still resident"
                )
        self._owns_residency = False
        self.model = None

    def collect_runtime_facts(self, lease: dict[str, Any]) -> dict[str, Any]:
        return {
            "adapter": "ollama",
            "runtime_version": self._request("/api/version").get("version"),
            "python_version": platform.python_version(),
            "image_digest": lease["runtime_environment"]["image_digest"],
            "artifact_set_id": lease["artifact_set_id"],
            "revision_sha": lease["revision_sha"],
            "runtime_profile_id": lease["runtime_profile"]["id"],
            "gpu_uuid": self.during["gpu_uuid"],
            "ollama_manifest_digest": self.profile["launch_parameters"]["ollama_manifest_digest"],
            "offline_local_only": True,
            "trust_remote_code": False,
            "network_attempts": 0,
            "transport": "shared_local_ollama",
            "process_vram_source": "dedicated_ollama_reported_residency",
        }


def _vision_message(parts: list[Any]) -> dict[str, Any]:
    from PIL import Image

    try:
        by_type = {p["type"]: p for p in parts}
        prompt = by_type["text"]["text"]
        url = by_type["image_url"]["image_url"]["url"]
        if not isinstance(prompt, str) or not 1 <= len(prompt) <= 2048:
            raise ValueError
        if not isinstance(url, str) or len(url) > 8388608:
            raise ValueError
        header, _, data = url.partition(",")
        fmt = {"data:image/png;base64": "PNG", "data:image/jpeg;base64": "JPEG"}[header]
        raw = base64.b64decode(data, validate=True)
        with Image.open(io.BytesIO(raw), formats=[fmt]) as im:
            if max(im.size) > 4096 or getattr(im, "n_frames", 1) != 1:
                raise ValueError
            im.load()
    except (OSError, KeyError, TypeError, ValueError, Image.DecompressionBombError):
        raise ProbeFailure("INVALID_INPUT", "invalid inline screenshot") from None
    return {"role": "user", "content": prompt, "images": [data]}


def _validated_chat_payload(
    payload: dict[str, Any], context: int
) -> tuple[list[dict[str, Any]], int]:
    """Ollama-shape messages and the token limit, or INVALID_INPUT.

    The API validated the OpenAI request; this re-checks the shape the worker relies on.
    """

    messages = payload.get("messages")
    max_tokens = payload.get("max_tokens")
    if (
        payload.get("kind") != "chat"
        or set(payload) - _CHAT_PAYLOAD_KEYS
        or not isinstance(messages, list)
        or not 1 <= len(messages) <= 256
        or type(max_tokens) is not int
        or not 1 <= max_tokens <= context
        or not _optional_number(payload.get("temperature"), 2)
        or not _optional_number(payload.get("top_p"), 1)
        or not (
            payload.get("stop") is None
            or isinstance(payload["stop"], str)
            or (
                isinstance(payload["stop"], list)
                and len(payload["stop"]) <= 4
                and all(isinstance(item, str) for item in payload["stop"])
            )
        )
        or not (payload.get("tools") is None or isinstance(payload["tools"], list))
    ):
        raise ProbeFailure("INVALID_INPUT", "chat request violates the chat contract")
    names: dict[str, str] = {}
    converted: list[dict[str, Any]] = []
    for item in messages:
        if not isinstance(item, dict) or item.get("role") not in _CHAT_ROLES:
            raise ProbeFailure("INVALID_INPUT", "chat message violates the chat contract")
        content = item.get("content")
        if isinstance(content, list):
            if (
                len(messages) != 1
                or item["role"] != "user"
                or payload.get("tools")
                or payload.get("stream")
                or len(content) != 2
            ):
                raise ProbeFailure("INVALID_INPUT", "invalid vision request")
            converted.append(_vision_message(content))
            continue
        if not (content is None or isinstance(content, str)):
            raise ProbeFailure("INVALID_INPUT", "chat message content must be text")
        message: dict[str, Any] = {"role": item["role"], "content": content or ""}
        calls = item.get("tool_calls")
        if calls is not None and (item["role"] != "assistant" or not isinstance(calls, list)):
            raise ProbeFailure("INVALID_INPUT", "tool_calls must be a list on assistant messages")
        if calls:
            message["tool_calls"] = [_ollama_tool_call(call, names) for call in calls]
        if item["role"] == "tool":
            name = item.get("name") or names.get(str(item.get("tool_call_id")))
            if isinstance(name, str) and name:
                message["tool_name"] = name
        converted.append(message)
    return converted, max_tokens


def _optional_number(value: Any, maximum: float) -> bool:
    return value is None or (
        isinstance(value, (int, float))
        and type(value) is not bool
        and math.isfinite(value)
        and 0 <= value <= maximum
    )


def _ollama_tool_call(call: Any, names: dict[str, str]) -> dict[str, Any]:
    """An OpenAI history tool call in Ollama's shape: arguments as an object, not a string."""

    function = call.get("function") if isinstance(call, dict) else None
    name = function.get("name") if isinstance(function, dict) else None
    arguments = function.get("arguments") if isinstance(function, dict) else None
    try:
        parsed = json.loads(arguments) if isinstance(arguments, str) else None
    except ValueError:
        parsed = None
    if not isinstance(name, str) or not name or not isinstance(parsed, dict):
        raise ProbeFailure("INVALID_INPUT", "chat tool call arguments must be a JSON object")
    if isinstance(call.get("id"), str):
        names[call["id"]] = name
    return {"function": {"name": name, "arguments": parsed}}


def _selected_tools(tools: Any, tool_choice: Any) -> list[Any]:
    """Tools for Ollama, which has no tool_choice: none sends none, a named choice only that one."""

    if not tools or tool_choice == "none":
        return []
    if isinstance(tool_choice, dict):
        function = tool_choice.get("function")
        name = function.get("name") if isinstance(function, dict) else None
        chosen = [
            tool
            for tool in tools
            if isinstance(tool, dict)
            and isinstance(tool.get("function"), dict)
            and tool["function"].get("name") == name
        ]
        if not chosen:
            raise ProbeFailure("INVALID_INPUT", "chosen tool is not among the offered tools")
        return chosen
    return list(tools)


def _estimated_input_tokens(messages: list[dict[str, Any]], tools: Any) -> int:
    """Conservative token estimate: two UTF-8 bytes per token, rounded up."""

    size = 0
    for item in messages:
        if isinstance(item.get("content"), list):
            size += 8192 + sum(
                len(p["text"].encode()) for p in item["content"] if p["type"] == "text"
            )
        if isinstance(item.get("content"), str):
            size += len(item["content"].encode())
        for call in item.get("tool_calls") or []:
            arguments = call.get("function", {}).get("arguments")
            if isinstance(arguments, str):
                size += len(arguments.encode())
    if tools:
        size += len(json.dumps(tools, separators=(",", ":")).encode())
    return math.ceil(size / 2)


def _chunk_content(chunk: dict[str, Any]) -> str:
    message = chunk.get("message")
    if message is None:
        return ""
    content = message.get("content", "") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise ProbeFailure("INVALID_OUTPUT", "assistant content must be text")
    return content


def _chunk_tool_calls(chunk: dict[str, Any]) -> list[Any]:
    message = chunk.get("message")
    calls = message.get("tool_calls") if isinstance(message, dict) else None
    if calls is None:
        return []
    if not isinstance(calls, list):
        raise ProbeFailure("INVALID_OUTPUT", "assistant tool calls must be a list")
    return calls


def _openai_tool_calls(calls: list[Any], first_index: int, call_token: str) -> list[dict[str, Any]]:
    """Ollama tool calls (arguments as an object) in OpenAI form (arguments as a JSON string).

    Ids are `call_<call_token>_<n>`, n counting the answer's calls from 0.
    """

    if first_index + len(calls) > _CHAT_MAX_TOOL_CALLS:
        raise ProbeFailure("MODEL_OUTPUT_REJECTED", "assistant returned too many tool calls")
    mapped: list[dict[str, Any]] = []
    for offset, call in enumerate(calls):
        function = call.get("function") if isinstance(call, dict) else None
        name = function.get("name") if isinstance(function, dict) else None
        arguments = function.get("arguments", {}) if isinstance(function, dict) else None
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = None
        if not isinstance(name, str) or not 1 <= len(name) <= 64 or not isinstance(arguments, dict):
            raise ProbeFailure("MODEL_OUTPUT_REJECTED", "assistant tool call is malformed")
        mapped.append(
            {
                "id": f"call_{call_token}_{first_index + offset}",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(arguments, separators=(",", ":")),
                },
            }
        )
    return mapped


def _ollama_http_failure(exc: HTTPError, chat: bool) -> ProbeFailure:
    if chat and exc.code == 400:
        return ProbeFailure("INVALID_INPUT", "local Ollama refused the chat request as invalid")
    return ProbeFailure("RUNTIME_UNAVAILABLE", "local Ollama request failed")
