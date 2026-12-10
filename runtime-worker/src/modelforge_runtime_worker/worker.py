from __future__ import annotations

import logging
import multiprocessing
import threading
import time
from pathlib import Path
from queue import Empty
from typing import Any, Literal

import httpx

from modelforge_runtime_worker.contracts import (
    AgentRuntimeProbeComplete,
    AgentRuntimeProbeFailure,
    AgentRuntimeProbeLease,
    AgentRuntimeProbeProgress,
    AgentServingJobLease,
)
from modelforge_runtime_worker.default_model import ExternalDemand, OllamaDefaultModel
from modelforge_runtime_worker.ollama_inventory import OllamaInventory
from modelforge_runtime_worker.probe import (
    ProbeFailure,
    child_entry,
    confined,
    gpu_sample,
    verify_artifacts,
)
from modelforge_runtime_worker.serving import ServingEngine
from modelforge_runtime_worker.settings import RuntimeWorkerSettings
from modelforge_runtime_worker.transport import RuntimeTransport

logger = logging.getLogger(__name__)


class ProbeCancelled(ProbeFailure):
    def __init__(self) -> None:
        super().__init__("CANCELLED", "runtime probe was cancelled")


class RuntimeWorker:
    def __init__(
        self,
        settings: RuntimeWorkerSettings,
        transport: Any | None = None,
    ) -> None:
        self.settings = settings
        self.transport = transport or RuntimeTransport(
            settings.control_plane_url,
            settings.request_timeout_seconds,
            settings.tls_verify,
        )
        self.default_model = OllamaDefaultModel(
            settings.ollama_default_model,
            num_ctx=settings.ollama_default_num_ctx,
            check_seconds=settings.ollama_default_check_seconds,
            yield_free_bytes=settings.ollama_default_yield_free_bytes,
            restore_headroom_bytes=settings.ollama_default_restore_headroom_bytes,
            restore_stable_checks=settings.ollama_default_restore_stable_checks,
            yield_host_available_bytes=settings.ollama_default_yield_host_available_bytes,
            restore_host_available_bytes=settings.ollama_default_restore_host_available_bytes,
            host_yield_hold_seconds=settings.ollama_default_host_yield_hold_seconds,
            external_demand=self._external_demand,
        )
        self.ollama_inventory = OllamaInventory(settings.ollama_inventory_seconds)
        self.serving = ServingEngine(
            settings.artifact_root,
            settings.reclaim_tolerance_bytes,
            before_ollama_load=self._make_room_for_ollama,
        )

    def _external_demand(self) -> ExternalDemand:
        # Also covers a control plane that does not serve the route yet, during a rolling update.
        if not hasattr(self.transport, "external_creative_demand"):
            return ExternalDemand()
        try:
            value = self.transport.external_creative_demand(self.credential())
            return ExternalDemand(queued=int(value["queued"]), granted=int(value["granted"]))
        except (httpx.HTTPError, RuntimeError, OSError, KeyError, TypeError, ValueError) as exc:
            logger.warning("external creative demand is unavailable: %s", type(exc).__name__)
            return ExternalDemand()

    def _make_room_for_ollama(self, runtime_profile: dict[str, Any]) -> None:
        if not self.default_model.enabled:
            return
        alias = str(runtime_profile.get("launch_parameters", {}).get("ollama_model", ""))
        try:
            required = self.default_model.required_bytes(alias)
        except ProbeFailure:
            required = 0
        self.default_model.make_room(required)

    def credential(self) -> str:
        value = self.settings.credential_file.read_text(encoding="utf-8").strip()
        if not value:
            raise RuntimeError("runtime worker node credential is unavailable")
        return value

    def _progress(
        self,
        lease: AgentRuntimeProbeLease,
        status: Literal["preparing", "loading", "healthchecking", "ready", "unloading"],
    ) -> None:
        response = self.transport.progress(
            str(lease.probe_id),
            self.credential(),
            AgentRuntimeProbeProgress(
                lease_token=lease.lease_token,
                status=status,
                details={},
            ).model_dump(mode="json"),
        )
        if response.get("cancel_requested"):
            raise ProbeCancelled()

    def _after_unload(self, baseline: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        after = gpu_sample()
        deadline = time.monotonic() + 10
        while (
            after["used_vram_bytes"]
            > baseline["used_vram_bytes"] + self.settings.reclaim_tolerance_bytes
            and time.monotonic() < deadline
        ):
            time.sleep(0.5)
            after = gpu_sample()
        reclaimed = (
            after["used_vram_bytes"]
            <= baseline["used_vram_bytes"] + self.settings.reclaim_tolerance_bytes
        )
        return after, reclaimed

    def execute(self, raw_lease: dict[str, Any]) -> None:
        lease = AgentRuntimeProbeLease.model_validate(raw_lease)
        configured_root = self.settings.artifact_root.resolve()
        if Path(lease.artifact_root).resolve() != configured_root:
            raise ProbeFailure(
                "ARTIFACT_PATH_INVALID", "server artifact root differs from worker root"
            )
        model_path = confined(configured_root, lease.artifact_relative_path)
        self._progress(lease, "preparing")
        verify_artifacts(model_path, lease.expected_manifest)
        if lease.runtime_profile.get("adapter") == "ollama":
            self._make_room_for_ollama(lease.runtime_profile)
        baseline = gpu_sample()
        context = multiprocessing.get_context("spawn")
        queue = context.Queue()
        process = context.Process(
            target=child_entry,
            args=(lease.model_dump(mode="json"), str(model_path), queue),
        )
        process.start()
        result: dict[str, Any] | None = None
        failure: ProbeFailure | None = None
        deadline = time.monotonic() + self.settings.child_timeout_seconds
        while process.is_alive() and time.monotonic() < deadline:
            try:
                message = queue.get(timeout=0.5)
            except Empty:
                continue
            if message["type"] == "phase":
                try:
                    phase = message["value"]
                    if phase not in {"loading", "healthchecking"}:
                        raise ProbeFailure("RUNTIME_CRASH", "worker returned an invalid phase")
                    self._progress(lease, phase)
                except ProbeCancelled:
                    process.terminate()
                    failure = ProbeCancelled()
                    break
            elif message["type"] == "result":
                result = dict(message["value"])
            elif message["type"] == "failure":
                failure = ProbeFailure(message["code"], message["message"])
        if process.is_alive():
            process.terminate()
            failure = failure or ProbeFailure("TIMEOUT", "runtime probe child timed out")
        process.join(timeout=10)
        while result is None and failure is None:
            try:
                message = queue.get_nowait()
            except Empty:
                break
            if message["type"] == "result":
                result = dict(message["value"])
            elif message["type"] == "failure":
                failure = ProbeFailure(message["code"], message["message"])
        if lease.runtime_profile.get("adapter") == "ollama" and (failure or not result):
            from modelforge_runtime_worker.ollama_assistant import OllamaAssistantAdapter

            cleanup = OllamaAssistantAdapter()
            cleanup.inspect_support(lease.model_dump(mode="json"))
            cleanup.prepare()
            try:
                cleanup.cleanup_failed_probe(lease.runtime_profile)
            except ProbeFailure as exc:
                raise ProbeFailure(
                    "RESIDENCY_UNCERTAIN", "failed probe could not prove its Ollama model unloaded"
                ) from exc
        after, reclaimed = self._after_unload(baseline)
        if failure:
            raise failure
        if not result:
            raise ProbeFailure("RUNTIME_CRASH", "runtime probe child returned no result")
        self._progress(lease, "ready")
        self._progress(lease, "unloading")
        result["measured_resources"]["samples"]["after_unload"] = after
        result["measured_resources"]["after_unload_vram_bytes"] = after["used_vram_bytes"]
        result["measured_resources"]["reclaimed_vram_bytes"] = max(
            0,
            result["measured_resources"]["peak_vram_bytes"] - after["used_vram_bytes"],
        )
        result["unload_result"] = {
            "status": "passed" if reclaimed else "failed",
            "process_exited": process.exitcode == 0,
            "reclaimed": reclaimed,
            "baseline_tolerance_bytes": self.settings.reclaim_tolerance_bytes,
        }
        if not reclaimed:
            raise ProbeFailure("GPU_MEMORY_NOT_RECLAIMED", "GPU memory did not return to baseline")
        payload = AgentRuntimeProbeComplete(
            lease_token=lease.lease_token,
            **result,
        )
        self.transport.complete(
            str(lease.probe_id), self.credential(), payload.model_dump(mode="json")
        )

    def run_once(self) -> bool:
        credential = self.credential()
        if hasattr(self.transport, "report_serving_state"):
            self.transport.report_serving_state(
                credential,
                self.serving.state_report().model_dump(mode="json"),
            )
        if hasattr(self.transport, "next_serving_job"):
            try:
                serving_lease = self.transport.next_serving_job(
                    credential,
                    wait_seconds=self.settings.serving_long_poll_seconds,
                )
            except TypeError:
                # Compatibility for injected M5/M6 test transports and a rolling
                # control-plane/worker deployment. Production transport is typed.
                serving_lease = self.transport.next_serving_job(credential)
            if serving_lease:
                job_id = str(serving_lease["job_id"])
                parsed_lease = AgentServingJobLease.model_validate(serving_lease)
                stop_monitor = threading.Event()
                cancellation_requested = threading.Event()
                monitor: threading.Thread | None = None
                if parsed_lease.lab_run_id and hasattr(
                    self.transport, "check_serving_job_cancellation"
                ):
                    monitor = threading.Thread(
                        target=self._monitor_lab_cancellation,
                        args=(
                            job_id,
                            parsed_lease.lease_token,
                            credential,
                            stop_monitor,
                            cancellation_requested,
                        ),
                        name="lab-run-cancellation-heartbeat",
                        daemon=True,
                    )
                    monitor.start()

                def stop_heartbeat() -> None:
                    stop_monitor.set()
                    if monitor is not None:
                        monitor.join(timeout=1.0)

                def acknowledge_if_requested(worker_state: str) -> bool:
                    if (
                        parsed_lease.operation != "invoke"
                        or not cancellation_requested.is_set()
                        or not hasattr(self.transport, "acknowledge_serving_job_cancellation")
                    ):
                        return False
                    self.transport.acknowledge_serving_job_cancellation(
                        job_id,
                        credential,
                        {
                            "lease_token": parsed_lease.lease_token,
                            "worker_instance_id": self.serving.worker_instance_id,
                            "state": worker_state,
                        },
                    )
                    return True

                try:
                    completed = self.serving.execute(serving_lease)
                except ProbeFailure as exc:
                    failure = self.serving.failure(serving_lease, exc)
                    stop_heartbeat()
                    if not acknowledge_if_requested(failure.state):
                        self.transport.fail_serving_job(
                            job_id,
                            credential,
                            failure.model_dump(mode="json"),
                        )
                except (OSError, RuntimeError, ValueError, KeyError) as exc:
                    failure = self.serving.failure(
                        serving_lease,
                        ProbeFailure("RUNTIME_CRASH", type(exc).__name__),
                    )
                    stop_heartbeat()
                    if not acknowledge_if_requested(failure.state):
                        self.transport.fail_serving_job(
                            job_id,
                            credential,
                            failure.model_dump(mode="json"),
                        )
                else:
                    stop_heartbeat()
                    if not acknowledge_if_requested(completed.state):
                        self.transport.complete_serving_job(
                            job_id,
                            credential,
                            completed.model_dump(mode="json"),
                        )
                finally:
                    stop_heartbeat()
                return True
        lease = self.transport.next_probe(credential)
        if not lease:
            # Idle: keep the host default Ollama model loaded, or let it yield (ADR 0062).
            self.default_model.tick()
            self.ollama_inventory.tick(self.transport, credential)
            return False
        try:
            self.execute(lease)
        except ProbeFailure as exc:
            validated = AgentRuntimeProbeLease.model_validate(lease)
            self.transport.fail(
                str(validated.probe_id),
                credential,
                AgentRuntimeProbeFailure(
                    lease_token=validated.lease_token,
                    failure_code=exc.code,
                    failure_message=str(exc),
                    details={"exception_type": type(exc).__name__},
                ).model_dump(mode="json"),
            )
        return True

    def _monitor_lab_cancellation(
        self,
        job_id: str,
        lease_token: str,
        credential: str,
        stop: threading.Event,
        cancellation_requested: threading.Event,
    ) -> None:
        while not stop.is_set():
            try:
                response = self.transport.check_serving_job_cancellation(
                    job_id,
                    credential,
                    {"lease_token": lease_token},
                )
                if response.get("cancel_requested") is True:
                    cancellation_requested.set()
            except Exception as exc:
                # A missed poll does not authorize retry or completion: the control plane
                # rechecks cancellation atomically when the worker reports its result.
                logger.debug("LAB cancellation poll failed (%s)", type(exc).__name__)
            if stop.wait(1.0):
                return

    def close(self) -> None:
        self.transport.close()
