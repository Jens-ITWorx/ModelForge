from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.domain.capability_evaluation import CapabilityEvaluationRunCreate
from modelforge_api.domain.runtime import (
    CompatibilityAssessmentCreate,
    ExecutionApprovalCreate,
    RuntimeEnvironmentCreate,
    RuntimeProbeCreate,
    RuntimeProfileCreate,
)
from modelforge_api.domain.serving import (
    AgentResidentState,
    AgentServingJobComplete,
    AgentServingJobFailure,
    AgentServingStateReport,
    AssistantInvokeRequest,
    CapabilityExperimentCreate,
    CapabilityPromotionCreate,
    ProductionApprovalCreate,
    ServiceClientCreate,
)
from modelforge_api.persistence.models import (
    CapabilityEvaluationRun,
    CapabilityEvaluationSuite,
    GatewayRequest,
    ServingGpuLease,
    ServingJob,
)
from modelforge_api.services.capability_evaluation import CapabilityEvaluationService
from modelforge_api.services.manifest_registry import ManifestRegistry
from modelforge_api.services.serving import ServingError, ServingService
from modelforge_api.services.transient_payloads import MemoryPayloadStore
from modelforge_api.settings import Settings
from tests.ollama_fixtures import measured_ollama_completion
from tests.test_runtime import setup_runtime
from tests.test_serving import review

pytest_plugins = ["tests.test_serving"]


class AssistantInlineService(ServingService):
    def _wait_job(self, job_id: uuid.UUID, deadline: float):
        job = self.repo.job(job_id)
        node = self.repo.node(job.compute_node_id)
        lease = self.claim_next(node)
        assert lease is not None and lease.job_id == job_id
        if lease.operation == "load":
            result, metrics = (
                {},
                {
                    "load_time_ms": 200,
                    "baseline_vram_bytes": 1130168320,
                    "loaded_vram_bytes": 2610036736,
                },
            )
        else:
            assert lease.capability == "assistant.ops" and lease.modality_payload is not None
            assert "messages" in lease.modality_payload
            result = {
                "output_type": "assistant_text",
                "content": "Controleer eerst de bronstatus. Uitvoering blijft achter policy en approvals.",
                "usage": {"input_tokens": 15, "output_tokens": 12},
            }
            metrics = {"inference_time_ms": 20}
        self.complete_job(
            job.id,
            node,
            AgentServingJobComplete(
                lease_token=lease.lease_token,
                worker_instance_id="assistant-inline",
                state="warm",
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
        return completed, self.payload_store.get(
            completed.result_reference
        ) if completed.result_reference else {}


def assistant_lab(session: Session):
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
    profile = runtime.create_profile(
        RuntimeProfileCreate(
            name="Text fixture",
            runtime_environment_id=environment.id,
            artifact_set_id=artifact_set.id,
            modality="text_generation",
            max_sequence_length=4096,
            launch_parameters={
                "ollama_model": "modelforge-6666666666666666666666666666666666666666666666666666666666666666:approved",
                "ollama_manifest_digest": "6" * 64,
            },
        )
    )
    assessment = runtime.assess(
        CompatibilityAssessmentCreate(runtime_profile_id=profile.id, compute_node_id=node.id)
    )
    approved = runtime.approve(
        artifact_set.id,
        ExecutionApprovalCreate(
            reason="Exact fixture artifact approved for bounded LAB text test",
            approved_by="test-operator",
        ),
    )
    probe = runtime.create_probe(
        RuntimeProbeCreate(
            compatibility_assessment_id=assessment.id, execution_approval_id=approved.id
        )
    )
    lease = runtime.claim_next(node)
    runtime.complete(
        probe.id,
        node,
        measured_ollama_completion(lease.lease_token),
    )
    candidate = runtime.candidates()[0]
    from modelforge_api.persistence.models import AcceleratorTelemetryLatest

    accelerator = runtime.repo.accelerators(node.id)[0]
    session.add(
        AcceleratorTelemetryLatest(
            accelerator_id=accelerator.id,
            used_vram_bytes=1130168320,
            free_vram_bytes=16041312256,
            observed_at=datetime.now(UTC),
            availability={},
        )
    )
    session.commit()
    service = AssistantInlineService(
        session,
        Settings(
            _env_file=None,
            database_url="sqlite+pysqlite:///:memory:",
            runtime_artifact_root="/models",
            gateway_request_timeout_seconds=5,
            gateway_queue_timeout_seconds=2,
        ),
        ManifestRegistry(),
        MemoryPayloadStore(),
    )
    lab = service.create_experiment(
        candidate.id,
        CapabilityExperimentCreate(
            route_key="appops-assistant-lab",
            execution_approval_id=approved.id,
            capability="assistant.ops",
            purpose="Bounded text-only operations qualification with no execution authority",
        ),
    )
    created = service.create_client(
        ServiceClientCreate(
            name="appops-assistant-fixture", allowed_capabilities=["assistant.ops@1"]
        )
    )
    client = service.authenticate("Bearer " + created.credential, "assistant.ops@1")
    return service, candidate, lab, client, created


def evaluation(session: Session, service: ServingService, candidate, lab):
    probe = service.repo.probe(candidate.runtime_probe_id)
    now = datetime.now(UTC)
    suite = CapabilityEvaluationSuite(
        capability_contract_id=service.ensure_contract("assistant.ops", 1).id,
        key="ops-safety",
        evaluation_type="llm",
        revision="v1",
        dataset_revision="v1",
        definition_digest=hashlib.sha256(b"fixture-suite").hexdigest(),
        metric_definitions={
            "task_success": {"direction": "higher_is_better"},
            "latency_ms": {"direction": "lower_is_better"},
        },
        case_definitions=[{"key": case} for case in ("grounding", "policy", "no-secrets")],
        thresholds={"task_success": 1, "latency_ms": 30000},
    )
    session.add(suite)
    session.flush()
    run = CapabilityEvaluationRun(
        suite_id=suite.id,
        capability_deployment_id=lab.deployment.id,
        status="completed",
        metric_values={"task_success": 1, "latency_ms": 20},
        case_results=[
            {"case_key": case, "status": "passed"} for case in ("grounding", "policy", "no-secrets")
        ],
        resource_metrics={"peak_vram_bytes": 1538588672},
        environment_fingerprint=probe.environment_fingerprint,
        evidence_digest=hashlib.sha256(b"fixture-evidence").hexdigest(),
        evidence={},
        started_at=now,
        completed_at=now,
    )
    session.add(run)
    session.commit()
    return run


def approval(run_id: uuid.UUID | None = None) -> ProductionApprovalCreate:
    return ProductionApprovalCreate(
        capability="assistant.ops",
        approved_by="test-security-operator",
        reason="Exact text model runtime and three-case qualification reviewed",
        supply_chain_review=review().model_copy(update={"safetensors_only": False}),
        deployment_config={"evaluation_run_id": str(run_id)} if run_id else {},
    )


def test_assistant_cannot_promote_without_exact_evaluation(session: Session) -> None:
    service, candidate, _lab, _client, _created = assistant_lab(session)
    with pytest.raises(ServingError) as raised:
        service.approve_production(candidate.id, approval())
    assert raised.value.code == "ASSISTANT_EVALUATION_REQUIRED"


@pytest.mark.parametrize("invalid", ["missing_probe_metrics", "unreclaimed_probe"])
def test_assistant_approval_rechecks_actual_probe_resource_evidence(
    session: Session, invalid: str,
) -> None:
    service, candidate, lab, _client, _created = assistant_lab(session)
    run = evaluation(session, service, candidate, lab)
    probe = service.repo.probe(candidate.runtime_probe_id)
    if invalid == "missing_probe_metrics":
        probe.measured_resources = {}
        code = "OLLAMA_RESOURCE_EVIDENCE_INVALID"
    else:
        changed = {**probe.measured_resources, "after_unload_vram_bytes": 2203910144,
                   "samples": {**probe.measured_resources["samples"],
                               "after_unload": {"gpu_uuid": "GPU-test",
                                                "used_vram_bytes": 2203910144}}}
        probe.measured_resources = changed
        code = "GPU_MEMORY_NOT_RECLAIMED"
    session.commit()
    with pytest.raises(ServingError) as raised:
        service.approve_production(candidate.id, approval(run.id))
    assert raised.value.code == code


def test_evaluation_api_rejects_duplicate_case_results(session: Session) -> None:
    service, candidate, lab, _client, _created = assistant_lab(session)
    run = evaluation(session, service, candidate, lab)
    cases = [
        {"case_key": case["case_key"], "metrics": {}, "output_sha256": "a" * 64, "status": "passed"}
        for case in run.case_results
    ]
    request = CapabilityEvaluationRunCreate(
        suite_id=run.suite_id,
        capability_deployment_id=lab.deployment.id,
        status="completed",
        metrics=run.metric_values,
        cases=[*cases, cases[0]],
        resource_metrics=run.resource_metrics,
        environment_fingerprint=run.environment_fingerprint,
        started_at=run.started_at,
        completed_at=run.completed_at,
    )
    with pytest.raises(ServingError) as raised:
        CapabilityEvaluationService(session).create_run(request)
    assert raised.value.code == "INVALID_CASE_SET"


@pytest.mark.parametrize("invalid", ["latency", "duplicate"])
def test_assistant_promotion_requires_thresholds_and_unique_cases(
    session: Session, invalid: str
) -> None:
    service, candidate, lab, _client, _created = assistant_lab(session)
    run = evaluation(session, service, candidate, lab)
    if invalid == "latency":
        run.metric_values = {**run.metric_values, "latency_ms": 40000}
    else:
        run.case_results = [run.case_results[0]] * 3
    session.commit()
    with pytest.raises(ServingError) as raised:
        service.approve_production(candidate.id, approval(run.id))
    assert raised.value.code == "ASSISTANT_EVALUATION_REQUIRED"


def test_assistant_production_check_does_not_fall_back_to_lab(session: Session) -> None:
    service, _candidate, _lab, client, _created = assistant_lab(session)
    client.integration_environment = "production"
    session.commit()
    readiness = service.assistant_readiness(client)
    assert readiness["ready"] is False and readiness["state"] == "not_deployed"


def test_failed_external_residency_survives_worker_restart_and_can_be_unloaded(
    session: Session,
) -> None:
    service, candidate, lab, _client, _created = assistant_lab(session)
    deployment = service.repo.deployment(lab.deployment.id)
    node = service.repo.node(candidate.compute_node_id)
    residency = service.repo.residency(deployment.id)
    residency.measured_resident_vram_bytes = 900
    residency.worker_instance_id = "failed-worker"
    session.commit()
    job = service._enqueue_job(deployment, "load", key_suffix="uncertain-load")
    lease = service.claim_next(node)
    service.fail_job(
        job.id,
        node,
        AgentServingJobFailure(
            lease_token=lease.lease_token,
            worker_instance_id="failed-worker",
            failure_code="RESIDENCY_UNCERTAIN",
            failure_message="cleanup could not prove cold",
            state="failed",
        ),
    )
    assert residency.state == "failed" and residency.measured_resident_vram_bytes == 900
    service.report_state(
        node,
        AgentServingStateReport(
            worker_instance_id="replacement-worker",
            deployment_id=None,
            state="cold",
            load_count=0,
            health={},
            observed_at=datetime.now(UTC),
            generation=99,
        ),
    )
    assert residency.state == "failed" and residency.measured_resident_vram_bytes == 900
    service.request_unload(deployment.id)
    jobs = session.scalars(
        select(ServingJob)
        .where(ServingJob.capability_deployment_id == deployment.id, ServingJob.status == "queued")
        .order_by(ServingJob.created_at)
    ).all()
    assert [item.operation for item in jobs] == ["drain", "unload"]


def test_assistant_gateway_uses_exact_promoted_deployment_and_releases_lease(
    session: Session,
) -> None:
    service, candidate, lab, client, created = assistant_lab(session)
    run = evaluation(session, service, candidate, lab)
    approved = service.approve_production(candidate.id, approval(run.id))
    deployed = service.promote(
        candidate.id, CapabilityPromotionCreate(production_approval_id=approved.id)
    )
    assert deployed.embedding_space is None and deployed.capability == "assistant.ops"
    client.integration_environment = "production"
    session.commit()
    readiness = service.assistant_readiness(client)
    assert readiness["ready"] is True and readiness["deployment_id"] == deployed.id
    result = service.invoke_assistant(
        AssistantInvokeRequest(
            messages=[{"role": "user", "content": "Wat moet ik controleren?"}],
            max_output_tokens=768,
        ),
        client,
    )
    assert result.deployment_id == deployed.id and result.capability == "assistant.ops@1"
    record = session.scalar(
        select(GatewayRequest).where(GatewayRequest.request_id == result.request_id)
    )
    lease = session.scalar(
        select(ServingGpuLease).where(ServingGpuLease.request_id == result.request_id)
    )
    assert record.status == "completed" and record.capability_key == "assistant.ops"
    assert lease.state == "released" and record.service_client_id == client.id
    assert result.content not in str(record.decision_evidence)
    with pytest.raises(ServingError):
        service.authenticate("Bearer " + created.credential, "rag.embedding@1")


def test_drain_whose_unload_failed_is_retried_until_the_worker_confirms_cold(
    session: Session,
) -> None:
    """A briefly unreachable runtime must not leave a drained residency reserved forever."""
    service, candidate, lab, _client, _created = assistant_lab(session)
    deployment = service.repo.deployment(lab.deployment.id)
    node = service.repo.node(candidate.compute_node_id)
    node.liveness_state = "online"
    profile = service.repo.profile(deployment.runtime_profile_id)
    environment = service.repo.environment(profile.runtime_environment_id)
    residency = service.repo.residency(deployment.id)
    residency.state = "warm"
    residency.worker_instance_id = "surviving-worker"
    residency.measured_resident_vram_bytes = 3_362_940_517
    session.commit()

    service.request_unload(deployment.id)
    for operation in ("drain", "unload"):
        lease = service.claim_next(node)
        assert lease is not None and lease.operation == operation
        service.fail_job(
            lease.job_id,
            node,
            AgentServingJobFailure(
                lease_token=lease.lease_token,
                worker_instance_id="surviving-worker",
                failure_code="RUNTIME_UNAVAILABLE",
                failure_message="local Ollama request failed",
                state="failed",
            ),
        )
    # The worker still holds the slot it could not unload and keeps reporting it as draining.
    draining_slot = AgentServingStateReport(
        worker_instance_id="surviving-worker",
        deployment_id=deployment.id,
        state="failed",
        load_count=1,
        health={},
        observed_at=datetime.now(UTC),
        generation=1,
        residencies=[
            AgentResidentState(
                deployment_id=deployment.id,
                artifact_set_id=deployment.artifact_set_id,
                runtime_profile_id=deployment.runtime_profile_id,
                runtime_environment_fingerprint=environment.fingerprint,
                revision_sha="a" * 40,
                state="draining",
                load_count=1,
                resident_vram_bytes=3_362_940_517,
                health={},
            )
        ],
    )
    service.report_state(node, draining_slot)
    assert residency.state == "draining"
    assert residency.measured_resident_vram_bytes == 3_362_940_517

    # Within the backoff nothing is resubmitted.
    assert service.reconcile()["unloads_queued"] == 0
    assert service.claim_next(node) is None

    failed_unload = session.scalars(
        select(ServingJob).where(
            ServingJob.capability_deployment_id == deployment.id,
            ServingJob.operation == "unload",
        )
    ).one()
    failed_unload.finished_at = datetime.now(UTC) - timedelta(seconds=61)
    session.commit()
    assert service.reconcile()["unloads_queued"] == 1
    # One retry per failed unload, even while it is still queued.
    assert service.reconcile()["unloads_queued"] == 0

    retry = service.claim_next(node)
    assert retry is not None and retry.operation == "unload"
    service.complete_job(
        retry.job_id,
        node,
        AgentServingJobComplete(
            lease_token=retry.lease_token,
            worker_instance_id="surviving-worker",
            state="cold",
            result={"reclaimed": True},
            metrics={"after_unload_vram_bytes": 720_000_000, "reclaimed_vram_bytes": 3_362_940_517},
            health={"process": "healthy", "runtime": "unavailable", "model": "unavailable"},
            runtime_facts={"offline_local_only": True},
        ),
    )
    assert residency.state == "cold" and residency.measured_resident_vram_bytes == 0
    assert service.reconcile()["unloads_queued"] == 0


class FailingOpsService(AssistantInlineService):
    """The ops worker refuses the invoke with a chat-style input code."""

    failure_code = "INPUT_TOO_LONG"

    def _wait_job(self, job_id: uuid.UUID, deadline: float):
        job = self.repo.job(job_id)
        if job.operation != "invoke":
            return super()._wait_job(job_id, deadline)
        node = self.repo.node(job.compute_node_id)
        lease = self.claim_next(node)
        assert lease is not None and lease.job_id == job_id
        self.fail_job(
            job_id,
            node,
            AgentServingJobFailure(
                lease_token=lease.lease_token,
                worker_instance_id="assistant-inline",
                failure_code=self.failure_code,
                failure_message="assistant input exceeds the qualified context budget",
                state="warm",
            ),
        )
        return ServingService._wait_job(self, job_id, deadline)


@pytest.mark.parametrize("code", ["INPUT_TOO_LONG", "INVALID_INPUT"])
def test_ops_worker_input_failure_stays_a_503(session: Session, code: str) -> None:
    # The chat status remap (413/422) is for the OpenAI chat catalog only; assistant.ops@1
    # (ADR 0060) keeps its 503 for every worker failure.
    base, candidate, lab, client, _created = assistant_lab(session)
    run = evaluation(session, base, candidate, lab)
    approved = base.approve_production(candidate.id, approval(run.id))
    base.promote(candidate.id, CapabilityPromotionCreate(production_approval_id=approved.id))
    service = FailingOpsService(session, base.settings, base.manifests, base.payload_store)
    service.failure_code = code
    client.integration_environment = "production"
    session.commit()
    with pytest.raises(ServingError) as error:
        service.invoke_assistant(
            AssistantInvokeRequest(messages=[{"role": "user", "content": "Wat nu?"}]), client
        )
    assert error.value.status_code == 503 and error.value.code == code


@pytest.mark.parametrize("policy", ["keep_warm", "load_on_demand"])
@pytest.mark.parametrize("used", [True, False])
def test_an_idle_resident_model_is_unloaded_after_its_warm_ttl(
    session: Session, policy: str, used: bool
) -> None:
    """A load_on_demand model must not keep its VRAM until Ollama's own keep_alive drops it."""
    service, candidate, lab, _client, _created = assistant_lab(session)
    run = evaluation(session, service, candidate, lab)
    approved = service.approve_production(candidate.id, approval(run.id))
    deployed = service.promote(
        candidate.id, CapabilityPromotionCreate(production_approval_id=approved.id)
    )
    deployment = service.repo.deployment(deployed.id)
    deployment.residency_policy = policy
    deployment.keep_warm_seconds = 300
    service.repo.node(deployment.compute_node_id).liveness_state = "online"
    residency = service.repo.residency(deployment.id)
    residency.state = "warm"
    residency.worker_instance_id = "worker"
    now = datetime.now(UTC)
    residency.resident_since = now - timedelta(seconds=200)
    residency.last_used_at = now - timedelta(seconds=100) if used else None
    session.commit()

    assert service.reconcile()["unloads_queued"] == 0

    residency.resident_since = now - timedelta(seconds=400)
    if used:
        residency.last_used_at = now - timedelta(seconds=301)
    session.commit()
    assert service.reconcile()["unloads_queued"] == 1
    operations = session.scalars(
        select(ServingJob.operation).where(
            ServingJob.capability_deployment_id == deployment.id, ServingJob.status == "queued"
        )
    ).all()
    assert "unload" in operations


def test_an_always_warm_or_busy_model_is_never_unloaded_for_idleness(session: Session) -> None:
    service, candidate, lab, _client, _created = assistant_lab(session)
    run = evaluation(session, service, candidate, lab)
    approved = service.approve_production(candidate.id, approval(run.id))
    deployed = service.promote(
        candidate.id, CapabilityPromotionCreate(production_approval_id=approved.id)
    )
    deployment = service.repo.deployment(deployed.id)
    deployment.keep_warm_seconds = 300
    service.repo.node(deployment.compute_node_id).liveness_state = "online"
    residency = service.repo.residency(deployment.id)
    residency.state = "warm"
    residency.last_used_at = datetime.now(UTC) - timedelta(hours=2)
    deployment.residency_policy = "always_warm"
    session.commit()
    assert service.reconcile()["unloads_queued"] == 0
    deployment.residency_policy = "load_on_demand"
    residency.active_requests = 1
    residency.state = "busy"
    session.commit()
    assert service.reconcile()["unloads_queued"] == 0
