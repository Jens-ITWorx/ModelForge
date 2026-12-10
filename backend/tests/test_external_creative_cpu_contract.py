from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from modelforge_api.domain.contracts import CapabilityContractManifest
from modelforge_api.domain.external_creative_cpu import (
    ExternalCpuAllocationCreate,
    ExternalCpuAllocationResponse,
    ExternalCpuCompletionCreate,
    ExternalCpuCompletionResponse,
)

ROOT = Path(__file__).resolve().parents[2]


def allocation_payload() -> dict[str, object]:
    return {
        "request_id": "private-muse-audio-1",
        "idempotency_key": "private-muse-audio-1",
        "installation_id": "privatemuse-prod",
        "provider_execution_id": "audio-process-21",
        "workload": "audio_enhancement",
        "resource_ref": "privatemuse.audio-enhancement@1",
        "provider_resource_id": "ffmpeg-soxr",
        "requested_cpu_millicores": 2_000,
        "requested_ram_bytes": 512 * 1024**2,
        "priority": "interactive",
        "ttl_seconds": 300,
    }


def completion_payload() -> dict[str, object]:
    started = datetime(2026, 10, 12, 10, 0, tzinfo=UTC)
    return {
        "request_id": "private-muse-audio-1-complete",
        "provider_execution_id": "audio-process-21",
        "tool": "ffmpeg",
        "tool_version": "8.0.1",
        "command_sha256": "1" * 64,
        "started_at": started,
        "completed_at": started + timedelta(seconds=4),
        "outcome": "succeeded",
        "exit_code": 0,
        "input_sha256": "2" * 64,
        "output_sha256": "3" * 64,
        "observed_peak_ram_bytes": 128 * 1024**2,
    }


def deepfilternet_completion_payload() -> dict[str, object]:
    payload = completion_payload()
    payload.update(
        tool="deepfilternet",
        tool_version="0.5.6",
        runtime="python-pytorch",
        python_version="3.12.7",
        pytorch_version="2.5.1+cpu",
        execution_device="cpu",
        model_id="deepfilternet3",
        model_revision="a" * 40,
        model_artifact_sha256="4" * 64,
    )
    return payload


def test_cpu_capability_manifest_is_cpu_only_and_gpu_manifest_is_immutable() -> None:
    manifest_path = ROOT / "config/capabilities/creative.cpu.resource.v1.yaml"
    manifest = CapabilityContractManifest.model_validate(yaml.safe_load(manifest_path.read_text()))

    assert manifest.capability == "creative.cpu.resource"
    assert manifest.version == 1
    assert manifest.resources.accelerator_required is False
    # CPU-only: there is no accelerator path, so there is nothing to fall back from.
    assert manifest.resources.minimum_vram_mb == 0
    assert manifest.resources.cpu_fallback_allowed is False
    assert manifest.estate.resource_class == "LIGHT"
    assert hashlib.sha256(
        (ROOT / "config/capabilities/creative.resource.v1.yaml").read_bytes()
    ).hexdigest() == "c322a4b78b07b054804ceabe03db9d924578636f98de36f6e2c2483dafc2113a"


def test_allocation_contract_accepts_only_positive_cpu_audio_enhancement_requests() -> None:
    request = ExternalCpuAllocationCreate.model_validate(allocation_payload())
    assert request.requested_cpu_millicores == 2_000
    assert request.requested_ram_bytes == 512 * 1024**2

    for field, invalid in (
        ("workload", "image"),
        ("requested_cpu_millicores", 0),
        ("requested_ram_bytes", 0),
        ("ttl_seconds", 29),
    ):
        payload = allocation_payload()
        payload[field] = invalid
        with pytest.raises(ValidationError):
            ExternalCpuAllocationCreate.model_validate(payload)


def test_completion_contract_requires_authentic_success_evidence() -> None:
    completion = ExternalCpuCompletionCreate.model_validate(completion_payload())
    assert completion.tool == "ffmpeg"
    assert completion.output_sha256 == "3" * 64

    for field, invalid in (
        ("tool", "python"),
        ("exit_code", 1),
        ("output_sha256", None),
        ("command_sha256", "not-a-digest"),
    ):
        payload = completion_payload()
        payload[field] = invalid
        with pytest.raises(ValidationError):
            ExternalCpuCompletionCreate.model_validate(payload)


def test_completion_contract_rejects_reverse_timestamps() -> None:
    payload = completion_payload()
    payload["completed_at"] = payload["started_at"] - timedelta(seconds=1)  # type: ignore[operator]
    with pytest.raises(ValidationError):
        ExternalCpuCompletionCreate.model_validate(payload)


def test_completion_contract_accepts_failed_process_without_output_digest() -> None:
    payload = completion_payload()
    payload.update(outcome="failed", exit_code=17, output_sha256=None)
    completion = ExternalCpuCompletionCreate.model_validate(payload)
    assert completion.exit_code == 17
    assert completion.output_sha256 is None


def test_deepfilternet_completion_requires_exact_runtime_and_model_identity() -> None:
    completion = ExternalCpuCompletionCreate.model_validate(
        deepfilternet_completion_payload()
    )
    assert completion.tool == "deepfilternet"
    assert completion.runtime == "python-pytorch"
    assert completion.python_version == "3.12.7"
    assert completion.pytorch_version == "2.5.1+cpu"
    assert completion.model_id == "deepfilternet3"
    assert completion.model_revision == "a" * 40
    assert completion.execution_device == "cpu"
    assert completion.model_artifact_sha256 == "4" * 64

    for field, invalid in (
        ("runtime", "native"),
        ("python_version", None),
        ("pytorch_version", None),
        ("tool_version", "latest"),
        ("python_version", "latest"),
        ("pytorch_version", "latest"),
        ("execution_device", None),
        ("execution_device", "cuda"),
        ("model_id", "deepfilternet2"),
        ("model_revision", None),
        ("model_revision", "main"),
        ("model_artifact_sha256", None),
        ("model_artifact_sha256", "not-a-digest"),
    ):
        payload = deepfilternet_completion_payload()
        payload[field] = invalid
        with pytest.raises(ValidationError):
            ExternalCpuCompletionCreate.model_validate(payload)


def test_native_completion_rejects_python_model_identity_fields() -> None:
    for field, invalid in (
        ("runtime", "python-pytorch"),
        ("python_version", "3.12.7"),
        ("pytorch_version", "2.5.1+cpu"),
        ("execution_device", "cpu"),
        ("model_id", "deepfilternet3"),
        ("model_revision", "deepfilternet3-v1.0"),
        ("model_artifact_sha256", "4" * 64),
    ):
        payload = completion_payload()
        payload[field] = invalid
        with pytest.raises(ValidationError):
            ExternalCpuCompletionCreate.model_validate(payload)


def test_response_keys_match_the_privatemuse_client_contract_exactly() -> None:
    """PrivateMuse (backend/app/services/cpu_resource_coordinator.py) rejects any extra or
    missing key, so the owner-side response models are pinned to its exact key sets."""

    request_keys = {
        "request_id", "idempotency_key", "installation_id", "provider_execution_id", "workload",
        "resource_ref", "provider_resource_id", "requested_cpu_millicores",
        "requested_ram_bytes", "priority", "ttl_seconds",
    }
    allocation_keys = request_keys | {
        "project_id", "pool_id", "resource_id", "compute_node_id",
        "acquired_at", "heartbeat_at", "expires_at", "uncertain_at", "released_at",
        "allocation_id", "state", "decision_code", "decision_evidence",
        "heartbeat_interval_seconds", "queue_position",
    }
    completion_keys = {
        "request_id", "provider_execution_id", "tool", "tool_version", "command_sha256",
        "started_at", "completed_at", "outcome", "exit_code", "input_sha256", "output_sha256",
        "observed_peak_ram_bytes", "runtime", "python_version", "pytorch_version",
        "execution_device", "model_id", "model_revision", "model_artifact_sha256",
    }
    assert set(ExternalCpuAllocationCreate.model_fields) == request_keys
    assert set(ExternalCpuAllocationResponse.model_fields) == allocation_keys
    assert set(ExternalCpuCompletionCreate.model_fields) == completion_keys
    assert set(ExternalCpuCompletionResponse.model_fields) == completion_keys | {
        "completion_id", "allocation_id", "evidence_sha256", "created_at",
    }
