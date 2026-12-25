from __future__ import annotations

import itertools
import logging
import math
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
from modelforge_runtime_worker.serving import ServingEngine, StreamCancelled
from modelforge_runtime_worker.settings import RuntimeWorkerSettings
from modelforge_runtime_worker.transport import RuntimeTransport

logger = logging.getLogger(__name__)


class ProbeCancelled(ProbeFailure):
    def __init__(self) -> None:
        super().__init__("CANCELLED", "runtime probe was cancelled")


# Streamed deltas are bundled: at most one chunk post per window (a tool-call delta and the final
# flush go at once). The first delta is posted at once, so the first token is never held back.
DELTA_POST_INTERVAL_SECONDS = 0.1
_delta_clock = time.monotonic
# Idle bookkeeping (serving-state heartbeat, probe polling) reads this clock; tests replace it.
_idle_clock = time.monotonic


class DeltaPoster:
    """Bundles streamed chat deltas into ordered chunk posts and watches for cancellation.

    Content deltas are concatenated and posted at most once per DELTA_POST_INTERVAL_SECONDS;
    a tool-call delta is posted at once (after any pending content), and `flush` posts what is
    left before the worker completes the job. Sequences count posts (0..n-1), not tokens.
    Every chunk answer says whether the gateway cancelled the job; when no post was due for a
    window the worker asks the cancellation endpoint instead, so cancellation is seen at least
    every window. Once cancelled it raises StreamCancelled, which closes the Ollama stream; the
    worker then acknowledges the cancellation instead of completing.

    A timer thread (`start`/`close`) posts buffered content once its window has passed even when
    Ollama pauses, so a burst never waits for the next token. Posts are serialized by one lock;
    a failure or cancellation the timer meets is raised at the next delta or at `flush`; any
    other error there is kept as STREAM_DELIVERY_FAILED, so the timer thread never dies with
    buffered text.
    """

    def __init__(
        self,
        transport: Any,
        job_id: str,
        lease_token: str,
        credential: str,
        cancellation_requested: threading.Event,
    ) -> None:
        self.transport = transport
        self.job_id = job_id
        self.lease_token = lease_token
        self.credential = credential
        self.cancellation_requested = cancellation_requested
        self.sequence = itertools.count()
        self.pending: list[str] = []
        self.contacted = -math.inf
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._error: ProbeFailure | None = None
        self._timer: threading.Thread | None = None

    def __call__(self, delta: dict[str, Any]) -> None:
        with self._lock:
            self._raise_timer_error()
            tool_calls = delta.get("tool_calls")
            content = delta.get("content")
            if isinstance(content, str) and content:
                self.pending.append(content)
            if tool_calls:
                self._flush_content()
                self._post({"tool_calls": tool_calls})
            elif _delta_clock() - self.contacted >= DELTA_POST_INTERVAL_SECONDS:
                if self.pending:
                    self._flush_content()
                else:
                    self._check()

    def flush(self) -> None:
        with self._lock:
            self._raise_timer_error()
            self._flush_content()

    def tick(self) -> None:
        """Post buffered content whose window has passed, even if no further delta arrives."""

        with self._lock:
            if self._error is not None or not self.pending:
                return
            if _delta_clock() - self.contacted < DELTA_POST_INTERVAL_SECONDS:
                return
            try:
                self._flush_content()
            except ProbeFailure as exc:
                self._error = exc
            except Exception as exc:  # noqa: BLE001 - the timer thread must not die silently
                # Anything else would end the timer thread and lose the buffered text without
                # a trace; it fails this request as undeliverable at the next delta or flush.
                logger.warning("stream delta flush failed (%s)", type(exc).__name__)
                failure = ProbeFailure(
                    "STREAM_DELIVERY_FAILED", "streamed delta could not be delivered"
                )
                failure.__cause__ = exc
                self._error = failure

    def start(self) -> None:
        def run() -> None:
            while not self._stop.wait(DELTA_POST_INTERVAL_SECONDS / 2):
                self.tick()

        self._timer = threading.Thread(target=run, name="stream-delta-flush", daemon=True)
        self._timer.start()

    def close(self) -> None:
        self._stop.set()
        if self._timer is not None:
            self._timer.join(timeout=1.0)

    def _raise_timer_error(self) -> None:
        if self._error is not None:
            raise self._error

    def _flush_content(self) -> None:
        if self.pending:
            content, self.pending = "".join(self.pending), []
            self._post({"content": content})

    def _cancelled(self) -> StreamCancelled:
        self.cancellation_requested.set()
        return StreamCancelled()

    def _check(self) -> None:
        self.contacted = _delta_clock()
        try:
            response = self.transport.check_serving_job_cancellation(
                self.job_id, self.credential, {"lease_token": self.lease_token}
            )
        except httpx.HTTPError as exc:
            # A missed check does not stop the answer; the next window checks again and the
            # control plane discards a completion that arrives after a cancellation.
            logger.debug("stream cancellation check failed (%s)", type(exc).__name__)
            return
        if response.get("cancel_requested") is True:
            raise self._cancelled()

    def _post(self, delta: dict[str, Any]) -> None:
        self.contacted = _delta_clock()
        try:
            response = self.transport.post_serving_job_chunk(
                self.job_id,
                self.credential,
                {"lease_token": self.lease_token, "sequence": next(self.sequence), "delta": delta},
            )
        except httpx.HTTPError as exc:
            self._check()
            raise ProbeFailure(
                "STREAM_DELIVERY_FAILED", "streamed delta could not be delivered"
            ) from exc
        if response.get("cancel_requested") is True:
            raise self._cancelled()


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
        # The last serving-state report the control plane accepted, without its timestamp, and
        # when it was sent; an unchanged state is re-sent only as a heartbeat.
        self._last_state_report: dict[str, Any] | None = None
        self._last_state_sent_at = -math.inf
        self._next_probe_poll_at = -math.inf

    def _report_serving_state(self, credential: str) -> None:
        """Send the serving state when it changed, and otherwise at most once per heartbeat.

        While nothing runs the report is identical on every pass; sending it each time cost the
        control plane a locked read and a commit per second.
        """
        report = self.serving.state_report().model_dump(mode="json")
        comparable = {key: value for key, value in report.items() if key != "observed_at"}
        now = _idle_clock()
        if (
            comparable == self._last_state_report
            and now - self._last_state_sent_at < self.settings.serving_state_heartbeat_seconds
        ):
            return
        self.transport.report_serving_state(credential, report)
        self._last_state_report = comparable
        self._last_state_sent_at = now

    def _next_probe(self, credential: str) -> dict[str, Any] | None:
        """Runtime probes are operator-started and rare: ask for one every poll interval."""
        now = _idle_clock()
        if now < self._next_probe_poll_at:
            return None
        self._next_probe_poll_at = now + self.settings.poll_interval_seconds
        lease: dict[str, Any] | None = self.transport.next_probe(credential)
        if lease:
            # Several queued probes run back to back.
            self._next_probe_poll_at = -math.inf
        return lease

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
            self._report_serving_state(credential)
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

                on_delta = self._delta_poster(
                    parsed_lease, credential, cancellation_requested
                )

                if on_delta is not None:
                    on_delta.start()

                def stop_heartbeat() -> None:
                    if on_delta is not None:
                        on_delta.close()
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
                    completed = (
                        self.serving.execute(serving_lease, on_delta)
                        if on_delta is not None
                        else self.serving.execute(serving_lease)
                    )
                    if on_delta is not None:
                        on_delta.flush()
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
        lease = self._next_probe(credential)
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

    def _delta_poster(
        self,
        lease: AgentServingJobLease,
        credential: str,
        cancellation_requested: threading.Event,
    ) -> DeltaPoster | None:
        """The delta callback for a streaming chat lease, or None for any other lease."""

        payload = lease.modality_payload or {}
        if (
            lease.operation != "invoke"
            or lease.lab_run_id is not None
            or payload.get("kind") != "chat"
            or not payload.get("stream_ref")
            or not hasattr(self.transport, "post_serving_job_chunk")
            or not hasattr(self.transport, "check_serving_job_cancellation")
        ):
            return None
        return DeltaPoster(
            self.transport, str(lease.job_id), lease.lease_token, credential, cancellation_requested
        )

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
