from __future__ import annotations

import hashlib
import json

from sqlalchemy.orm import Session

from modelforge_api.domain.lab import (
    LabBinding,
    LabEmbeddingInput,
    LabInputSummary,
    LabPreflightRequest,
    LabPreflightResponse,
    LabRerankingInput,
    LabVisionInput,
)
from modelforge_api.persistence.models import DeploymentCandidate
from modelforge_api.services.manifest_registry import ManifestRegistry
from modelforge_api.services.registry import RegistryNotFound
from modelforge_api.services.runtime import RuntimeService
from modelforge_api.settings import Settings

FAMILY_MODALITIES = {
    "rag.embedding": "embedding",
    "rag.reranking": "reranking",
    "document.ocr": "document",
    "vision.embedding": "vision",
    "speech.transcription": "audio",
}


class LabPreflightService:
    """Read-only snapshot validation, never an execution grant or resource reservation."""

    def __init__(self, session: Session, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.runtime = RuntimeService(session, settings)

    def preflight(self, request: LabPreflightRequest) -> LabPreflightResponse:
        with self.session.no_autoflush:
            return self._preflight(request)

    def _preflight(self, request: LabPreflightRequest) -> LabPreflightResponse:
        payload = request.input.payload.model_dump(mode="json")
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        count = 1
        blockers: list[str] = []
        if isinstance(request.input, LabEmbeddingInput):
            values = request.input.payload.inputs()
            count = len(values)
            if count > self.settings.gateway_max_batch_size or any(
                len(value) > self.settings.gateway_max_input_characters for value in values
            ):
                blockers.append("INPUT_LIMIT_EXCEEDED")
        elif isinstance(request.input, LabRerankingInput):
            count = len(request.input.payload.documents)
        elif isinstance(request.input, LabVisionInput):
            count = len(request.input.payload.items)
        if len(encoded) > self.settings.gateway_max_payload_bytes:
            blockers.append("PAYLOAD_LIMIT_EXCEEDED")
        summary = LabInputSummary(
            sha256=hashlib.sha256(encoded).hexdigest(), item_count=count, encoded_bytes=len(encoded)
        )
        contract = next(
            (
                item
                for item in ManifestRegistry(self.settings.config_root).capabilities()
                if item.capability == request.input.capability
                and item.version == request.contract_version
            ),
            None,
        )
        if contract is None:
            blockers.append("CAPABILITY_CONTRACT_UNAVAILABLE")
        binding: LabBinding | None = None
        target = request.target
        candidate = self.session.get(DeploymentCandidate, target.deployment_candidate_id)
        if candidate is None:
            blockers.append("CANDIDATE_NOT_FOUND")
        else:
            if (
                candidate.production
                or candidate.channel != "lab"
                or candidate.status != "lab_ready"
            ):
                blockers.append("CANDIDATE_NOT_LAB_READY")
            if (
                candidate.artifact_set_id != target.artifact_set_id
                or candidate.runtime_profile_id != target.runtime_profile_id
                or candidate.compute_node_id != target.compute_node_id
            ):
                blockers.append("TARGET_IDENTITY_MISMATCH")
            repo = self.runtime.repo
            profile = repo.profile(candidate.runtime_profile_id)
            node = repo.node(candidate.compute_node_id)
            assessment = repo.assessment(candidate.compatibility_assessment_id)
            probe = repo.probe(candidate.runtime_probe_id)
            approval = repo.approval(target.execution_approval_id)
            if not profile or not node or not assessment or not probe or not approval:
                blockers.append("EVIDENCE_MISSING")
            else:
                if (
                    profile.artifact_set_id != candidate.artifact_set_id
                    or any(
                        item.artifact_set_id != candidate.artifact_set_id
                        or item.runtime_profile_id != candidate.runtime_profile_id
                        or item.compute_node_id != candidate.compute_node_id
                        for item in (assessment, probe)
                    )
                    or probe.compatibility_assessment_id != assessment.id
                    or probe.execution_approval_id != approval.id
                    or approval.artifact_set_id != candidate.artifact_set_id
                ):
                    blockers.append("EVIDENCE_IDENTITY_MISMATCH")
                if profile.modality != FAMILY_MODALITIES[request.input.capability]:
                    blockers.append("CAPABILITY_PROFILE_MISMATCH")
                if profile.trust_remote_code or profile.network_egress:
                    blockers.append("RUNTIME_POLICY_UNSUPPORTED")
                if (
                    not node.enabled
                    or not node.lab_eligible
                    or node.liveness_state != "online"
                    or not {
                        "deployment.load.v1",
                        "deployment.invoke.v1",
                        "deployment.unload.v1",
                    }.issubset(node.agent_capabilities)
                ):
                    blockers.append("NODE_NOT_READY")
                try:
                    if (
                        assessment.status not in {"compatible", "requires_probe"}
                        or assessment.blockers
                        or self.runtime.assessment_response(assessment).stale
                    ):
                        blockers.append("ASSESSMENT_STALE_OR_BLOCKED")
                    if (
                        self.runtime.approval_response(approval).stale
                        or approval.scope != "lab_execution"
                    ):
                        blockers.append("LAB_APPROVAL_STALE")
                except RegistryNotFound:
                    blockers.append("ARTIFACT_EVIDENCE_MISSING")
                if probe.status != "completed" or probe.cancel_requested or probe.failure_code:
                    blockers.append("PROBE_NOT_COMPLETED")
                result = probe.inference_result
                capability = request.input.capability
                valid_output = False
                if capability in {"rag.embedding", "vision.embedding"}:
                    dimension = result.get("dimension")
                    valid_output = (
                        isinstance(dimension, int)
                        and not isinstance(dimension, bool)
                        and 32 <= dimension <= 8192
                        and result.get("finite") is True
                        and result.get("output_type") in (None, "float_vector")
                        and (
                            not contract
                            or not contract.vector
                            or contract.vector.dimensionality is None
                            or dimension == contract.vector.dimensionality
                        )
                    )
                elif capability == "rag.reranking":
                    valid_output = (
                        result.get("output_type") == "ranked_scores"
                        and result.get("finite") is True
                        and probe.runtime_facts.get("adapter") == "qwen3_reranker"
                    )
                else:
                    expected = "ocr_text" if capability == "document.ocr" else "transcription"
                    valid_output = (
                        result.get("output_type") == expected and result.get("output_valid") is True
                    )
                if not valid_output:
                    blockers.append("PROBE_OUTPUT_INVALID")
                gpu_uuid = probe.runtime_facts.get("gpu_uuid")
                accelerator = next(
                    (item for item in repo.accelerators(node.id) if item.device_uuid == gpu_uuid),
                    None,
                )
                if accelerator is None:
                    blockers.append("PROBED_ACCELERATOR_MISSING")
                # Only expose a coherent server-resolved binding, never echo a mismatched target.
                if not {"TARGET_IDENTITY_MISMATCH", "EVIDENCE_IDENTITY_MISMATCH"}.intersection(
                    blockers
                ):
                    binding = LabBinding(
                        **target.model_dump(),
                        compatibility_assessment_id=assessment.id,
                        runtime_probe_id=probe.id,
                        capability=capability,
                        runtime_profile_fingerprint=profile.fingerprint,
                        assessment_fingerprint=assessment.environment_fingerprint,
                        approval_evidence_fingerprint=approval.evidence_fingerprint,
                        probe_environment_fingerprint=probe.environment_fingerprint,
                        accelerator_id=accelerator.id if accelerator else None,
                    )
        return LabPreflightResponse(
            input_summary=summary,
            binding=binding,
            limits=request.limits,
            blockers=list(dict.fromkeys(blockers)),
            checks_passed=not blockers,
        )
