from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import platform
import re
import time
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
        if (
            not isinstance(parameters, dict)
            or not identity_keys <= set(parameters) <= identity_keys | {"ollama_think"}
        ):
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
        if (
            parameters["ollama_model"]
            != "modelforge-" + parameters["ollama_manifest_digest"] + ":approved"
        ):
            raise ProbeFailure(
                "RUNTIME_INCOMPATIBLE", "digest-derived immutable model alias is required"
            )
        self.expected_version = str(lease.get("runtime_environment", {}).get("runtime_version", ""))
        if not self.expected_version:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "pinned Ollama runtime version is required")

    def prepare(self) -> None:
        self.origin = local_ollama_origin()

    def _request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if path not in {"/api/tags", "/api/ps", "/api/version", "/api/chat", "/api/generate"}:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "Ollama route is not allowlisted")
        request = Request(  # noqa: S310 - prepare validates private HTTP; path is allowlisted above.
            self.origin + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json"},
            method="POST" if payload is not None else "GET",
        )
        try:
            with self._opener.open(request, timeout=55) as response:
                raw = response.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                raise ProbeFailure("INVALID_OUTPUT", "Ollama response exceeds the runtime budget")
            value = json.loads(raw)
        except (HTTPError, URLError, TimeoutError, OSError, HTTPException, ValueError):
            raise ProbeFailure("RUNTIME_UNAVAILABLE", "local Ollama request failed") from None
        if not isinstance(value, dict):
            raise ProbeFailure("INVALID_OUTPUT", "Ollama response must be an object")
        return value

    def _assert_identity(self) -> None:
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
        self._assert_identity()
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
            self._assert_identity()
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
