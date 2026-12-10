from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from modelforge_api.domain.runtime import (
    CompatibilityAssessmentCreate,
    ExecutionApprovalCreate,
    RuntimeEnvironmentCreate,
    RuntimeProbeCreate,
    RuntimeProfileCreate,
)
from modelforge_api.persistence.models import Base
from modelforge_api.services.registry import RegistryConflict
from tests.ollama_fixtures import measured_ollama_completion
from tests.test_runtime import setup_runtime


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as value:
        yield value


def ollama_target(session: Session, *, weight_bytes: int = 1000, adapter: str = "ollama"):
    runtime, artifact_set, node, _artifacts = setup_runtime(
        session, weights_format="gguf", weight_size_bytes=weight_bytes,
    )
    runtime.repo.accelerators(node.id)[0].total_vram_bytes = 17171480576
    session.commit()
    environment = runtime.create_environment(RuntimeEnvironmentCreate(
        name="GPU text resource fixture", adapter=adapter, runtime_version="0.13.0",
        image_repository="runtime-worker", image_digest="sha256:" + "a" * 64,
        python_version="3.12", supported_formats=["gguf", "json"],
        supported_modalities=["text_generation"], package_versions={"llama-cpp-python": "0.3.16"},
    ))
    profile = runtime.create_profile(RuntimeProfileCreate(
        name="GPU text profile", runtime_environment_id=environment.id,
        artifact_set_id=artifact_set.id, modality="text_generation", max_sequence_length=4096,
        launch_parameters={"ollama_model": "modelforge-" + "6" * 64 + ":approved",
                           "ollama_manifest_digest": "6" * 64},
    ))
    assessment = runtime.assess(CompatibilityAssessmentCreate(
        runtime_profile_id=profile.id, compute_node_id=node.id,
    ))
    return runtime, artifact_set, node, profile, assessment


@pytest.mark.parametrize("think", [False, True, "low", "medium", "high"])
def test_ollama_thinking_mode_is_preserved_in_immutable_profile(
    session: Session, think: bool | str,
) -> None:
    runtime, artifact_set, _node, original, _assessment = ollama_target(session)
    request = RuntimeProfileCreate(
        name=original.name, runtime_environment_id=original.runtime_environment_id,
        artifact_set_id=artifact_set.id, modality="text_generation", max_sequence_length=4096,
        launch_parameters={**original.launch_parameters, "ollama_think": think},
    )
    selected = runtime.create_profile(request)
    persisted = runtime.profile(selected.id)
    assert persisted.launch_parameters["ollama_think"] == think
    assert type(persisted.launch_parameters["ollama_think"]) is type(think)
    assert selected.id != original.id and selected.fingerprint != original.fingerprint
    assert runtime.create_profile(request).id == selected.id
    assert "ollama_think" not in runtime.profile(original.id).launch_parameters


@pytest.mark.parametrize("think", [0, 1, 0.0, 1.0, "false", "true", "unknown", "", None, [], {}])
def test_ollama_thinking_mode_rejects_coercion_and_unknown_values(
    session: Session, think: object,
) -> None:
    runtime, artifact_set, _node, original, _assessment = ollama_target(session)
    with pytest.raises(RegistryConflict):
        runtime.create_profile(RuntimeProfileCreate(
            name=original.name, runtime_environment_id=original.runtime_environment_id,
            artifact_set_id=artifact_set.id, modality="text_generation", max_sequence_length=4096,
            launch_parameters={**original.launch_parameters, "ollama_think": think},
        ))
    assert len(runtime.profiles()) == 1


def test_ollama_fitting_weights_require_probe_without_invented_peak(session: Session) -> None:
    runtime, _artifact_set, _node, _profile, assessment = ollama_target(
        session, weight_bytes=15032385536,
    )
    assert assessment.status == "requires_probe"
    assert not assessment.blockers
    assert "OLLAMA_RUNTIME_OVERHEAD_UNKNOWN_REQUIRES_PROBE" in assessment.warnings
    evidence = assessment.evidence["resource_estimate"]
    assert evidence["kind"] == "lower_bound"
    assert evidence["minimum_vram_bytes"] == 15032385536
    assert evidence["estimated_peak_vram_bytes"] is None
    assert runtime.candidates() == []


def test_ollama_oversized_weights_still_block_before_execution(session: Session) -> None:
    runtime, artifact_set, node, _profile, assessment = ollama_target(
        session, weight_bytes=17171480577,
    )
    assert assessment.status == "blocked"
    assert "INSUFFICIENT_VRAM_WEIGHT_LOWER_BOUND" in assessment.blockers
    approval = runtime.approve(artifact_set.id, ExecutionApprovalCreate(
        reason="Exact LAB fixture reviewed", approved_by="test-operator",
    ))
    from modelforge_api.services.registry import RegistryConflict

    with pytest.raises(RegistryConflict):
        runtime.create_probe(RuntimeProbeCreate(
            compatibility_assessment_id=assessment.id, execution_approval_id=approval.id,
        ))
    assert runtime.claim_next(node) is None


def test_other_gguf_adapter_keeps_existing_peak_guard(session: Session) -> None:
    _runtime, _artifact_set, _node, _profile, assessment = ollama_target(
        session, adapter="llama_cpp", weight_bytes=15032385536,
    )
    assert assessment.status == "blocked"
    assert "INSUFFICIENT_VRAM_ESTIMATE" in assessment.blockers
    assert assessment.evidence["resource_estimate"]["kind"] == "estimated"


@pytest.mark.parametrize("mutation,expected_code", [
    ("none", None),
    ("missing", "OLLAMA_RESOURCE_EVIDENCE_INVALID"),
    ("wrong_gpu", "OLLAMA_RESOURCE_EVIDENCE_INVALID"),
    ("wrong_context", "OLLAMA_RESOURCE_EVIDENCE_INVALID"),
    ("negative_sample", "OLLAMA_RESOURCE_EVIDENCE_INVALID"),
    ("implausible_residency", "OLLAMA_RESOURCE_EVIDENCE_INVALID"),
    ("over_capacity", "INSUFFICIENT_MEASURED_VRAM"),
    ("cpu_fallback", "CPU_FALLBACK_FORBIDDEN"),
    ("unreclaimed", "GPU_MEMORY_NOT_RECLAIMED"),
])
def test_ollama_candidate_requires_measured_gpu_fit_and_reclaim(
    session: Session, mutation: str, expected_code: str | None,
) -> None:
    runtime, artifact_set, node, _profile, assessment = ollama_target(session)
    approval = runtime.approve(artifact_set.id, ExecutionApprovalCreate(
        reason="Exact LAB fixture reviewed", approved_by="test-operator",
    ))
    probe = runtime.create_probe(RuntimeProbeCreate(
        compatibility_assessment_id=assessment.id, execution_approval_id=approval.id,
    ))
    lease = runtime.claim_next(node)
    assert lease is not None
    payload = measured_ollama_completion(lease.lease_token)
    resources = payload.measured_resources
    if mutation == "missing":
        payload.measured_resources = {}
    elif mutation == "wrong_gpu":
        payload.runtime_facts["gpu_uuid"] = "GPU-other"
    elif mutation == "wrong_context":
        resources["max_sequence_length"] = 128
    elif mutation == "over_capacity":
        resources["peak_vram_bytes"] = 17171480576
        resources["samples"]["probe_peak"]["used_vram_bytes"] = 17171480576
    elif mutation == "negative_sample":
        resources["peak_vram_bytes"] = 2610036736
        resources["samples"]["probe_peak"]["used_vram_bytes"] = -1
    elif mutation == "implausible_residency":
        resources["samples"]["loaded"]["process_used_vram_bytes"] = 3000000000
    elif mutation == "cpu_fallback":
        resources["samples"]["loaded"]["process_used_vram_bytes"] = 1000
    elif mutation == "unreclaimed":
        resources["after_unload_vram_bytes"] = 2203910144
        resources["samples"]["after_unload"]["used_vram_bytes"] = 2203910144
    result = runtime.complete(probe.id, node, payload)
    if expected_code:
        assert result.status == "failed"
        assert result.failure_code == expected_code
        assert runtime.candidates() == []
    else:
        assert result.status == "completed"
        assert len(runtime.candidates()) == 1
        assert runtime.candidates()[0].production is False
