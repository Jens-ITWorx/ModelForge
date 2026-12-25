from __future__ import annotations

import contextlib
import hashlib
import json
import os
import socket
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any


class ProbeFailure(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def canonical_hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def confined(base: Path, relative: str) -> Path:
    path = Path(relative.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise ProbeFailure("ARTIFACT_PATH_INVALID", "artifact path is not confined")
    root = base.resolve()
    resolved = (root / path).resolve()
    if resolved != root and root not in resolved.parents:
        raise ProbeFailure("ARTIFACT_PATH_INVALID", "artifact path escaped the verified root")
    if resolved.is_symlink():
        raise ProbeFailure("ARTIFACT_PATH_INVALID", "artifact directory cannot be a symlink")
    return resolved


def hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def verify_artifacts(root: Path, expected: dict[str, Any]) -> None:
    if not root.is_dir():
        raise ProbeFailure("ARTIFACT_INCOMPLETE", "verified artifact directory is missing")
    for item in expected.get("files", []):
        path = confined(root, str(item["path"]))
        if not path.is_file() or path.is_symlink():
            raise ProbeFailure(
                "ARTIFACT_INCOMPLETE", f"required artifact is missing: {item['path']}"
            )
        digest, size = hash_file(path)
        if size != int(item["size_bytes"]) or digest != item["sha256"]:
            raise ProbeFailure("ARTIFACT_CORRUPT", f"artifact verification failed: {item['path']}")


def gpu_sample() -> dict[str, Any]:
    import pynvml

    pynvml.nvmlInit()
    try:
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        memory = pynvml.nvmlDeviceGetMemoryInfo(handle)
        utilization = pynvml.nvmlDeviceGetUtilizationRates(handle)
        # NVML reports host PIDs, which do not match PIDs in a container's
        # private namespace. The CUDA allocator is authoritative for model
        # memory owned by this worker; NVML remains the native-process fallback.
        process_used = 0
        # Only a process that already runs a torch model has CUDA memory of its own to report;
        # importing torch here loaded all of it into an Ollama-only worker every sample.
        torch = sys.modules.get("torch")
        try:
            if torch is None:
                raise ImportError("torch is not loaded in this process")
            if torch.cuda.is_initialized():
                process_used = int(torch.cuda.memory_reserved())
        except (ImportError, RuntimeError):
            process_used = next(
                (
                    int(process.usedGpuMemory)
                    for process in pynvml.nvmlDeviceGetComputeRunningProcesses(handle)
                    if int(process.pid) == os.getpid()
                ),
                0,
            )
        return {
            "gpu_uuid": str(pynvml.nvmlDeviceGetUUID(handle)),
            "gpu_name": str(pynvml.nvmlDeviceGetName(handle)),
            "used_vram_bytes": int(memory.used),
            "process_used_vram_bytes": process_used,
            "free_vram_bytes": int(memory.free),
            "gpu_utilization_percent": int(utilization.gpu),
            "temperature_c": int(
                pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU)
            ),
            "power_draw_w": float(pynvml.nvmlDeviceGetPowerUsage(handle)) / 1000,
            "observed_monotonic": time.monotonic(),
        }
    finally:
        pynvml.nvmlShutdown()


@contextlib.contextmanager
def deny_external_network() -> Iterator[None]:
    original_connect = socket.socket.connect

    def guarded_connect(sock: socket.socket, address: Any) -> Any:
        if sock.family in {socket.AF_INET, socket.AF_INET6}:
            raise ProbeFailure(
                "OFFLINE_LOAD_VIOLATION", "runtime attempted external network access"
            )
        return original_connect(sock, address)

    socket.socket.connect = guarded_connect  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.socket.connect = original_connect  # type: ignore[method-assign]


def run_sentence_transformers_probe(model_path: Path, lease: dict[str, Any]) -> dict[str, Any]:
    from modelforge_runtime_worker.adapters import adapter_for

    profile = lease["runtime_profile"]
    adapter = adapter_for(str(profile["adapter"]))
    adapter.inspect_support(lease)
    adapter.prepare()
    try:
        adapter.start(model_path, profile)
        inference = adapter.probe(str(lease["probe_input"]))
        health = adapter.health()
        facts = adapter.collect_runtime_facts(lease)
        result = {
            "load_result": {
                "status": "passed",
                "load_time_ms": float(getattr(adapter, "load_time_ms", 0.0)),
            },
            "health_result": health,
            "inference_result": inference,
            "measured_resources": adapter.measured_resources(profile),
            "runtime_facts": facts,
            "environment_fingerprint": canonical_hash(facts),
        }
    finally:
        try:
            adapter.stop()
        finally:
            adapter.unload()
    return result


def child_entry(lease: dict[str, Any], model_path: str, queue: Any) -> None:
    try:
        queue.put({"type": "phase", "value": "loading"})
        result = run_sentence_transformers_probe(Path(model_path), lease)
        queue.put({"type": "phase", "value": "healthchecking"})
        queue.put({"type": "result", "value": result})
    except ProbeFailure as exc:
        queue.put({"type": "failure", "code": exc.code, "message": str(exc)})
    except torch_error_types() as exc:
        code = "GPU_OOM" if "out of memory" in str(exc).lower() else "MODEL_LOAD_FAILED"
        queue.put({"type": "failure", "code": code, "message": type(exc).__name__})
    except Exception as exc:  # noqa: BLE001 - process boundary normalizes all runtime failures.
        queue.put({"type": "failure", "code": "RUNTIME_CRASH", "message": type(exc).__name__})


def torch_error_types() -> tuple[type[BaseException], ...]:
    try:
        import torch

        return (RuntimeError, torch.cuda.OutOfMemoryError)
    except ImportError:
        return (RuntimeError,)
