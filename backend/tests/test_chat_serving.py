"""Every chat capability from the catalog is served non-streaming on the existing GPU path."""

from __future__ import annotations

import hashlib
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from modelforge_api.domain.dispatch_context import DispatchContext
from modelforge_api.domain.openai_chat import ChatCompletionRequest, estimated_input_tokens
from modelforge_api.domain.runtime import (
    AgentRuntimeProbeComplete,
    CompatibilityAssessmentCreate,
    ExecutionApprovalCreate,
    RuntimeEnvironmentCreate,
    RuntimeProbeCreate,
    RuntimeProfileCreate,
)
from modelforge_api.domain.serving import (
    AgentServingJobComplete,
    AgentServingJobFailure,
    AgentServingJobLease,
    CapabilityExperimentCreate,
    CapabilityPromotionCreate,
    ProductionApprovalCreate,
    ServiceClientCreate,
)
from modelforge_api.persistence.models import (
    AcceleratorTelemetryLatest,
    CapabilityEvaluationRun,
    CapabilityEvaluationSuite,
    GatewayRequest,
    ResidencyAllocation,
    ServiceClient,
    ServingGpuLease,
    ServingJob,
)
from modelforge_api.services.chat_capabilities import ChatCapability, chat_capability
from modelforge_api.services.manifest_registry import ManifestRegistry
from modelforge_api.services.serving import ChatResult, ServingError, ServingService
from modelforge_api.services.serving_signals import SERVING_JOB_FINISHED
from modelforge_api.services.transient_payloads import MemoryPayloadStore
from modelforge_api.settings import Settings
from tests.ollama_fixtures import measured_ollama_completion
from tests.test_runtime import setup_runtime
from tests.test_serving import review

pytest_plugins = ["tests.test_serving"]

GPU_TOTAL_BYTES = 17_171_480_576
BASELINE_BYTES = 1_130_168_320
VRAM_EACH = 0.6


class RecordingPayloadStore(MemoryPayloadStore):
    """Remembers the TTL each stored payload was given."""

    def __init__(self) -> None:
        super().__init__()
        self.ttls: list[tuple[dict[str, Any], int]] = []

    def put(self, payload: dict[str, Any], ttl_seconds: int) -> str:
        self.ttls.append((payload, ttl_seconds))
        return super().put(payload, ttl_seconds)


def _scaled_probe(lease_token: str, resident_bytes: int) -> AgentRuntimeProbeComplete:
    """The measured Ollama fixture, rescaled so the model holds `resident_bytes` on the GPU."""

    measured = measured_ollama_completion(lease_token)
    loaded_used = BASELINE_BYTES + resident_bytes
    samples = measured.measured_resources["samples"]
    loaded = {
        **samples["loaded"],
        "used_vram_bytes": loaded_used,
        "process_used_vram_bytes": resident_bytes,
        "resident_model_size_bytes": resident_bytes,
    }
    resources = {
        **measured.measured_resources,
        "samples": {**samples, "loaded": loaded, "probe_peak": dict(loaded)},
        "loaded_vram_bytes": loaded_used,
        "peak_vram_bytes": loaded_used,
    }
    return measured.model_copy(update={"measured_resources": resources})


DEFAULT_REPLY: dict[str, Any] = {
    "output_type": "chat_completion",
    "content": "Klaar.",
    "tool_calls": [],
    "finish_reason": "stop",
    "usage": {"input_tokens": 15, "output_tokens": 3},
}


class ChatInlineService(ServingService):
    """Runs the runtime worker's side inline: load, unload and a chat invoke."""

    reply: dict[str, Any]
    worker_failure: str | None = None
    worker_failure_message = "local Ollama request failed"
    worker_crash = False
    drop_payload = False
    # "queued": the gateway deadline passes before the worker claims the invoke job;
    # "claimed": it passes while the worker generates.
    worker_hang: str | None = None
    # The request's GPU lease expires (reconcile runs) while the worker generates.
    expire_lease_mid_request = False
    seen_payloads: list[dict[str, Any]]

    def _wait_job(self, job_id: uuid.UUID, deadline: float):
        job = self.repo.job(job_id)
        node = self.repo.node(job.compute_node_id)
        if job.operation == "invoke" and self.worker_hang == "queued":
            raise ServingError(504, "REQUEST_TIMEOUT", "serving worker response timed out")
        lease = self.claim_next(node)
        assert lease is not None and lease.job_id == job_id
        envelope = self.repo.envelope(lease.deployment_id)
        state = "warm"
        if lease.operation == "load":
            result: dict[str, Any] = {}
            metrics: dict[str, Any] = {
                "load_time_ms": 200,
                "baseline_vram_bytes": BASELINE_BYTES,
                "loaded_vram_bytes": BASELINE_BYTES + envelope.resident_vram_bytes,
            }
        elif lease.operation == "unload":
            state = "cold"
            result = {"reclaimed": True}
            metrics = {
                "after_unload_vram_bytes": BASELINE_BYTES,
                "reclaimed_vram_bytes": envelope.resident_vram_bytes,
            }
        else:
            payload = lease.modality_payload
            assert payload is not None and payload["kind"] == "chat"
            self.seen_payloads.append({"capability": lease.capability, **payload})
            if self.worker_crash:
                raise RuntimeError("worker fake crashed")
            if self.worker_hang == "claimed":
                raise ServingError(504, "REQUEST_TIMEOUT", "serving worker response timed out")
            if self.expire_lease_mid_request:
                gpu_lease = self.session.scalars(select(ServingGpuLease)).all()[-1]
                gpu_lease.expires_at = datetime.now(UTC) - timedelta(seconds=1)
                self.session.commit()
                self._expire_leases()
                self.session.commit()
            if self.drop_payload:
                # The transient store expired the request payload while the model generated.
                self.payload_store.delete(self.repo.job(job.id).payload_reference)
            if self.worker_failure:
                self.fail_job(
                    job.id,
                    node,
                    AgentServingJobFailure(
                        lease_token=lease.lease_token,
                        worker_instance_id="chat-inline",
                        failure_code=self.worker_failure,
                        failure_message=self.worker_failure_message,
                        state="failed",
                    ),
                )
                return super()._wait_job(job_id, deadline)
            result = dict(self.reply)
            metrics = {"inference_time_ms": 20}
        self.complete_job(
            job.id,
            node,
            AgentServingJobComplete(
                lease_token=lease.lease_token,
                worker_instance_id="chat-inline",
                state=state,
                result=result,
                metrics=metrics,
                health={
                    "process": "healthy",
                    "runtime": "healthy",
                    "model": "healthy",
                    "capability": "healthy",
                },
                runtime_facts={"offline_local_only": True},
            ),
        )
        completed = self.repo.job(job.id)
        return completed, (
            self.payload_store.get(completed.result_reference)
            if completed.result_reference
            else {}
        )


class ChatLab:
    def __init__(self, session: Session) -> None:
        runtime, artifact_set, node, _artifacts = setup_runtime(session, weights_format="gguf")
        node.production_eligible = True
        node.agent_capabilities = [
            *node.agent_capabilities,
            "deployment.load.v1",
            "deployment.invoke.v1",
            "deployment.health.v1",
            "deployment.drain.v1",
            "deployment.unload.v1",
        ]
        session.commit()
        environment = runtime.create_environment(
            RuntimeEnvironmentCreate(
                name="Ollama fixture",
                adapter="ollama",
                runtime_version="0.13.0",
                image_repository="modelforge-runtime-worker",
                image_digest="sha256:" + "a" * 64,
                python_version="3.12",
                supported_formats=["gguf", "json"],
                supported_modalities=["text_generation"],
            )
        )
        self.execution_approval = runtime.approve(
            artifact_set.id,
            ExecutionApprovalCreate(
                reason="Exact fixture artifact approved for bounded LAB chat test",
                approved_by="test-operator",
            ),
        )
        # One owner per resident Ollama alias: a second capability on the same model gets its own
        # labelled alias and therefore its own profile, probe and candidate.
        self.runtime = runtime
        self.node = node
        self.environment_id = environment.id
        self.artifact_set_id = artifact_set.id
        self.candidates: dict[str, Any] = {}
        self.candidate = self._candidate("")
        accelerator = runtime.repo.accelerators(node.id)[0]
        session.add(
            AcceleratorTelemetryLatest(
                accelerator_id=accelerator.id,
                used_vram_bytes=BASELINE_BYTES,
                free_vram_bytes=GPU_TOTAL_BYTES - BASELINE_BYTES,
                observed_at=datetime.now(UTC),
                availability={},
            )
        )
        session.commit()
        self.session = session
        self.service = ChatInlineService(
            session,
            Settings(
                _env_file=None,
                database_url="sqlite+pysqlite:///:memory:",
                runtime_artifact_root="/models",
                gateway_request_timeout_seconds=5,
                gateway_queue_timeout_seconds=2,
            ),
            ManifestRegistry(),
            RecordingPayloadStore(),
        )
        self.service.seen_payloads = []
        self.service.reply = dict(DEFAULT_REPLY)
        created = self.service.create_client(
            ServiceClientCreate(
                name="chat-fixture",
                allowed_capabilities=["assistant.general@2", "assistant.fast@1"],
            )
        )
        self.client: ServiceClient = self.service.authenticate(
            "Bearer " + created.credential, "assistant.general@2"
        )
        self.client.integration_environment = "production"
        session.commit()
        self.general = self.capability("assistant.general@2")
        self.fast = self.capability("assistant.fast@1")
        self._experiments: dict[str, uuid.UUID] = {}
        self._evaluations: dict[tuple[str, int], CapabilityEvaluationRun] = {}
        self._promotions = 0

    def _probed_candidate(
        self, runtime: Any, environment_id: uuid.UUID, artifact_set_id: uuid.UUID, node: Any,
        label: str,
    ) -> Any:
        profile = runtime.create_profile(
            RuntimeProfileCreate(
                name="Text fixture " + (label or "default"),
                runtime_environment_id=environment_id,
                artifact_set_id=artifact_set_id,
                modality="text_generation",
                max_sequence_length=4096,
                launch_parameters={
                    "ollama_model": "modelforge-" + "6" * 64 + (f"-{label}" if label else "")
                    + ":approved",
                    "ollama_manifest_digest": "6" * 64,
                },
            )
        )
        assessment = runtime.assess(
            CompatibilityAssessmentCreate(runtime_profile_id=profile.id, compute_node_id=node.id)
        )
        probe = runtime.create_probe(
            RuntimeProbeCreate(
                compatibility_assessment_id=assessment.id,
                execution_approval_id=self.execution_approval.id,
            )
        )
        lease = runtime.claim_next(node)
        runtime.complete(
            probe.id, node, _scaled_probe(lease.lease_token, int(GPU_TOTAL_BYTES * VRAM_EACH))
        )
        return next(item for item in runtime.candidates() if item.runtime_profile_id == profile.id)

    def _candidate(self, label: str) -> Any:
        if label not in self.candidates:
            self.candidates[label] = self._probed_candidate(
                self.runtime, self.environment_id, self.artifact_set_id, self.node, label
            )
        return self.candidates[label]

    def candidate_for(self, capability: ChatCapability) -> Any:
        """general keeps the plain digest alias; every other capability its own labelled alias."""

        label = "" if capability.key == "assistant.general" else capability.key.split(".", 1)[1]
        return self._candidate(label)

    def capability(self, qualified: str) -> ChatCapability:
        capability = chat_capability(self.service.manifests, qualified)
        assert capability is not None
        return capability

    def experiment(self, capability: ChatCapability) -> uuid.UUID:
        if capability.qualified not in self._experiments:
            lab = self.service.create_experiment(
                self.candidate_for(capability).id,
                CapabilityExperimentCreate(
                    route_key=capability.key.replace(".", "-") + "-lab",
                    execution_approval_id=self.execution_approval.id,
                    capability=capability.key,
                    purpose="Bounded text-only chat qualification with no execution authority",
                ),
            )
            assert lab.contract_version == capability.version
            self._experiments[capability.qualified] = lab.deployment.id
        return self._experiments[capability.qualified]

    def evaluation(self, capability: ChatCapability, cases: int) -> CapabilityEvaluationRun:
        cached = self._evaluations.get((capability.qualified, cases))
        if cached is not None:
            return cached
        lab_deployment_id = self.experiment(capability)
        probe = self.service.repo.probe(self.candidate_for(capability).runtime_probe_id)
        keys = [f"case-{index}" for index in range(cases)]
        now = datetime.now(UTC)
        suite = CapabilityEvaluationSuite(
            capability_contract_id=self.service.ensure_contract(
                capability.key, capability.version
            ).id,
            key=f"{capability.key}-chat-{cases}",
            evaluation_type="llm",
            revision="v1",
            dataset_revision="v1",
            definition_digest=hashlib.sha256(
                f"suite-{capability.qualified}-{cases}".encode()
            ).hexdigest(),
            metric_definitions={
                "task_success": {"direction": "higher_is_better"},
                "latency_ms": {"direction": "lower_is_better"},
            },
            case_definitions=[{"key": key} for key in keys],
            thresholds={"task_success": 1, "latency_ms": 30000},
        )
        self.session.add(suite)
        self.session.flush()
        run = CapabilityEvaluationRun(
            suite_id=suite.id,
            capability_deployment_id=lab_deployment_id,
            status="completed",
            metric_values={"task_success": 1, "latency_ms": 20},
            case_results=[{"case_key": key, "status": "passed"} for key in keys],
            resource_metrics={"peak_vram_bytes": int(GPU_TOTAL_BYTES * VRAM_EACH)},
            environment_fingerprint=probe.environment_fingerprint,
            evidence_digest=hashlib.sha256(f"{capability.qualified}-{cases}".encode()).hexdigest(),
            evidence={},
            started_at=now,
            completed_at=now,
        )
        self.session.add(run)
        self.session.commit()
        self._evaluations[(capability.qualified, cases)] = run
        return run

    def approve(self, qualified: str = "assistant.general@2", *, evaluation_cases: int = 3):
        capability = self.capability(qualified)
        run = self.evaluation(capability, evaluation_cases)
        return self.service.approve_production(
            self.candidate_for(capability).id,
            ProductionApprovalCreate(
                capability=capability.key,
                contract_version=capability.version,
                approved_by="test-security-operator",
                reason="Exact chat model runtime and three-case qualification reviewed",
                supply_chain_review=review().model_copy(update={"safetensors_only": False}),
                deployment_config={"evaluation_run_id": str(run.id)},
            ),
        )

    def promote(self, qualified: str = "assistant.general@2"):
        approval = self.approve(qualified)
        self._promotions += 1
        return self.service.promote(
            self.candidate_for(self.capability(qualified)).id,
            CapabilityPromotionCreate(
                production_approval_id=approval.id,
                keep_warm_seconds=300 + self._promotions,
            ),
        )

    def promote_both(self, first: str, second: str, *, vram_each: float) -> None:
        for qualified in (first, second):
            deployed = self.promote(qualified)
            envelope = deployed.resource_envelope
            assert envelope.resident_vram_bytes / GPU_TOTAL_BYTES == pytest.approx(vram_each)

    def invoke(self, qualified: str) -> ChatResult:
        capability = self.capability(qualified)
        return self.service.invoke_chat(request(qualified), self.client, capability)


def request(qualified: str, **fields: Any) -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(
        {"model": qualified, "messages": [{"role": "user", "content": "Hoi"}], **fields}
    )


@pytest.fixture
def chat_lab(session: Session) -> ChatLab:
    return ChatLab(session)


def _lease(chat_lab: ChatLab, request_id: uuid.UUID) -> ServingGpuLease:
    lease = chat_lab.session.scalar(
        select(ServingGpuLease).where(ServingGpuLease.request_id == request_id)
    )
    assert lease is not None
    return lease


def test_general_v2_full_path_answers(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    result = chat_lab.service.invoke_chat(
        request("assistant.general@2"), chat_lab.client, chat_lab.general
    )
    assert result.content == "Klaar." and result.finish_reason == "stop" and result.identity["deployment_id"]
    assert result.identity["deployment_id"] == str(deployed.id)
    assert result.tool_calls == [] and result.usage.output_tokens == 3
    record = chat_lab.session.scalar(
        select(GatewayRequest).where(GatewayRequest.request_id == result.request_id)
    )
    assert record is not None and record.status == "completed"
    assert (record.capability_key, record.capability_version) == ("assistant.general", 2)
    assert "Klaar." not in str(record.decision_evidence)
    assert _lease(chat_lab, result.request_id).state == "released"
    assert chat_lab.service.repo.residency(deployed.id).active_requests == 0


def test_worker_receives_the_chat_payload_with_an_effective_token_limit(chat_lab: ChatLab) -> None:
    chat_lab.promote()
    chat_lab.service.invoke_chat(
        request("assistant.general@2", temperature=0.2, stop=["\n\n"]),
        chat_lab.client,
        chat_lab.general,
    )
    payload = chat_lab.service.seen_payloads[-1]
    assert payload == {
        "capability": "assistant.general",
        "kind": "chat",
        "messages": [{"role": "user", "content": "Hoi"}],
        "tools": None,
        "tool_choice": None,
        "response_format": None,
        "temperature": 0.2,
        "top_p": None,
        "max_tokens": 1024,
        "stop": ["\n\n"],
        "stream": False,
    }


def test_default_max_tokens_is_the_contract_default_not_the_maximum(chat_lab: ChatLab) -> None:
    """An omitted max_tokens leaves input budget: the contracts' default 1024, not maximum 4096."""
    from modelforge_api.services.serving import DEFAULT_CHAT_MAX_TOKENS

    chat_lab.promote()
    assert DEFAULT_CHAT_MAX_TOKENS == 1024 < chat_lab.general.max_output_tokens
    chat_lab.service.invoke_chat(request("assistant.general@2"), chat_lab.client, chat_lab.general)
    assert chat_lab.service.seen_payloads[-1]["max_tokens"] == DEFAULT_CHAT_MAX_TOKENS
    chat_lab.service.invoke_chat(
        request("assistant.general@2", max_tokens=3000), chat_lab.client, chat_lab.general
    )
    assert chat_lab.service.seen_payloads[-1]["max_tokens"] == 3000


def test_tool_calls_come_back_in_openai_form(chat_lab: ChatLab) -> None:
    chat_lab.promote()
    call = {"id": "call_1", "type": "function",
            "function": {"name": "lookup", "arguments": "{\"q\": \"x\"}"}}
    chat_lab.service.reply = {**DEFAULT_REPLY, "content": None,
                              "tool_calls": [call], "finish_reason": "tool_calls"}
    tools = [{"type": "function", "function": {"name": "lookup", "parameters": {}}}]
    result = chat_lab.service.invoke_chat(
        request("assistant.general@2", tools=tools), chat_lab.client, chat_lab.general
    )
    assert result.content is None and result.finish_reason == "tool_calls"
    assert result.tool_calls == [call]
    assert chat_lab.service.seen_payloads[-1]["tools"] == tools


@pytest.mark.parametrize(
    "reply",
    [
        {"output_type": "assistant_text"},
        {"usage": {"input_tokens": 1, "output_tokens": 5000}},
        {"finish_reason": "content_filter"},
        {"content": None, "tool_calls": []},
        {"tool_calls": [{"id": "call_1", "type": "function",
                         "function": {"name": "lookup", "arguments": {"q": "x"}}}]},
    ],
    ids=["wrong-type", "over-token-limit", "bad-finish", "empty", "object-arguments"],
)
def test_invalid_worker_output_fails_and_releases_the_gpu(
    chat_lab: ChatLab, reply: dict[str, Any]
) -> None:
    deployed = chat_lab.promote()
    chat_lab.service.reply = {**DEFAULT_REPLY, **reply}
    with pytest.raises(ServingError) as raised:
        chat_lab.invoke("assistant.general@2")
    assert raised.value.code == "INVALID_OUTPUT"
    lease = chat_lab.session.scalars(select(ServingGpuLease)).all()[-1]
    assert lease.state == "failed"
    assert chat_lab.service.repo.residency(deployed.id).active_requests == 0


def test_worker_failure_releases_lease_and_residency_counter(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    chat_lab.service.worker_failure = "RUNTIME_UNAVAILABLE"
    with pytest.raises(ServingError) as raised:
        chat_lab.invoke("assistant.general@2")
    assert raised.value.code == "RUNTIME_UNAVAILABLE"
    lease = chat_lab.session.scalars(select(ServingGpuLease)).all()[-1]
    assert lease.state == "failed" and lease.released_at is not None
    assert chat_lab.service.repo.residency(deployed.id).active_requests == 0


@pytest.mark.parametrize("code", ["INPUT_TOO_LONG", "INVALID_INPUT", "MODEL_OUTPUT_REJECTED"])
def test_client_input_failure_leaves_the_deployment_servable(chat_lab: ChatLab, code: str) -> None:
    """One caller's oversized or invalid request fails only that request, not the capability."""

    deployed = chat_lab.promote()
    chat_lab.service.worker_failure = code
    with pytest.raises(ServingError) as raised:
        chat_lab.invoke("assistant.general@2")
    assert raised.value.code == code
    residency = chat_lab.service.repo.residency(deployed.id)
    assert residency.state == "warm" and residency.failure_code is None
    chat_lab.service.worker_failure = None
    result = chat_lab.invoke("assistant.general@2")
    assert result.content == "Klaar." and result.finish_reason == "stop"


def test_rejected_model_output_is_a_502_and_the_deployment_stays_servable(
    chat_lab: ChatLab,
) -> None:
    deployed = chat_lab.promote()
    chat_lab.service.worker_failure = "MODEL_OUTPUT_REJECTED"
    with pytest.raises(ServingError) as raised:
        chat_lab.invoke("assistant.general@2")
    assert (raised.value.status_code, raised.value.code) == (502, "MODEL_OUTPUT_REJECTED")
    assert chat_lab.service.repo.residency(deployed.id).state == "warm"
    chat_lab.service.worker_failure = None
    assert chat_lab.invoke("assistant.general@2").content == "Klaar."


@pytest.mark.parametrize("code", ["RUNTIME_UNAVAILABLE", "INVALID_OUTPUT"])
def test_runtime_failure_still_marks_the_chat_residency_failed(
    chat_lab: ChatLab, code: str
) -> None:
    deployed = chat_lab.promote()
    chat_lab.service.worker_failure = code
    with pytest.raises(ServingError):
        chat_lab.invoke("assistant.general@2")
    residency = chat_lab.service.repo.residency(deployed.id)
    assert residency.state == "failed" and residency.failure_code == code
    chat_lab.service.worker_failure = None
    with pytest.raises(ServingError) as raised:
        chat_lab.invoke("assistant.general@2")
    assert raised.value.code == "CAPABILITY_UNAVAILABLE"


def test_unexpected_error_still_releases_lease_and_residency_counter(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    chat_lab.service.worker_crash = True
    with pytest.raises(RuntimeError):
        chat_lab.invoke("assistant.general@2")
    lease = chat_lab.session.scalars(select(ServingGpuLease)).all()[-1]
    assert lease.state == "failed" and lease.released_at is not None
    record = chat_lab.session.scalars(select(GatewayRequest)).all()[-1]
    assert record.status == "failed"
    assert chat_lab.service.repo.residency(deployed.id).active_requests == 0


def test_approval_requires_three_passing_cases(chat_lab: ChatLab) -> None:
    with pytest.raises(ServingError) as raised:
        chat_lab.approve(evaluation_cases=2)
    assert raised.value.code == "ASSISTANT_EVALUATION_REQUIRED"


def test_second_stable_deployment_is_refused(chat_lab: ChatLab) -> None:
    chat_lab.promote()
    with pytest.raises(ServingError) as raised:
        chat_lab.promote()
    assert raised.value.code == "STABLE_DEPLOYMENT_EXISTS"


def test_two_capabilities_share_the_gpu_by_eviction(chat_lab: ChatLab) -> None:
    chat_lab.promote_both("assistant.general@2", "assistant.fast@1", vram_each=0.6)
    assert chat_lab.invoke("assistant.general@2").finish_reason == "stop"
    assert chat_lab.invoke("assistant.fast@1").finish_reason == "stop"  # second evicts the first, no 5xx
    general = chat_lab.service._chat_deployment(chat_lab.client, chat_lab.general)[0]
    fast = chat_lab.service._chat_deployment(chat_lab.client, chat_lab.fast)[0]
    assert chat_lab.service.repo.residency(general.id).state == "cold"
    assert chat_lab.service.repo.residency(fast.id).state == "warm"
    assert [payload["capability"] for payload in chat_lab.service.seen_payloads] == [
        "assistant.general",
        "assistant.fast",
    ]


def test_a_second_capability_on_a_served_alias_is_refused(chat_lab: ChatLab) -> None:
    chat_lab.promote("assistant.general@2")
    with pytest.raises(ServingError) as raised:
        chat_lab.service.create_experiment(
            chat_lab.candidate.id,
            CapabilityExperimentCreate(
                route_key="assistant-fast-shared-alias",
                execution_approval_id=chat_lab.execution_approval.id,
                capability="assistant.fast",
                purpose="Second capability on the alias general already serves",
            ),
        )
    assert raised.value.code == "OLLAMA_ALIAS_SHARED"


def test_an_alias_an_active_experiment_serves_is_refused_for_another_capability(chat_lab: ChatLab) -> None:
    chat_lab.experiment(chat_lab.general)
    capability = chat_lab.fast
    with pytest.raises(ServingError) as raised:
        chat_lab.service.create_experiment(
            chat_lab.candidate.id,
            CapabilityExperimentCreate(
                route_key="assistant-fast-on-general-alias",
                execution_approval_id=chat_lab.execution_approval.id,
                capability=capability.key,
                purpose="Second capability on the alias an active experiment serves",
            ),
        )
    assert raised.value.code == "OLLAMA_ALIAS_SHARED"


def test_a_deactivated_experiment_no_longer_holds_its_alias(chat_lab: ChatLab) -> None:
    general_lab = chat_lab.service.create_experiment(
        chat_lab.candidate.id,
        CapabilityExperimentCreate(
            route_key="assistant-general-short-lab",
            execution_approval_id=chat_lab.execution_approval.id,
            capability="assistant.general",
            purpose="Short experiment that is deactivated again",
        ),
    )
    chat_lab.service.deactivate_experiment(general_lab.id)
    fast_lab = chat_lab.service.create_experiment(
        chat_lab.candidate.id,
        CapabilityExperimentCreate(
            route_key="assistant-fast-after-general",
            execution_approval_id=chat_lab.execution_approval.id,
            capability="assistant.fast",
            purpose="Alias is free once the other experiment is inactive",
        ),
    )
    assert fast_lab.capability == "assistant.fast"


@pytest.mark.parametrize(
    ("suffix", "accepted"),
    [
        ("-fast:approved", True),
        ("-general2:approved", True),
        ("-Fast:approved", False),
        ("-1fast:approved", False),
        ("-fast:latest", False),
        ("-" + "f" * 25 + ":approved", False),
    ],
)
def test_profile_alias_may_carry_a_lowercase_label(
    chat_lab: ChatLab, suffix: str, accepted: bool
) -> None:
    create = RuntimeProfileCreate(
        name="Label " + suffix,
        runtime_environment_id=chat_lab.environment_id,
        artifact_set_id=chat_lab.artifact_set_id,
        modality="text_generation",
        max_sequence_length=4096,
        launch_parameters={
            "ollama_model": "modelforge-" + "6" * 64 + suffix,
            "ollama_manifest_digest": "6" * 64,
        },
    )
    if accepted:
        assert chat_lab.runtime.create_profile(create).launch_parameters["ollama_model"].endswith(suffix)
    else:
        with pytest.raises(Exception, match="digest-derived"):
            chat_lab.runtime.create_profile(create)


def test_chat_uses_the_chat_deadline(chat_lab: ChatLab) -> None:
    assert chat_lab.service.request_deadline_seconds("assistant.general@2") == 420
    assert chat_lab.service.request_deadline_seconds("assistant.ops@1") == 5
    assert chat_lab.service.request_deadline_seconds("rag.embedding@1") == 5


def test_lab_client_reaches_the_capability_experiment(chat_lab: ChatLab) -> None:
    lab_deployment_id = chat_lab.experiment(chat_lab.fast)
    chat_lab.client.integration_environment = "lab"
    chat_lab.session.commit()
    result = chat_lab.invoke("assistant.fast@1")
    assert result.identity["deployment_id"] == str(lab_deployment_id)


def test_ops_is_not_reachable_as_an_openai_chat_capability(chat_lab: ChatLab) -> None:
    ops = ChatCapability("assistant.ops", 1, False, False, 1024, None)
    with pytest.raises(ServingError) as raised:
        chat_lab.service.invoke_chat(request("assistant.ops@1"), chat_lab.client, ops)
    assert raised.value.code == "CAPABILITY_NOT_FOUND"


def test_serving_capability_fields_accept_chat_keys_only() -> None:
    accepted = ProductionApprovalCreate(
        capability="assistant.general",
        contract_version=2,
        approved_by="operator",
        reason="Exact chat model runtime reviewed",
        supply_chain_review=review().model_copy(update={"safetensors_only": False}),
    )
    assert accepted.capability == "assistant.general"
    for capability in ("assistant.unknown", "document.ocr", "made.up"):
        with pytest.raises(ValidationError):
            ProductionApprovalCreate(
                capability=capability,
                approved_by="operator",
                reason="Exact chat model runtime reviewed",
                supply_chain_review=review(),
            )
    with pytest.raises(ValidationError):
        ProductionApprovalCreate(
            capability="assistant.general",
            contract_version=0,
            approved_by="operator",
            reason="Exact chat model runtime reviewed",
            supply_chain_review=review(),
        )
    assert CapabilityExperimentCreate(
        route_key="code-lab",
        execution_approval_id=uuid.uuid4(),
        capability="assistant.code",
        purpose="Bounded text-only chat qualification",
    ).capability == "assistant.code"
    assert CapabilityExperimentCreate(
        route_key="vision-lab",
        execution_approval_id=uuid.uuid4(),
        capability="assistant.vision",
        purpose="Bounded screenshot qualification",
    ).capability == "assistant.vision"
    lease = {
        "job_id": str(uuid.uuid4()),
        "lease_token": "t" * 32,
        "lease_expires_at": datetime.now(UTC).isoformat(),
        "operation": "invoke",
        "deployment_id": str(uuid.uuid4()),
        "artifact_set_id": str(uuid.uuid4()),
        "revision_sha": "a" * 40,
        "artifact_root": "/models",
        "artifact_relative_path": "fixture",
        "expected_manifest": {},
        "runtime_profile": {},
        "runtime_environment": {},
        "modality_payload": {"kind": "chat"},
    }
    assert AgentServingJobLease.model_validate(
        {**lease, "capability": "assistant.general"}
    ).capability == "assistant.general"
    with pytest.raises(ValidationError):
        AgentServingJobLease.model_validate({**lease, "capability": "made.up"})


def _claimed_lease_seconds(
    service: ServingService, deployment_id: uuid.UUID, operation: str = "unload"
) -> float:
    deployment = service.repo.deployment(deployment_id)
    node = service.repo.node(deployment.compute_node_id)
    job = service._enqueue_job(deployment, operation, key_suffix=f"lease-{uuid.uuid4()}")
    claimed_at = datetime.now(UTC)
    lease = service.claim_next(node)
    assert lease is not None and lease.job_id == job.id
    expires = lease.lease_expires_at
    expires = expires if expires.tzinfo else expires.replace(tzinfo=UTC)
    return (expires - claimed_at).total_seconds()


def test_chat_job_lease_outlives_the_chat_deadline(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    settings = chat_lab.service.settings
    assert settings.serving_job_lease_seconds < settings.gateway_chat_request_timeout_seconds
    seconds = _claimed_lease_seconds(chat_lab.service, deployed.id)
    assert seconds >= chat_lab.service.request_deadline_seconds("assistant.general@2")
    assert seconds == pytest.approx(
        settings.gateway_chat_request_timeout_seconds + settings.gateway_queue_timeout_seconds,
        abs=2,
    )


def test_ops_job_lease_is_unchanged(session: Session) -> None:
    from tests.test_assistant_serving import assistant_lab

    service, _candidate, lab, _client, _created = assistant_lab(session)
    seconds = _claimed_lease_seconds(service, lab.deployment.id)
    assert seconds == pytest.approx(service.settings.serving_job_lease_seconds, abs=2)


def _request_payload_ttls(store: RecordingPayloadStore) -> list[int]:
    return [ttl for payload, ttl in store.ttls if "messages" in payload]


def test_chat_payload_outlives_the_chat_job_lease(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    chat_lab.invoke("assistant.general@2")
    settings = chat_lab.service.settings
    deployment = chat_lab.service.repo.deployment(deployed.id)
    assert settings.serving_payload_ttl_seconds < settings.gateway_chat_request_timeout_seconds
    (ttl,) = _request_payload_ttls(chat_lab.service.payload_store)
    assert ttl >= chat_lab.service._job_lease_seconds(deployment)
    assert ttl > chat_lab.service.request_deadline_seconds("assistant.general@2")


def test_ops_payload_ttl_is_unchanged(session: Session) -> None:
    from modelforge_api.domain.serving import AssistantInvokeRequest, CapabilityPromotionCreate
    from tests.test_assistant_serving import approval, assistant_lab, evaluation

    service, candidate, lab, client, _created = assistant_lab(session)
    store = RecordingPayloadStore()
    service.payload_store = store
    run = evaluation(session, service, candidate, lab)
    approved = service.approve_production(candidate.id, approval(run.id))
    service.promote(candidate.id, CapabilityPromotionCreate(production_approval_id=approved.id))
    client.integration_environment = "production"
    session.commit()
    service.invoke_assistant(
        AssistantInvokeRequest(messages=[{"role": "user", "content": "Wat nu?"}], max_output_tokens=64),
        client,
    )
    assert _request_payload_ttls(store) == [service.settings.serving_payload_ttl_seconds]


def test_expired_chat_payload_fails_as_expiry_not_as_invalid_output(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    chat_lab.service.drop_payload = True
    with pytest.raises(ServingError) as raised:
        chat_lab.invoke("assistant.general@2")
    assert raised.value.code == "REQUEST_PAYLOAD_EXPIRED"
    job = chat_lab.session.scalars(
        select(ServingJob).where(ServingJob.operation == "invoke")
    ).all()[-1]
    assert job.status == "failed" and job.failure_code == "REQUEST_PAYLOAD_EXPIRED"
    assert job.lease_token_hash is None
    record = chat_lab.session.scalars(select(GatewayRequest)).all()[-1]
    assert record.status == "failed" and record.failure_code == "REQUEST_PAYLOAD_EXPIRED"
    lease = chat_lab.session.scalars(select(ServingGpuLease)).all()[-1]
    assert lease.state == "failed"
    residency = chat_lab.service.repo.residency(deployed.id)
    assert residency.active_requests == 0 and residency.state == "warm"


# --- context budget before GPU work ------------------------------------------------------------

# Profile context 4096 - default max_tokens 1024 - margin 512 = 2560 tokens = 5120 UTF-8 bytes.
FITTING_BYTES = 5120


def _sized(size: int, **fields: Any) -> ChatCompletionRequest:
    return request(
        "assistant.general@2", messages=[{"role": "user", "content": "a" * size}], **fields
    )


def test_input_at_the_context_budget_is_served(chat_lab: ChatLab) -> None:
    chat_lab.promote()
    result = chat_lab.service.invoke_chat(_sized(FITTING_BYTES), chat_lab.client, chat_lab.general)
    assert result.content == "Klaar."


@pytest.mark.parametrize("stream", [False, True])
def test_input_over_the_context_budget_is_413_before_any_gpu_work(
    chat_lab: ChatLab, stream: bool
) -> None:
    chat_lab.promote()
    oversized = _sized(FITTING_BYTES + 1, stream=stream)
    with pytest.raises(ServingError) as raised:
        if stream:
            next(chat_lab.service.stream_chat(oversized, chat_lab.client, chat_lab.general))
        else:
            chat_lab.service.invoke_chat(oversized, chat_lab.client, chat_lab.general)
    assert (raised.value.status_code, raised.value.code) == (413, "INPUT_TOO_LONG")
    assert chat_lab.session.scalars(select(GatewayRequest)).all() == []
    assert chat_lab.session.scalars(select(ServingGpuLease)).all() == []
    assert chat_lab.service.seen_payloads == []


def test_explicit_max_tokens_counts_against_the_context_budget(chat_lab: ChatLab) -> None:
    chat_lab.promote()
    # 2048 output tokens leave 4096 - 2048 - 512 = 1536 input tokens = 3072 bytes.
    with pytest.raises(ServingError) as raised:
        chat_lab.service.invoke_chat(
            _sized(3073, max_tokens=2048), chat_lab.client, chat_lab.general
        )
    assert raised.value.code == "INPUT_TOO_LONG"
    result = chat_lab.service.invoke_chat(
        _sized(3072, max_tokens=2048), chat_lab.client, chat_lab.general
    )
    assert result.content == "Klaar."


# The same vector is pinned in runtime-worker/tests/test_ollama_chat.py: both sides estimate alike.
ESTIMATE_MESSAGES: list[dict[str, Any]] = [
    {"role": "system", "content": "Je bent kort."},
    {"role": "user", "content": "Hoe gaat het met café Ünïcode?"},
    {
        "role": "assistant",
        "tool_calls": [
            {
                "id": "call_ab12cd34_0",
                "type": "function",
                "function": {"name": "check_status", "arguments": '{"service":"web"}'},
            }
        ],
    },
    {"role": "tool", "tool_call_id": "call_ab12cd34_0", "content": '{"status":"up"}'},
]
ESTIMATE_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "check_status",
            "description": "Status van één dienst",
            "parameters": {"type": "object", "properties": {"service": {"type": "string"}}},
        },
    }
]
ESTIMATE_TOKENS = 128


def test_context_estimate_matches_the_worker_formula() -> None:
    assert estimated_input_tokens(ESTIMATE_MESSAGES, ESTIMATE_TOOLS) == ESTIMATE_TOKENS
    assert estimated_input_tokens(ESTIMATE_MESSAGES, None) == 39


# --- residency counter after a lease expiry ----------------------------------------------------


def _admit(chat_lab: ChatLab, deployment_id: uuid.UUID) -> tuple[GatewayRequest, ServingGpuLease]:
    service = chat_lab.service
    deployment = service.repo.deployment(deployment_id)
    assert deployment is not None
    context = DispatchContext.for_service_client(
        chat_lab.client.id, chat_lab.client.name, chat_lab.client.workload_priority
    )
    record, _request_id, _count = service._open_gateway_request(
        "assistant.general", {"kind": "chat"}, context, deployment, "stable"
    )
    lease = service._acquire_request_lease(deployment, record, context)
    return record, lease


def _counter(chat_lab: ChatLab, deployment_id: uuid.UUID) -> int:
    chat_lab.session.expire_all()
    residency = chat_lab.service.repo.residency(deployment_id)
    assert residency is not None
    return residency.active_requests


def _hold_one_other_request(chat_lab: ChatLab, deployment_id: uuid.UUID) -> None:
    """Another admitted request holds the counter, so a double decrement would show."""

    residency = chat_lab.service.repo.residency(deployment_id)
    assert residency is not None
    residency.active_requests += 1
    chat_lab.session.commit()


def test_lease_expiry_after_an_api_restart_lowers_the_counter_once(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    _hold_one_other_request(chat_lab, deployed.id)
    before = _counter(chat_lab, deployed.id)
    assert before == 1
    record, lease = _admit(chat_lab, deployed.id)
    assert _counter(chat_lab, deployed.id) == before + 1
    # The API restarts: nobody completes or fails the request; its lease runs out.
    lease.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    chat_lab.session.commit()
    chat_lab.service.reconcile()
    assert _counter(chat_lab, deployed.id) == before
    chat_lab.session.expire_all()
    assert chat_lab.session.get(ServingGpuLease, lease.id).state == "expired"
    assert chat_lab.session.get(GatewayRequest, record.id).status == "failed"
    chat_lab.service.reconcile()
    assert _counter(chat_lab, deployed.id) == before


def test_concurrent_lease_reapers_lower_the_counter_once(
    chat_lab: ChatLab, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two reapers select the same expired lease; only the one that claims it may decrement."""

    deployed = chat_lab.promote()
    _hold_one_other_request(chat_lab, deployed.id)
    before = _counter(chat_lab, deployed.id)
    _record, lease = _admit(chat_lab, deployed.id)
    lease.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    chat_lab.session.commit()

    repo = chat_lab.service.repo
    original = repo.expired_leases

    def raced(now: datetime) -> list[ServingGpuLease]:
        selected = original(now)
        # The other reaper commits first: it expires the lease and lowers the counter, behind
        # the back of the objects this reaper already loaded.
        chat_lab.session.execute(
            update(ServingGpuLease)
            .where(ServingGpuLease.id == lease.id)
            .values(state="expired", failure_code="LEASE_TIMEOUT")
            .execution_options(synchronize_session=False)
        )
        chat_lab.session.execute(
            update(ResidencyAllocation)
            .where(ResidencyAllocation.capability_deployment_id == deployed.id)
            .values(active_requests=ResidencyAllocation.active_requests - 1)
            .execution_options(synchronize_session=False)
        )
        return selected

    monkeypatch.setattr(repo, "expired_leases", raced)
    chat_lab.service._expire_leases()
    chat_lab.session.commit()
    monkeypatch.setattr(repo, "expired_leases", original)
    assert _counter(chat_lab, deployed.id) == before


def test_completion_after_lease_expiry_does_not_lower_the_counter_twice(
    chat_lab: ChatLab,
) -> None:
    deployed = chat_lab.promote()
    chat_lab.invoke("assistant.general@2")  # warm: no load job in the measured request
    _hold_one_other_request(chat_lab, deployed.id)
    chat_lab.service.expire_lease_mid_request = True
    chat_lab.invoke("assistant.general@2")
    assert _counter(chat_lab, deployed.id) == 1


def test_failure_after_lease_expiry_does_not_lower_the_counter_twice(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    chat_lab.invoke("assistant.general@2")
    _hold_one_other_request(chat_lab, deployed.id)
    chat_lab.service.expire_lease_mid_request = True
    chat_lab.service.worker_failure = "INPUT_TOO_LONG"
    with pytest.raises(ServingError):
        chat_lab.invoke("assistant.general@2")
    assert _counter(chat_lab, deployed.id) == 1


def test_normal_completion_and_failure_lower_the_counter_once(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    _hold_one_other_request(chat_lab, deployed.id)
    chat_lab.invoke("assistant.general@2")
    assert _counter(chat_lab, deployed.id) == 1
    chat_lab.service.worker_failure = "INPUT_TOO_LONG"
    with pytest.raises(ServingError):
        chat_lab.invoke("assistant.general@2")
    assert _counter(chat_lab, deployed.id) == 1


# --- no open transaction while a gateway request waits -----------------------------------------


def test_job_waits_hold_no_transaction_while_sleeping(
    chat_lab: ChatLab, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployed = chat_lab.promote()
    service = chat_lab.service
    deployment = service.repo.deployment(deployed.id)
    assert deployment is not None
    job = service._enqueue_job(deployment, "invoke", key_suffix="transaction-probe")
    in_transaction: list[bool] = []

    def wait(seen: int, timeout: float) -> bool:
        in_transaction.append(chat_lab.session.in_transaction())
        return False

    monkeypatch.setattr(SERVING_JOB_FINISHED, "wait", wait)
    with pytest.raises(ServingError) as raised:
        ServingService._wait_job(service, job.id, time.monotonic() + 0.05)
    assert raised.value.code == "REQUEST_TIMEOUT"
    assert ServingService._poll_job(service, job.id, 0.01) is None
    assert ServingService._terminal_job(service, job.id) is None
    assert not chat_lab.session.in_transaction()
    ServingService._stream_wait(service, 0.01)
    assert in_transaction and not any(in_transaction)


def test_database_pool_is_sized_by_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from modelforge_api import db

    sized = Settings(_env_file=None, database_pool_size=7, database_max_overflow=3)
    monkeypatch.setattr(db, "get_settings", lambda: sized)
    engine = db.build_engine("postgresql+psycopg://modelforge_runtime@localhost:5432/unused")
    try:
        assert engine.pool.size() == 7  # type: ignore[attr-defined]
        assert engine.pool._max_overflow == 3  # type: ignore[attr-defined]
    finally:
        engine.dispose()
    assert Settings(_env_file=None).database_pool_size == 5
    assert Settings(_env_file=None).database_max_overflow == 10


# --- non-streaming gateway deadline cancels the worker job -------------------------------------


def _invoke_job(chat_lab: ChatLab) -> ServingJob:
    chat_lab.session.expire_all()
    return chat_lab.session.scalars(
        select(ServingJob).where(ServingJob.operation == "invoke")
    ).all()[-1]


def test_gateway_deadline_cancels_a_queued_chat_job(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    chat_lab.service.worker_hang = "queued"
    with pytest.raises(ServingError) as raised:
        chat_lab.invoke("assistant.general@2")
    assert raised.value.code == "REQUEST_TIMEOUT"
    job = _invoke_job(chat_lab)
    assert job.status == "cancelled" and job.failure_code == "CANCELLED"
    assert _counter(chat_lab, deployed.id) == 0


def test_gateway_deadline_flags_a_running_chat_job_for_cancellation(chat_lab: ChatLab) -> None:
    deployed = chat_lab.promote()
    chat_lab.service.worker_hang = "claimed"
    with pytest.raises(ServingError) as raised:
        chat_lab.invoke("assistant.general@2")
    assert raised.value.code == "REQUEST_TIMEOUT"
    job = _invoke_job(chat_lab)
    assert job.status == "running" and job.result_summary.get("cancel_requested") is True
    assert _counter(chat_lab, deployed.id) == 0
    assert _lease(chat_lab, job_request_id(chat_lab, job)).state == "failed"


def job_request_id(chat_lab: ChatLab, job: ServingJob) -> uuid.UUID:
    record = chat_lab.session.get(GatewayRequest, job.gateway_request_id)
    assert record is not None
    return record.request_id


# --- cold load is reported --------------------------------------------------------------------


def test_chat_result_reports_the_cold_load(chat_lab: ChatLab) -> None:
    chat_lab.promote()
    assert chat_lab.invoke("assistant.general@2").cold is True
    assert chat_lab.invoke("assistant.general@2").cold is False



def test_a_load_job_lease_outlives_the_worker_load_bound(chat_lab: ChatLab) -> None:
    """A cold load from the slow model pool takes minutes; its lease outlives the 300 s bound."""

    from modelforge_api.services.serving import LOAD_JOB_LEASE_SECONDS

    deployed = chat_lab.promote()
    seconds = _claimed_lease_seconds(chat_lab.service, deployed.id, "load")
    # A chat capability's own lease (chat deadline + queue timeout) may already be longer.
    assert seconds >= LOAD_JOB_LEASE_SECONDS - 2
    assert LOAD_JOB_LEASE_SECONDS > 300


def test_the_chat_deadline_leaves_room_for_a_cold_load_and_an_answer() -> None:
    """A chat request that starts with a cold load must not time out while the worker may still
    be loading: the deadline covers the load lease plus time to generate the answer."""

    from modelforge_api.services.serving import LOAD_JOB_LEASE_SECONDS
    from modelforge_api.settings import Settings

    deadline = Settings.model_fields["gateway_chat_request_timeout_seconds"].default
    assert deadline >= LOAD_JOB_LEASE_SECONDS + 60
