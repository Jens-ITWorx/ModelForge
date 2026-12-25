"""Keeps the host's default Ollama model loaded while the GPU and host have room for it (ADR 0062).

The shared Ollama serves applications that call it directly (the Portfolio assistant's generation
model). That model is the host default: this keeper loads it when the GPU and host RAM have room,
unloads it when other GPU work or other host workloads need the memory or an external creative
allocation is waiting, stays out while such an allocation runs, and loads it again once that room
has stayed free. It never touches any other model, and ModelForge's own Ollama loads first make
room by unloading only this model.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from modelforge_runtime_worker.ollama_assistant import _NoRedirect, local_ollama_origin
from modelforge_runtime_worker.probe import ProbeFailure, gpu_sample

logger = logging.getLogger(__name__)

MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,254}")
# Resident size relative to the stored weights (KV cache and runtime buffers), used before the
# model's real residency has been observed.
RESIDENCY_OVERHEAD = 1.35


def host_available_bytes(path: str = "/proc/meminfo") -> int:
    """The host's MemAvailable. A container's /proc/meminfo reports the host's memory, which is what
    other workloads on the host compete for."""
    with open(path, encoding="ascii") as meminfo:
        for line in meminfo:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    raise ValueError("MemAvailable is missing from /proc/meminfo")


@dataclass(frozen=True)
class ExternalDemand:
    """External creative allocations the keeper gives way to, as counted by the control plane."""

    queued: int = 0
    granted: int = 0


class OllamaDefaultModel:
    def __init__(
        self,
        model: str | None,
        *,
        num_ctx: int,
        check_seconds: float,
        yield_free_bytes: int,
        restore_headroom_bytes: int,
        restore_stable_checks: int,
        yield_host_available_bytes: int = 0,
        restore_host_available_bytes: int = 0,
        host_yield_hold_seconds: float = 0,
        sample: Callable[[], dict[str, Any]] = gpu_sample,
        host_sample: Callable[[], int] = host_available_bytes,
        external_demand: Callable[[], ExternalDemand] = ExternalDemand,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        host_gap = restore_host_available_bytes - yield_host_available_bytes
        if restore_host_available_bytes and host_gap <= 0:
            raise ValueError("host restore threshold must be above the host yield threshold")
        if model is not None and not MODEL_NAME.fullmatch(model):
            raise ValueError("default Ollama model name is invalid")
        self.model = model
        self.num_ctx = num_ctx
        self.check_seconds = check_seconds
        self.yield_free_bytes = yield_free_bytes
        self.restore_headroom_bytes = restore_headroom_bytes
        self.restore_stable_checks = restore_stable_checks
        self.yield_host_available_bytes = yield_host_available_bytes
        self.restore_host_available_bytes = restore_host_available_bytes
        self.host_yield_hold_seconds = host_yield_hold_seconds
        # After a host-memory yield the model stays out at least this long, so a host that keeps
        # swinging around the thresholds does not reload and unload it every few checks.
        self._host_hold_until = 0.0
        # Host RAM the loaded model takes itself (gemma4:12b holds about 8.5 GiB of anonymous
        # memory beside its VRAM), measured as the MemAvailable drop across the keeper's own load.
        # Restoring compares MemAvailable minus this cost with the restore threshold: the yield
        # threshold is checked while the model is loaded, so the restore must look at the same
        # loaded state, or a restore at 12 GiB lands below the 8 GiB yield threshold and flaps.
        self._host_bytes: int | None = None
        self._host_before_load: int | None = None
        self._sample = sample
        self._host_sample = host_sample
        self._external_demand = external_demand
        self._clock = clock
        self._next_check = 0.0
        self._free_streak = 0
        self._resident_bytes: int | None = None
        self._origin: str | None = None
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())
        self._in_tick = False
        self._tick_tags: list[Any] | None = None

    @property
    def enabled(self) -> bool:
        return self.model is not None

    def _request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if path not in {"/api/ps", "/api/tags", "/api/generate"}:
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "Ollama route is not allowlisted")
        self._origin = self._origin or local_ollama_origin()
        request = Request(  # noqa: S310 - local_ollama_origin validates private HTTP.
            self._origin + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json"},
            method="POST" if payload is not None else "GET",
        )
        try:
            with self._opener.open(request, timeout=120) as response:
                raw = response.read(4 * 1024 * 1024 + 1)
            value = json.loads(raw)
        except (HTTPError, URLError, TimeoutError, OSError, HTTPException, ValueError):
            raise ProbeFailure("RUNTIME_UNAVAILABLE", "local Ollama request failed") from None
        if not isinstance(value, dict):
            raise ProbeFailure("INVALID_OUTPUT", "Ollama response must be an object")
        return value

    def _entry(self, path: str, name: str) -> dict[str, Any] | None:
        if path == "/api/tags" and self._tick_tags is not None:
            models = self._tick_tags
        else:
            models = self._request(path).get("models", [])
            if path == "/api/tags" and self._in_tick:
                # The stored models do not change within one check; ask Ollama once.
                self._tick_tags = models
        return next(
            (item for item in models if isinstance(item, dict) and item.get("name") == name), None
        )

    def _expected_bytes(self) -> int:
        # Ollama 0.40.8 reports a size_vram far below the real residency for some models
        # (gemma4:12b: 1.3 GB reported, 9.3 GB used), so the observed value only ever raises the
        # estimate from the stored weights; trusted alone it made the keeper reload into a full GPU.
        stored = self._entry("/api/tags", str(self.model))
        if stored is None:
            raise ProbeFailure("MODEL_NOT_INSTALLED", "default Ollama model is not installed")
        estimate = int(int(stored.get("size", 0)) * RESIDENCY_OVERHEAD)
        return max(estimate, self._resident_bytes or 0)

    def _host_cost(self) -> int:
        # The stored weights are the floor; a measured load only raises it.
        stored = self._entry("/api/tags", str(self.model))
        if stored is None:
            raise ProbeFailure("MODEL_NOT_INSTALLED", "default Ollama model is not installed")
        return max(int(stored.get("size", 0)), self._host_bytes or 0)

    def _learn_host_cost(self, host_free: int) -> None:
        # The first check after the keeper's own load sees the model resident. A drop outside
        # (0, 2 x stored] is another workload moving at the same time and is ignored.
        before, self._host_before_load = self._host_before_load, None
        stored = self._entry("/api/tags", str(self.model))
        if before is None or stored is None:
            return
        drop = before - host_free
        if 0 < drop <= 2 * int(stored.get("size", 0)):
            self._host_bytes = drop

    def _load(self) -> None:
        self._request(
            "/api/generate",
            {"model": self.model, "keep_alive": -1, "options": {"num_ctx": self.num_ctx}},
        )
        logger.info("default Ollama model %s restored", self.model)

    def _unload(self, reason: str) -> None:
        self._request("/api/generate", {"model": self.model, "keep_alive": 0})
        self._free_streak = 0
        logger.info("default Ollama model %s yielded: %s", self.model, reason)

    def _demand(self) -> ExternalDemand:
        # Without a readable demand the memory rules still protect the GPU, and Portfolio must not
        # lose its default model because the control plane cannot answer (ADR 0062).
        try:
            return self._external_demand()
        except (ProbeFailure, KeyError, TypeError, ValueError, OSError) as exc:
            logger.warning("external creative demand is unavailable: %s", exc)
            return ExternalDemand()

    def tick(self) -> None:
        """One bounded check, at most every check_seconds; failures are logged, never raised."""
        if not self.enabled or self._clock() < self._next_check:
            return
        self._next_check = self._clock() + self.check_seconds
        self._in_tick, self._tick_tags = True, None
        try:
            self._check()
        finally:
            self._in_tick, self._tick_tags = False, None

    def _check(self) -> None:
        try:
            free = int(self._sample()["free_vram_bytes"])
            host_free = self._host_sample() if self.restore_host_available_bytes else None
            demand = self._demand()
            resident = self._entry("/api/ps", str(self.model))
            if resident is not None:
                self._resident_bytes = int(resident.get("size_vram") or 0) or self._resident_bytes
                if host_free is not None and self._host_before_load is not None:
                    self._learn_host_cost(host_free)
                self._free_streak = 0
                if free < self.yield_free_bytes:
                    self._unload("GPU free memory below the yield threshold")
                elif host_free is not None and host_free < self.yield_host_available_bytes:
                    self._host_before_load = None
                    self._unload("host available memory below the yield threshold")
                    self._host_hold_until = self._clock() + self.host_yield_hold_seconds
                elif demand.queued:
                    self._unload("an external creative allocation is waiting for GPU memory")
                return
            if demand.queued or demand.granted:
                self._free_streak = 0
                return
            host_room = host_free is None or (
                host_free - self._host_cost() >= self.restore_host_available_bytes
                and self._clock() >= self._host_hold_until
            )
            if host_room and free >= self._expected_bytes() + self.restore_headroom_bytes:
                self._free_streak += 1
                if self._free_streak >= self.restore_stable_checks:
                    self._free_streak = 0
                    self._load()
                    self._host_before_load = host_free
            else:
                self._free_streak = 0
        except (ProbeFailure, KeyError, TypeError, ValueError, OSError) as exc:
            logger.warning("default Ollama model check failed: %s", exc)

    def make_room(self, required_bytes: int) -> None:
        """Before ModelForge loads its own Ollama model, unload the default model if it is in
        the way."""
        if not self.enabled:
            return
        try:
            if self._entry("/api/ps", str(self.model)) is None:
                return
            if int(self._sample()["free_vram_bytes"]) < required_bytes + self.yield_free_bytes:
                self._unload("ModelForge needs the GPU memory for another model")
        except (ProbeFailure, KeyError, TypeError, ValueError) as exc:
            logger.warning("default Ollama model could not make room: %s", exc)
        finally:
            # Do not reload the default model in the middle of the load that follows.
            self._next_check = self._clock() + self.check_seconds

    def required_bytes(self, ollama_model: str) -> int:
        """Expected residency of a ModelForge Ollama model, from its stored size."""
        stored = self._entry("/api/tags", ollama_model)
        return int(int(stored.get("size", 0)) * RESIDENCY_OVERHEAD) if stored else 0
