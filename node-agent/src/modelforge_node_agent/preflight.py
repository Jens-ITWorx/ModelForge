from __future__ import annotations

import os
import platform
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from modelforge_api.domain.enums import Availability
from modelforge_api.domain.hardware import NvidiaCollection


class AgentStartupFailureCode(StrEnum):
    NVIDIA_NVML_UNAVAILABLE = "NVIDIA_NVML_UNAVAILABLE"
    NVIDIA_DEVICE_NOT_FOUND = "NVIDIA_DEVICE_NOT_FOUND"
    NVIDIA_TELEMETRY_UNAVAILABLE = "NVIDIA_TELEMETRY_UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class AgentStartupProblem:
    code: AgentStartupFailureCode
    setting: str
    message: str

    def __str__(self) -> str:
        return f"[{self.code}] {self.setting}: {self.message}"


class AgentStartupError(RuntimeError):
    def __init__(self, problem: AgentStartupProblem) -> None:
        super().__init__(str(problem))
        self.problem = problem


class AgentObservationError(RuntimeError):
    def __init__(self, problem: AgentStartupProblem) -> None:
        super().__init__(str(problem))
        self.problem = problem


def nvidia_runtime_observed(
    *,
    environ: dict[str, str] | None = None,
    device_root: Path = Path("/dev"),
) -> bool:
    """Return whether the container has affirmative NVIDIA runtime evidence."""

    environment = os.environ if environ is None else environ
    visible_devices = environment.get("NVIDIA_VISIBLE_DEVICES", "").strip().lower()
    if visible_devices not in {"", "none", "void"}:
        return True
    return any((device_root / name).exists() for name in ("nvidiactl", "nvidia-uvm", "nvidia0"))


def nvidia_required(
    mode: str,
    *,
    environ: dict[str, str] | None = None,
    device_root: Path = Path("/dev"),
) -> bool:
    if mode == "nvidia":
        return True
    if mode == "cpu":
        return False
    return nvidia_runtime_observed(environ=environ, device_root=device_root)


def _runtime_description() -> str:
    libc_name, libc_version = platform.libc_ver()
    if libc_name:
        return f"{libc_name} {libc_version}".strip()
    if Path("/lib/ld-musl-x86_64.so.1").exists():
        return "musl"
    return "unknown libc"


def validate_nvidia_collection(
    collection: NvidiaCollection,
    *,
    required: bool,
    startup: bool = True,
) -> None:
    """Enforce the GPU-node startup/publication contract without fabricating observations."""

    if not required:
        return
    setting = "MODELFORGE_AGENT_ACCELERATOR_MODE=nvidia"
    if collection.availability is Availability.TEMPORARILY_FAILED:
        reason = collection.reason or "NVML telemetry collection temporarily failed"
        problem = AgentStartupProblem(
            code=AgentStartupFailureCode.NVIDIA_TELEMETRY_UNAVAILABLE,
            setting=setting,
            message=f"NVML returned a temporary incomplete observation ({reason})",
        )
        if startup:
            raise AgentStartupError(problem)
        raise AgentObservationError(problem)
    if collection.availability is not Availability.KNOWN:
        reason = collection.reason or "NVML did not provide a reason"
        raise AgentStartupError(
            AgentStartupProblem(
                code=AgentStartupFailureCode.NVIDIA_NVML_UNAVAILABLE,
                setting=setting,
                message=(
                    f"NVML is unavailable ({reason}) under {_runtime_description()}; "
                    "verify the NVIDIA Container Toolkit, injected driver libraries, and "
                    "/dev/nvidia* device mapping"
                ),
            )
        )
    if not collection.inventory:
        raise AgentStartupError(
            AgentStartupProblem(
                code=AgentStartupFailureCode.NVIDIA_DEVICE_NOT_FOUND,
                setting=setting,
                message="NVML initialized but returned no NVIDIA accelerator inventory",
            )
        )
    inventory_uuids = {item.device_uuid for item in collection.inventory}
    telemetry_uuids = {item.device_uuid for item in collection.telemetry}
    missing = sorted(inventory_uuids - telemetry_uuids)
    if missing:
        raise AgentStartupError(
            AgentStartupProblem(
                code=AgentStartupFailureCode.NVIDIA_TELEMETRY_UNAVAILABLE,
                setting=setting,
                message="NVML returned no telemetry for accelerator(s): " + ", ".join(missing),
            )
        )
