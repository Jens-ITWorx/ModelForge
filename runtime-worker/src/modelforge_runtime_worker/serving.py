from __future__ import annotations

import socket
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from modelforge_runtime_worker.adapters import (
    QwenRerankerAdapter,
    RuntimeAdapter,
    SentenceTransformersAdapter,
    adapter_for,
)
from modelforge_runtime_worker.contracts import (
    AgentResidentState,
    AgentServingJobComplete,
    AgentServingJobFailure,
    AgentServingJobLease,
    AgentServingStateReport,
)
from modelforge_runtime_worker.probe import ProbeFailure, confined, gpu_sample, verify_artifacts


@dataclass
class ResidentSlot:
    deployment_id: uuid.UUID
    adapter: RuntimeAdapter
    artifact_set_id: uuid.UUID
    runtime_profile_id: str
    runtime_environment_fingerprint: str
    revision_sha: str
    state: str = "warm"
    load_count: int = 1
    health: dict[str, Any] = field(default_factory=dict)
    baseline_vram_bytes: int = 0
    loaded_vram_bytes: int = 0
    baseline_process_vram_bytes: int = 0
    loaded_process_vram_bytes: int = 0


# Failures scoped to one request: the caller's own input (including an Ollama HTTP 400 on chat),
# a model answer the worker rejected (MODEL_OUTPUT_REJECTED: text under a required tool choice,
# a malformed tool call, too many tool calls), a streamed generation that outran the chat
# deadline while Ollama kept answering (GENERATION_TIMEOUT), or a streamed delta the control plane
# could not take (STREAM_DELIVERY_FAILED: a Redis blip or an API restart; the Ollama stream was
# closed, the runtime state is known). They fail only that job: the resident
# model is unaffected, so the slot returns to warm and the next request on the deployment is
# served. Every other failure (runtime, identity, INVALID_OUTPUT) keeps the slot busy: fail closed.
CLIENT_INPUT_FAILURES = frozenset(
    {
        "INPUT_TOO_LONG",
        "INVALID_INPUT",
        "MODEL_OUTPUT_REJECTED",
        "GENERATION_TIMEOUT",
        "STREAM_DELIVERY_FAILED",
    }
)


class StreamCancelled(ProbeFailure):
    """The gateway's client left: the stream was stopped between deltas. Not a model failure."""

    def __init__(self) -> None:
        super().__init__("CANCELLED", "streamed chat answer was cancelled")

_SPECIALIZED_OUTPUTS = {
    "assistant.ops": "assistant_text",
    "document.ocr": "ocr_text",
    "vision.embedding": "float_vector",
    "speech.transcription": "transcription",
}


def _expected_output(lease: AgentServingJobLease, payload: dict[str, Any] | None) -> str:
    """The output type a specialized capability must return for this payload.

    Every capability served by the Ollama adapter answers a chat payload with a chat completion and
    the bounded assistant payload (also its health probe) with assistant text.
    """

    if lease.runtime_profile.get("adapter") == "ollama":
        if payload is not None and payload.get("kind") == "chat":
            return "chat_completion"
        return "assistant_text"
    expected = _SPECIALIZED_OUTPUTS.get(lease.capability)
    if expected is None:
        raise ProbeFailure(
            "RUNTIME_INCOMPATIBLE", "capability has no execution path on this worker"
        )
    return expected


class ServingEngine:
    """Bounded typed multi-residency worker; never an arbitrary model server."""

    def __init__(
        self,
        artifact_root: Path,
        reclaim_tolerance_bytes: int,
        before_ollama_load: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.artifact_root = artifact_root.resolve()
        # Lets the host default Ollama model make room before an Ollama-backed load (ADR 0062).
        self.before_ollama_load = before_ollama_load
        self.reclaim_tolerance_bytes = reclaim_tolerance_bytes
        self.worker_instance_id = f"{socket.gethostname()}-{uuid.uuid4()}"
        self.generation = int(time.time_ns())
        self.slots: dict[uuid.UUID, ResidentSlot] = {}
        self._failed_adapters: dict[uuid.UUID, RuntimeAdapter] = {}
        self._failed_leases: dict[uuid.UUID, AgentServingJobLease] = {}
        self._transition_state = "cold"
        self._last_deployment_id: uuid.UUID | None = None
        self._cold_health: dict[str, Any] = {
            "process": "healthy",
            "runtime": "unavailable",
            "model": "unavailable",
            "capability": "ready_on_demand",
        }

    @property
    def deployment_id(self) -> uuid.UUID | None:
        return (
            self._last_deployment_id
            if self._last_deployment_id in {*self.slots, *self._failed_adapters}
            else None
        )

    @property
    def adapter(self) -> RuntimeAdapter | None:
        slot = self.slots.get(self.deployment_id) if self.deployment_id else None
        return slot.adapter if slot else None

    @property
    def state(self) -> str:
        if self._transition_state in {"loading", "draining", "unloading", "failed"}:
            return self._transition_state
        states = {slot.state for slot in self.slots.values()}
        return "busy" if "busy" in states else ("warm" if states else "cold")

    @property
    def load_count(self) -> int:
        return sum(slot.load_count for slot in self.slots.values()) + len(self._failed_adapters)

    @property
    def health(self) -> dict[str, Any]:
        if self._failed_adapters:
            return {
                "process": "healthy",
                "runtime": "failed",
                "model": "unknown",
                "capability": "unavailable",
            }
        if not self.slots:
            return self._cold_health
        return {
            "process": "healthy",
            "runtime": "healthy",
            "model": "healthy",
            "capability": "healthy",
            "resident_count": len(self.slots),
        }

    def state_report(self) -> AgentServingStateReport:
        return AgentServingStateReport(
            worker_instance_id=self.worker_instance_id,
            deployment_id=self.deployment_id,
            state=self.state,  # type: ignore[arg-type]
            load_count=self.load_count,
            health=self.health,
            observed_at=datetime.now(UTC),
            generation=self.generation,
            residencies=[
                AgentResidentState(
                    deployment_id=slot.deployment_id,
                    state=slot.state,  # type: ignore[arg-type]
                    load_count=slot.load_count,
                    health=slot.health,
                    resident_vram_bytes=max(
                        0, slot.loaded_process_vram_bytes - slot.baseline_process_vram_bytes
                    ),
                    artifact_set_id=slot.artifact_set_id,
                    runtime_profile_id=uuid.UUID(slot.runtime_profile_id),
                    runtime_environment_fingerprint=slot.runtime_environment_fingerprint,
                    revision_sha=slot.revision_sha,
                )
                for slot in self.slots.values()
            ]
            + [
                AgentResidentState(
                    deployment_id=deployment_id,
                    state="failed",
                    load_count=1,
                    health=self.health,
                    resident_vram_bytes=max(
                        0,
                        int(
                            getattr(self._failed_adapters[deployment_id], "loaded", {}).get(
                                "process_used_vram_bytes", 0
                            )
                        ),
                    ),
                    artifact_set_id=lease.artifact_set_id,
                    runtime_profile_id=uuid.UUID(lease.runtime_profile["id"]),
                    runtime_environment_fingerprint=lease.runtime_environment["fingerprint"],
                    revision_sha=lease.revision_sha,
                )
                for deployment_id, lease in self._failed_leases.items()
            ],
        )

    def _model_path(self, lease: AgentServingJobLease) -> Path:
        if Path(lease.artifact_root).resolve() != self.artifact_root:
            raise ProbeFailure(
                "ARTIFACT_PATH_INVALID", "server artifact root differs from worker root"
            )
        return confined(self.artifact_root, lease.artifact_relative_path)

    def _load(self, lease: AgentServingJobLease) -> tuple[dict[str, Any], dict[str, Any]]:
        if lease.deployment_id in self._failed_adapters:
            raise ProbeFailure(
                "RESIDENCY_UNCERTAIN",
                "owned external residency requires explicit unload before reload",
            )
        existing = self.slots.get(lease.deployment_id)
        if existing:
            self._last_deployment_id = lease.deployment_id
            return (
                {"already_resident": True},
                {
                    "load_time_ms": 0.0,
                    "baseline_vram_bytes": existing.baseline_vram_bytes,
                    "loaded_vram_bytes": existing.loaded_vram_bytes,
                    "baseline_process_vram_bytes": existing.baseline_process_vram_bytes,
                    "loaded_process_vram_bytes": existing.loaded_process_vram_bytes,
                },
            )
        model_path = self._model_path(lease)
        verify_artifacts(model_path, lease.expected_manifest)
        self._transition_state = "loading"
        adapter = adapter_for(str(lease.runtime_profile["adapter"]))
        adapter.inspect_support(lease.model_dump(mode="json"))
        adapter.prepare()
        if self.before_ollama_load and lease.runtime_profile.get("adapter") == "ollama":
            self.before_ollama_load(lease.runtime_profile)
        try:
            adapter.start(model_path, lease.runtime_profile)
            if lease.capability == "rag.embedding":
                if not isinstance(adapter, SentenceTransformersAdapter):
                    raise ProbeFailure("RUNTIME_INCOMPATIBLE", "embedding adapter is invalid")
                health_input_type = (
                    "document"
                    if lease.runtime_profile.get("launch_parameters", {}).get(
                        "embedding_input_semantics"
                    )
                    else "raw"
                )
                health_probe = adapter.invoke(
                    ["ModelForge capability functional health probe"],
                    input_type=health_input_type,
                )
                if (
                    health_probe["dimension"] != lease.expected_dimension
                    or health_probe["finite"] is not True
                    or health_probe["normalized"] is not True
                ):
                    raise ProbeFailure(
                        "HEALTHCHECK_FAILED", "functional embedding health probe failed"
                    )
                health_summary = {"functional_health_dimension": health_probe["dimension"]}
            elif lease.capability == "rag.reranking":
                if not isinstance(adapter, QwenRerankerAdapter):
                    raise ProbeFailure("RUNTIME_INCOMPATIBLE", "reranker adapter is invalid")
                health_probe = adapter.probe("ModelForge local reranking health query")
                if health_probe.get("finite") is not True or health_probe.get("count") != 1:
                    raise ProbeFailure(
                        "HEALTHCHECK_FAILED", "functional reranking health probe failed"
                    )
                health_summary = {"functional_health_ranking": True}
            else:
                health_probe = adapter.probe("ModelForge specialized capability health probe")
                expected_output = _expected_output(lease, None)
                if (
                    health_probe.get("status") != "passed"
                    or health_probe.get("output_type") != expected_output
                ):
                    raise ProbeFailure("HEALTHCHECK_FAILED", "specialized functional probe failed")
                health_summary = {"functional_health_output_type": expected_output}
            health = {
                "process": "healthy",
                "runtime": "healthy",
                "model": "healthy",
                "capability": "healthy",
            }
            slot = ResidentSlot(
                deployment_id=lease.deployment_id,
                adapter=adapter,
                artifact_set_id=lease.artifact_set_id,
                runtime_profile_id=str(lease.runtime_profile.get("id", "")),
                runtime_environment_fingerprint=str(
                    lease.runtime_environment.get("fingerprint", "")
                ),
                revision_sha=lease.revision_sha,
                health=health,
                baseline_vram_bytes=int(adapter.before["used_vram_bytes"]),
                loaded_vram_bytes=int(adapter.loaded["used_vram_bytes"]),
                baseline_process_vram_bytes=int(adapter.before["process_used_vram_bytes"]),
                loaded_process_vram_bytes=int(adapter.loaded["process_used_vram_bytes"]),
            )
            self.slots[lease.deployment_id] = slot
            self._last_deployment_id = lease.deployment_id
            self._transition_state = "warm"
            return (
                health_summary,
                {
                    "load_time_ms": adapter.load_time_ms,
                    "baseline_vram_bytes": slot.baseline_vram_bytes,
                    "loaded_vram_bytes": slot.loaded_vram_bytes,
                    "baseline_process_vram_bytes": slot.baseline_process_vram_bytes,
                    "loaded_process_vram_bytes": slot.loaded_process_vram_bytes,
                    "health_inference_time_ms": float(
                        health_probe.get("inference_time_ms", health_probe.get("latency_ms", 0.0))
                    ),
                },
            )

        except Exception:  # noqa: BLE001 - lifecycle boundary must reclaim partial loads.
            self._transition_state = "failed"
            try:
                adapter.stop()
                adapter.unload()
            except Exception:  # noqa: BLE001 - retain ownership until cold is proven.
                self._failed_adapters[lease.deployment_id] = adapter
                self._failed_leases[lease.deployment_id] = lease
                self._last_deployment_id = lease.deployment_id
                raise ProbeFailure(
                    "RESIDENCY_UNCERTAIN", "failed runtime load could not prove model cleanup"
                ) from None
            raise

    def _invoke(
        self,
        lease: AgentServingJobLease,
        on_delta: Callable[[dict[str, Any]], None] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        slot = self.slots.get(lease.deployment_id)
        if slot is None:
            raise ProbeFailure("RESIDENCY_LOAD_FAILED", "deployment is not resident")
        self._last_deployment_id = lease.deployment_id
        slot.state = "busy"
        adapter = slot.adapter
        if lease.capability == "rag.embedding":
            if not lease.input or not isinstance(adapter, SentenceTransformersAdapter):
                raise ProbeFailure("INVALID_INPUT", "embedding invoke job has no valid input")
            result = adapter.invoke(lease.input, input_type=lease.input_type)
            if (
                result["dimension"] != lease.expected_dimension
                or result["finite"] is not True
                or result["normalized"] is not True
            ):
                slot.state = "warm"
                raise ProbeFailure(
                    "INVALID_OUTPUT", "embedding output violated capability contract"
                )
        elif lease.capability == "rag.reranking":
            if (
                not lease.rerank_query
                or not lease.rerank_documents
                or lease.top_n is None
                or not isinstance(adapter, QwenRerankerAdapter)
            ):
                raise ProbeFailure("INVALID_INPUT", "reranking invoke payload is invalid")
            result = adapter.rerank(lease.rerank_query, lease.rerank_documents, lease.top_n)
            if result.get("finite") is not True or len(result.get("results", [])) != lease.top_n:
                slot.state = "warm"
                raise ProbeFailure("INVALID_OUTPUT", "reranker output violated capability contract")
        else:
            if lease.modality_payload is None:
                raise ProbeFailure("INVALID_INPUT", "modality invoke payload is missing")
            try:
                expected_output = _expected_output(lease, lease.modality_payload)
            except ProbeFailure:
                slot.state = "warm"
                raise
            invoke_chat = getattr(adapter, "invoke_chat", None)
            streamed = (
                on_delta is not None
                and callable(invoke_chat)
                and lease.modality_payload.get("kind") == "chat"
                and bool(lease.modality_payload.get("stream_ref"))
            )
            try:
                if streamed and invoke_chat is not None:
                    result = invoke_chat(lease.modality_payload, on_delta)
                else:
                    result = adapter.invoke_modality(lease.modality_payload)
            except ProbeFailure as exc:
                if exc.code in CLIENT_INPUT_FAILURES or isinstance(exc, StreamCancelled):
                    slot.state = "warm"
                raise
            if result.get("output_type") != expected_output:
                slot.state = "warm"
                raise ProbeFailure("INVALID_OUTPUT", "specialized output violated its contract")
        slot.state = "warm"
        slot.health = {
            "process": "healthy",
            "runtime": "healthy",
            "model": "healthy",
            "capability": "healthy",
        }
        timings = result.get("timings", {})
        metrics = {
            "inference_time_ms": result["inference_time_ms"],
            "preprocess_time_ms": float(timings.get("preprocess_ms", 0.0)),
            "serialization_time_ms": float(timings.get("serialization_ms", 0.0)),
            "worker_total_time_ms": float(
                timings.get("worker_total_ms", result["inference_time_ms"])
            ),
            "used_vram_bytes": adapter.during["used_vram_bytes"],
            "temperature_c": adapter.during["temperature_c"],
            "power_draw_w": adapter.during["power_draw_w"],
        }
        if lease.capability == "rag.embedding":
            metrics.update(
                {
                    "gpu_uuid": adapter.during["gpu_uuid"],
                    "process_used_vram_bytes": adapter.during["process_used_vram_bytes"],
                    "free_vram_bytes": adapter.during["free_vram_bytes"],
                    "gpu_utilization_percent": adapter.during["gpu_utilization_percent"],
                }
            )
        return result, metrics

    def _health(self, lease: AgentServingJobLease) -> tuple[dict[str, Any], dict[str, Any]]:
        if lease.capability not in {"rag.embedding", "rag.reranking"}:
            slot = self.slots.get(lease.deployment_id)
            if slot is None:
                raise ProbeFailure("RESIDENCY_LOAD_FAILED", "deployment is not resident")
            result = slot.adapter.probe("ModelForge specialized capability health probe")
            return result, {
                "inference_time_ms": float(result.get("latency_ms", 0.0)),
                "worker_total_time_ms": float(result.get("latency_ms", 0.0)),
            }
        health_lease = (
            lease.model_copy(update={"input": ["ModelForge capability health probe"]})
            if lease.capability == "rag.embedding"
            else lease.model_copy(
                update={
                    "rerank_query": "ModelForge capability health probe",
                    "rerank_documents": [{"id": "health", "text": "local health document"}],
                    "top_n": 1,
                }
            )
        )
        return self._invoke(health_lease)

    def _after_unload(self, maximum_process_bytes: int) -> tuple[dict[str, Any], bool]:
        after = gpu_sample()
        deadline = time.monotonic() + 10
        while (
            after["process_used_vram_bytes"] > maximum_process_bytes + self.reclaim_tolerance_bytes
            and time.monotonic() < deadline
        ):
            time.sleep(0.5)
            after = gpu_sample()
        return (
            after,
            after["process_used_vram_bytes"]
            <= maximum_process_bytes + self.reclaim_tolerance_bytes,
        )

    def _unload(self, lease: AgentServingJobLease) -> tuple[dict[str, Any], dict[str, Any]]:
        slot = self.slots.get(lease.deployment_id)
        if slot is None:
            failed = self._failed_adapters.get(lease.deployment_id)
            if failed is not None:
                failed.stop()
                failed.unload()
                del self._failed_adapters[lease.deployment_id]
                del self._failed_leases[lease.deployment_id]
            elif lease.runtime_profile.get("adapter") == "ollama":
                from modelforge_runtime_worker.ollama_assistant import OllamaAssistantAdapter

                alias = lease.runtime_profile.get("launch_parameters", {}).get("ollama_model")
                competing_profiles = [
                    getattr(slot.adapter, "profile", {}) for slot in self.slots.values()
                ]
                competing_profiles.extend(
                    item.runtime_profile for item in self._failed_leases.values()
                )
                if alias and any(
                    profile.get("launch_parameters", {}).get("ollama_model") == alias
                    for profile in competing_profiles
                ):
                    raise ProbeFailure(
                        "RESIDENCY_CONFLICT",
                        "another deployment owns this external model residency",
                    )
                inspector = OllamaAssistantAdapter()
                inspector.inspect_support(lease.model_dump(mode="json"))
                inspector.prepare()
                inspector.cleanup_failed_probe(lease.runtime_profile)
            self._transition_state = "warm" if self.slots else "cold"
            return {"reclaimed": True, "already_cold": True}, {
                "after_unload_vram_bytes": gpu_sample()["used_vram_bytes"],
                "reclaimed_vram_bytes": 0,
            }
        self._last_deployment_id = lease.deployment_id
        self._transition_state = "unloading"
        process_peak = max(
            slot.loaded_process_vram_bytes,
            int(slot.adapter.during.get("process_used_vram_bytes", 0)),
        )
        before_unload = gpu_sample()
        resident_bytes = max(0, slot.loaded_process_vram_bytes - slot.baseline_process_vram_bytes)
        slot.adapter.stop()
        slot.adapter.unload()
        maximum_after = max(
            slot.baseline_process_vram_bytes,
            int(before_unload["process_used_vram_bytes"]) - resident_bytes,
        )
        after, reclaimed = self._after_unload(maximum_after)
        if not reclaimed:
            self._transition_state = "failed"
            raise ProbeFailure("GPU_MEMORY_NOT_RECLAIMED", "GPU memory did not return to baseline")
        reclaimed_bytes = max(0, process_peak - int(after["process_used_vram_bytes"]))
        del self.slots[lease.deployment_id]
        self._last_deployment_id = next(reversed(self.slots), None)
        self._transition_state = "warm" if self.slots else "cold"
        return {"reclaimed": True}, {
            "after_unload_vram_bytes": after["used_vram_bytes"],
            "after_unload_process_vram_bytes": after["process_used_vram_bytes"],
            "reclaimed_vram_bytes": reclaimed_bytes,
            "temperature_c": after["temperature_c"],
            "power_draw_w": after["power_draw_w"],
        }

    def execute(
        self,
        raw_lease: dict[str, Any],
        on_delta: Callable[[dict[str, Any]], None] | None = None,
    ) -> AgentServingJobComplete:
        """Run one leased job. `on_delta` receives each streamed chat delta (streaming leases)."""

        lease = AgentServingJobLease.model_validate(raw_lease)
        if lease.operation == "load":
            result, metrics = self._load(lease)
        elif lease.operation == "invoke":
            result, metrics = self._invoke(lease, on_delta)
        elif lease.operation == "health":
            result, metrics = self._health(lease)
        elif lease.operation == "drain":
            slot = self.slots.get(lease.deployment_id)
            if slot:
                slot.state = "draining"
            self._transition_state = "draining"
            result, metrics = {"drained": True}, {}
        elif lease.operation == "unload":
            result, metrics = self._unload(lease)
        else:  # pragma: no cover - Literal plus Pydantic close this boundary.
            raise ProbeFailure("RUNTIME_INCOMPATIBLE", "unknown serving operation")
        runtime_facts = (
            self.slots[lease.deployment_id].adapter.collect_runtime_facts(
                lease.model_dump(mode="json")
            )
            if lease.deployment_id in self.slots
            else {"offline_local_only": True, "trust_remote_code": False, "network_attempts": 0}
        )
        return AgentServingJobComplete(
            lease_token=lease.lease_token,
            worker_instance_id=self.worker_instance_id,
            state=self.state,
            result=result,
            metrics=metrics,
            health=self.health,
            runtime_facts=runtime_facts,
        )

    def failure(self, raw_lease: dict[str, Any], exc: ProbeFailure) -> AgentServingJobFailure:
        lease = AgentServingJobLease.model_validate(raw_lease)
        if lease.operation in {"load", "unload"}:
            self._transition_state = "failed"
        return AgentServingJobFailure(
            lease_token=lease.lease_token,
            worker_instance_id=self.worker_instance_id,
            failure_code=exc.code,
            failure_message=str(exc),
            state=self.state,
            details={"operation": lease.operation, "exception_type": type(exc).__name__},
        )
