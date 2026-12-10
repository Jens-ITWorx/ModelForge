"""Reports what the shared Ollama holds, so the console can show models used outside the gateway.

Applications call the host's shared Ollama directly (ADR 0061/0062). ModelForge neither serves nor
manages those models, but an operator managing the model estate has to see them: which are stored,
how large they are and which is resident now. This reporter only reads `/api/tags` and `/api/ps`;
it never loads, unloads or removes anything.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

import httpx

from modelforge_runtime_worker.ollama_assistant import _NoRedirect, local_ollama_origin
from modelforge_runtime_worker.probe import ProbeFailure

logger = logging.getLogger(__name__)

MAX_MODELS = 256


def _text(value: Any, limit: int = 255) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


def _size(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class OllamaInventory:
    def __init__(
        self, interval_seconds: float, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.interval_seconds = interval_seconds
        self._clock = clock
        self._next_report = 0.0
        self._origin: str | None = None
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    @property
    def enabled(self) -> bool:
        return self.interval_seconds > 0 and bool(
            os.getenv("MODELFORGE_RUNTIME_WORKER_OLLAMA_ORIGIN", "").strip()
        )

    def _request(self, path: str) -> dict[str, Any]:
        if path not in {"/api/ps", "/api/tags"}:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "Ollama route is not allowlisted")
        self._origin = self._origin or local_ollama_origin()
        request = Request(self._origin + path)  # noqa: S310 - local_ollama_origin validates it.
        try:
            with self._opener.open(request, timeout=15) as response:
                value = json.loads(response.read(4 * 1024 * 1024 + 1))
        except (HTTPError, URLError, TimeoutError, OSError, HTTPException, ValueError):
            raise ProbeFailure("RUNTIME_UNAVAILABLE", "local Ollama request failed") from None
        if not isinstance(value, dict):
            raise ProbeFailure("INVALID_OUTPUT", "Ollama response must be an object")
        return value

    def _entries(self, path: str) -> list[dict[str, Any]]:
        models = self._request(path).get("models", [])
        if not isinstance(models, list):
            return []
        return [item for item in models if isinstance(item, dict) and _text(item.get("name"))]

    def snapshot(self) -> dict[str, Any]:
        observed_at = datetime.now(UTC).isoformat()
        try:
            stored = self._entries("/api/tags")
            resident = {str(item["name"]): item for item in self._entries("/api/ps")}
        except ProbeFailure:
            return {"observed_at": observed_at, "reachable": False, "models": []}
        models = []
        for item in sorted(stored, key=lambda entry: str(entry["name"]))[:MAX_MODELS]:
            raw_details = item.get("details")
            details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
            loaded = resident.get(str(item["name"]))
            models.append(
                {
                    "name": _text(item["name"]),
                    "digest": _text(item.get("digest")),
                    "size_bytes": _size(item.get("size")),
                    "modified_at": _text(item.get("modified_at"), 64),
                    "family": _text(details.get("family"), 64),
                    "parameter_size": _text(details.get("parameter_size"), 64),
                    "quantization": _text(details.get("quantization_level"), 64),
                    "resident": loaded is not None,
                    "resident_vram_bytes": _size(loaded.get("size_vram")) if loaded else None,
                    "resident_until": _text(loaded.get("expires_at"), 64) if loaded else None,
                }
            )
        return {"observed_at": observed_at, "reachable": True, "models": models}

    def tick(self, transport: Any, credential: str) -> None:
        """Report at most once per interval; a failed report is dropped and the next replaces it."""
        if not self.enabled or not hasattr(transport, "report_ollama_inventory"):
            return
        now = self._clock()
        if now < self._next_report:
            return
        self._next_report = now + self.interval_seconds
        try:
            transport.report_ollama_inventory(credential, self.snapshot())
        except httpx.HTTPError:
            logger.warning("shared Ollama inventory report was not accepted")
