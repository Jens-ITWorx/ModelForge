from __future__ import annotations

import hashlib
import hmac
import json
import math
import posixpath
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modelforge_api.domain.runtime import (
    AgentRuntimeProbeComplete,
    AgentRuntimeProbeControl,
    AgentRuntimeProbeFailure,
    AgentRuntimeProbeLease,
    AgentRuntimeProbeProgress,
    CompatibilityAssessmentCreate,
    CompatibilityAssessmentResponse,
    DeploymentCandidateResponse,
    ExecutionApprovalCreate,
    ExecutionApprovalResponse,
    RuntimeEnvironmentCreate,
    RuntimeEnvironmentResponse,
    RuntimeProbeCreate,
    RuntimeProbeResponse,
    RuntimeProfileCreate,
    RuntimeProfileResponse,
)
from modelforge_api.persistence.models import (
    ComputeNode,
    DeploymentCandidate,
    ExecutionApproval,
    RuntimeCompatibilityAssessment,
    RuntimeEnvironment,
    RuntimeProbe,
    RuntimeProbeMetric,
    RuntimeProfile,
)
from modelforge_api.persistence.runtime_repository import RuntimeRepository
from modelforge_api.services.audit import AuditWriter
from modelforge_api.services.registry import RegistryConflict, RegistryError, RegistryNotFound
from modelforge_api.services.runtime_compatibility import inspect_runtime_support
from modelforge_api.services.runtime_resources import ollama_resource_failure
from modelforge_api.settings import Settings


def _canonical_hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _numeric_version(value: str | None) -> tuple[int, ...]:
    if not value:
        return ()
    parts: list[int] = []
    for part in value.split("."):
        digits = "".join(character for character in part if character.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _safe_parent(paths: list[str]) -> str:
    normalized = [path.replace("\\", "/") for path in paths]
    parent = posixpath.commonpath(normalized)
    if parent in normalized:
        parent = PurePosixPath(parent).parent.as_posix()
    if parent in {"", "."} or parent.startswith("/") or ".." in PurePosixPath(parent).parts:
        raise RegistryConflict("artifact location is not a confined registered relative path")
    return parent


def _selected_manifest_rows(
    selected_paths: list[str], rows: list[tuple[Any, Any]], locations: list[Any]
) -> list[tuple[str, Any, Any]]:
    artifacts_by_id = {artifact.id: artifact for _, artifact in rows}
    result: list[tuple[str, Any, Any]] = []
    for selected_path in selected_paths:
        candidates = [
            (location, artifacts_by_id[location.artifact_id])
            for location in locations
            if location.status == "verified"
            and location.artifact_id in artifacts_by_id
            and (
                location.relative_path == selected_path
                or location.relative_path.endswith("/" + selected_path)
            )
        ]
        if not candidates:
            continue
        exact_artifact_candidates = [
            candidate for candidate in candidates if candidate[1].filename == selected_path
        ]
        location, artifact = min(
            exact_artifact_candidates or candidates,
            key=lambda candidate: len(PurePosixPath(candidate[0].relative_path).parts),
        )
        result.append((selected_path, location, artifact))
    return result


class RuntimeService:
    def __init__(
        self,
        session: Session,
        settings: Settings,
        *,
        actor_type: str = "operator",
        actor_id: str = "local-operator",
    ) -> None:
        self.session = session
        self.settings = settings
        self.repo = RuntimeRepository(session)
        self.audit = AuditWriter(session, actor_type, actor_id)

    def _commit(self) -> None:
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise RegistryConflict("runtime identity already exists") from exc

    @staticmethod
    def environment_response(item: RuntimeEnvironment) -> RuntimeEnvironmentResponse:
        return RuntimeEnvironmentResponse.model_validate(item)

    @staticmethod
    def profile_response(item: RuntimeProfile) -> RuntimeProfileResponse:
        config = dict(item.profile_config)
        return RuntimeProfileResponse.model_validate(
            {
                "id": item.id,
                "name": item.name,
                "runtime_environment_id": item.runtime_environment_id,
                "artifact_set_id": item.artifact_set_id,
                "adapter": item.runtime_type,
                "runtime_version": item.runtime_version,
                "image_digest": item.runtime_image_digest or "",
                "artifact_sha256": item.artifact_sha256,
                "version": item.version,
                "dtype": item.dtype or "bfloat16",
                "quantization": item.quantization,
                "modality": item.modality or "embedding",
                "max_sequence_length": int(config.get("max_sequence_length", 128)),
                "batch_size": int(config.get("batch_size", 1)),
                "concurrency": item.concurrency,
                "device_policy": item.device_policy,
                "gpu_memory_policy": item.gpu_memory_policy,
                "launch_parameters": item.launch_arguments,
                "environment_variables": config.get("environment_variables", {}),
                "trust_remote_code": False,
                "network_egress": False,
                "fingerprint": item.fingerprint,
                "health_contract": item.health_contract,
                "immutable_at": item.immutable_at,
                "created_at": item.created_at,
            }
        )

    def assessment_response(
        self,
        item: RuntimeCompatibilityAssessment,
    ) -> CompatibilityAssessmentResponse:
        stale_reason: str | None = None
        profile = self.repo.profile(item.runtime_profile_id)
        node = self.repo.node(item.compute_node_id)
        environment = (
            self.repo.environment(profile.runtime_environment_id)
            if profile and profile.runtime_environment_id
            else None
        )
        if not profile or not node or not environment:
            stale_reason = "runtime provenance no longer resolves"
        else:
            current_fingerprint = _canonical_hash(
                {
                    "runtime_environment": environment.fingerprint,
                    "runtime_profile": profile.fingerprint,
                    "artifact": self._artifact_facts(item.artifact_set_id),
                    "hardware": self._hardware_facts(node),
                }
            )
            if current_fingerprint != item.environment_fingerprint:
                stale_reason = "artifact, runtime, or hardware evidence changed"
        payload = CompatibilityAssessmentResponse.model_validate(item).model_dump()
        payload["stale"] = item.stale or stale_reason is not None
        payload["stale_reason"] = item.stale_reason or stale_reason
        return CompatibilityAssessmentResponse.model_validate(payload)

    def approval_response(self, item: ExecutionApproval) -> ExecutionApprovalResponse:
        now = _now()
        stale = (
            item.status != "approved"
            or item.revoked_at is not None
            or (item.expires_at is not None and _aware(item.expires_at) <= now)
        )
        if not stale:
            stale = item.evidence_fingerprint != _canonical_hash(
                self._artifact_facts(item.artifact_set_id)
            )
        return ExecutionApprovalResponse(
            id=item.id,
            artifact_set_id=item.artifact_set_id,
            scope=item.scope,
            status=item.status,
            evidence_fingerprint=item.evidence_fingerprint,
            reason=item.reason,
            approved_by=item.approved_by,
            approved_at=item.approved_at,
            expires_at=item.expires_at,
            revoked_at=item.revoked_at,
            stale=stale,
        )

    @staticmethod
    def probe_response(item: RuntimeProbe) -> RuntimeProbeResponse:
        return RuntimeProbeResponse.model_validate(item)

    @staticmethod
    def candidate_response(item: DeploymentCandidate) -> DeploymentCandidateResponse:
        return DeploymentCandidateResponse.model_validate(item)

    def create_environment(self, request: RuntimeEnvironmentCreate) -> RuntimeEnvironmentResponse:
        payload = request.model_dump(mode="json")
        fingerprint = _canonical_hash(payload)
        existing = self.repo.environment_by_fingerprint(fingerprint)
        if existing:
            return self.environment_response(existing)
        item = self.repo.add(
            RuntimeEnvironment(
                **payload,
                fingerprint=fingerprint,
                immutable_at=_now(),
            )
        )
        self.audit.write(
            "RUNTIME_ENVIRONMENT_REGISTERED",
            "runtime_environment",
            str(item.id),
            {"adapter": item.adapter, "image_digest": item.image_digest},
        )
        self._commit()
        return self.environment_response(item)

    def environments(self) -> list[RuntimeEnvironmentResponse]:
        return [self.environment_response(item) for item in self.repo.environments()]

    def environment(self, environment_id: uuid.UUID) -> RuntimeEnvironmentResponse:
        item = self.repo.environment(environment_id)
        if not item:
            raise RegistryNotFound("runtime environment not found")
        return self.environment_response(item)

    def create_profile(self, request: RuntimeProfileCreate) -> RuntimeProfileResponse:
        environment = self.repo.environment(request.runtime_environment_id)
        artifact_set = self.repo.artifact_set(request.artifact_set_id)
        if not environment or not artifact_set:
            raise RegistryNotFound("runtime environment or artifact set not found")
        if environment.adapter not in {
            "ollama",
            "sentence_transformers",
            "qwen3_reranker",
            "transformers_trocr",
            "transformers_siglip2",
            "transformers_whisper",
            "transformers",
            "vllm",
            "llama_cpp",
            "diffusers",
            "custom",
        }:
            raise RegistryError("unsupported runtime adapter")
        rows = self.repo.set_artifacts(artifact_set.id)
        weights = [artifact for _, artifact in rows if artifact.artifact_type == "weights"]
        if environment.adapter == "ollama":
            # An Ollama set may carry projector/draft GGUF layers beside its primary weight; the
            # profile identity is the primary weight (`model.gguf`), whatever the member order.
            weights = [artifact for artifact in weights if artifact.filename == "model.gguf"]
            if len(weights) > 1:
                raise RegistryConflict("Ollama profile requires exactly one primary GGUF weight")
        weight = weights[0] if weights else None
        if not weight:
            raise RegistryConflict("runtime profile requires a weight artifact")
        if environment.adapter == "ollama":
            parameters = request.launch_parameters
            identity_keys = {"ollama_model", "ollama_manifest_digest"}
            if (request.modality != "text_generation" or request.device_policy != "cuda_required"
                or request.batch_size != 1 or request.concurrency != 1
                or not 4096 <= request.max_sequence_length <= 8192
                or not identity_keys <= set(parameters) <= identity_keys | {"ollama_think"}
                or weight.serialization_format != "gguf"
                or not re.fullmatch(r"[a-f0-9]{64}", str(parameters.get("ollama_manifest_digest", "")))
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,254}", str(parameters.get("ollama_model", "")))):
                raise RegistryConflict("Ollama requires a bounded GPU text profile and exact GGUF identity")
            think = parameters.get("ollama_think", "low")
            if not (type(think) is bool or (type(think) is str and think in {"low", "medium", "high"})):
                raise RegistryConflict("Ollama thinking mode must be a boolean or low, medium, high")
            if not re.fullmatch(
                "modelforge-" + parameters["ollama_manifest_digest"] + r"(-[a-z][a-z0-9]{0,23})?:approved",
                str(parameters["ollama_model"]),
            ):
                # The digest-derived alias, optionally with a label so that two capabilities on the
                # same model each own their own Ollama residency (one owner per alias).
                raise RegistryConflict("Ollama requires the digest-derived immutable model alias")
            if "ollama-manifest.json" not in artifact_set.selected_paths:
                raise RegistryConflict("Ollama profile requires the verified model manifest artifact")
        config = {
            "max_sequence_length": request.max_sequence_length,
            "batch_size": request.batch_size,
            "environment_variables": request.environment_variables,
        }
        health_contracts = {
            "text_generation": {
                "process": "required",
                "runtime": "required",
                "model": "functional_text_required",
                # Any chat capability on the shared Ollama; the probe expects assistant text.
                "output_type": "assistant_text",
            },
            "reranking": {
                "process": "required",
                "runtime": "required",
                "model": "functional_ranking_required",
                "capability": "rag.reranking@1",
            },
            "vision": {
                "process": "required",
                "runtime": "required",
                "model": "functional_visual_embedding_required",
                "capability": "vision.embedding@1",
            },
            "document": {
                "process": "required",
                "runtime": "required",
                "model": "functional_ocr_required",
                "capability": "document.ocr@1",
            },
            "audio": {
                "process": "required",
                "runtime": "required",
                "model": "functional_transcription_required",
                "capability": "speech.transcription@1",
            },
        }
        health_contract = health_contracts.get(
            request.modality,
            {
                "process": "required",
                "runtime": "required",
                "model": "functional_embedding_required",
                "capability": "not_routed_in_m4",
            },
        )
        payload = {
            **request.model_dump(mode="json"),
            "adapter": environment.adapter,
            "runtime_version": environment.runtime_version,
            "image_digest": environment.image_digest,
            "artifact_sha256": weight.sha256,
            "health_contract": health_contract,
        }
        fingerprint = _canonical_hash(payload)
        existing = self.repo.profile_by_fingerprint(fingerprint)
        if existing:
            return self.profile_response(existing)
        profile = self.repo.add(
            RuntimeProfile(
                name=request.name,
                runtime_environment_id=environment.id,
                artifact_set_id=artifact_set.id,
                version=1,
                runtime_type=environment.adapter,
                runtime_version=environment.runtime_version,
                runtime_image_digest=environment.image_digest,
                artifact_sha256=weight.sha256,
                quantization=request.quantization,
                context_policy={"max_sequence_length": request.max_sequence_length},
                concurrency=request.concurrency,
                gpu_memory_policy=request.gpu_memory_policy,
                launch_arguments=request.launch_parameters,
                environment_constraints={"cuda_runtime": environment.cuda_runtime_version},
                trust_remote_code=False,
                network_egress=False,
                dtype=request.dtype,
                modality=request.modality,
                device_policy=request.device_policy,
                health_contract=health_contract,
                profile_config=config,
                fingerprint=fingerprint,
                immutable_at=_now(),
            )
        )
        self.audit.write(
            "RUNTIME_PROFILE_CREATED",
            "runtime_profile",
            str(profile.id),
            {"fingerprint": fingerprint, "artifact_set_id": str(artifact_set.id)},
        )
        self._commit()
        return self.profile_response(profile)

    def profiles(self) -> list[RuntimeProfileResponse]:
        return [self.profile_response(item) for item in self.repo.profiles()]

    def profile(self, profile_id: uuid.UUID) -> RuntimeProfileResponse:
        item = self.repo.profile(profile_id)
        if not item:
            raise RegistryNotFound("runtime profile not found")
        return self.profile_response(item)

    def _artifact_facts(self, artifact_set_id: uuid.UUID) -> dict[str, Any]:
        artifact_set = self.repo.artifact_set(artifact_set_id)
        if not artifact_set:
            raise RegistryNotFound("artifact set not found")
        revision = self.repo.revision(artifact_set.revision_id)
        model = self.repo.model(revision.model_id) if revision else None
        rows = self.repo.set_artifacts(artifact_set_id)
        files = list(artifact_set.selected_paths)
        formats = sorted({artifact.serialization_format for _, artifact in rows})
        locations = self.repo.artifact_locations([artifact.id for _, artifact in rows])
        manifest_rows = _selected_manifest_rows(files, rows, locations)
        verified_location_paths = {selected_path for selected_path, _, _ in manifest_rows}
        required_complete = (
            len(files) == artifact_set.file_count
            and len(verified_location_paths) == artifact_set.file_count
            and all(member.required for member, _ in rows)
            and all(
                artifact.status == "verified"
                and not artifact.quarantined
                and artifact.verified_at is not None
                for _, artifact in rows
            )
        )
        risk = sorted(
            {
                flag
                for _, artifact in rows
                for flag in artifact.verification_details.get("risk_flags", [])
            }
        )
        tags = list(model.upstream_metadata.get("tags", [])) if model else []
        model_types = sorted(
            {tag for tag in tags if tag in {"qwen3", "bert", "llama", "mistral", "flux"}}
        )
        return {
            "artifact_set_id": str(artifact_set.id),
            "revision_id": str(artifact_set.revision_id),
            "revision_sha": revision.resolved_commit_sha if revision else None,
            "repository": model.upstream_source if model else None,
            "availability": artifact_set.availability,
            "completeness": artifact_set.completeness,
            "integrity_status": artifact_set.status,
            "security_status": artifact_set.security_status,
            "license_status": artifact_set.license_status,
            "required_complete": required_complete,
            "file_count": len(files),
            "content_blob_count": len(rows),
            "files": files,
            "verified_location_paths": sorted(verified_location_paths),
            "formats": formats,
            "risk_flags": risk,
            "model_types": model_types,
            "pipeline_tag": model.upstream_metadata.get("pipeline_tag") if model else None,
            "library_name": model.upstream_metadata.get("library_name") if model else None,
            "total_size_bytes": artifact_set.total_size_bytes,
            "remote_code_required": "remote_code" in risk,
            "pickle_present": "pickle_or_executable_serialization" in risk
            or any(name.endswith((".bin", ".pt", ".pth", ".ckpt")) for name in files),
        }

    def _hardware_facts(self, node: ComputeNode) -> dict[str, Any]:
        accelerators = self.repo.accelerators(node.id)
        gpu = accelerators[0] if accelerators else None
        return {
            "node_id": str(node.id),
            "node_key": node.key,
            "liveness": node.liveness_state,
            "enabled": node.enabled,
            "lab_eligible": node.lab_eligible,
            "hardware_fingerprint": node.hardware_fingerprint,
            "architecture": node.architecture,
            "total_ram_bytes": node.total_ram_bytes,
            "gpu": None
            if not gpu
            else {
                "uuid": gpu.device_uuid,
                "name": gpu.name,
                "compute_capability": f"{gpu.compute_capability_major}.{gpu.compute_capability_minor}",
                "total_vram_bytes": gpu.total_vram_bytes,
                "driver_version": gpu.driver_version,
                "cuda_driver_capability": gpu.cuda_version,
            },
        }

    def assess(self, request: CompatibilityAssessmentCreate) -> CompatibilityAssessmentResponse:
        profile = self.repo.profile(request.runtime_profile_id)
        node = self.repo.node(request.compute_node_id)
        if (
            not profile
            or not node
            or not profile.artifact_set_id
            or not profile.runtime_environment_id
        ):
            raise RegistryNotFound("runtime profile or compute node not found")
        environment = self.repo.environment(profile.runtime_environment_id)
        if not environment:
            raise RegistryNotFound("runtime environment not found")
        artifact = self._artifact_facts(profile.artifact_set_id)
        hardware = self._hardware_facts(node)
        blockers: list[str] = []
        warnings: list[str] = []
        files = set(artifact["files"])
        if not artifact["required_complete"] or artifact["completeness"] != "complete":
            blockers.append("ARTIFACT_INCOMPLETE")
        if artifact["integrity_status"] != "verified":
            blockers.append("ARTIFACT_NOT_VERIFIED")
        if artifact["pickle_present"]:
            blockers.append("PICKLE_EXECUTION_NOT_APPROVED")
        if artifact["remote_code_required"]:
            blockers.append("REMOTE_CODE_REQUIRED")
        if (
            node.decommissioned_at is not None
            or not node.enabled
            or node.liveness_state != "online"
            or not node.lab_eligible
        ):
            blockers.append("NODE_NOT_LAB_READY")
        if "runtime.probe.v1" not in node.agent_capabilities:
            blockers.append("RUNTIME_WORKER_CAPABILITY_MISSING")
        if not hardware["gpu"] and profile.device_policy == "cuda_required":
            blockers.append("CUDA_GPU_REQUIRED")

        rows = self.repo.set_artifacts(profile.artifact_set_id)
        locations = self.repo.artifact_locations([artifact_row.id for _, artifact_row in rows])
        target_paths = {
            selected_path
            for selected_path in files
            for location in locations
            if location.status == "verified"
            and (
                location.relative_path == selected_path
                or location.relative_path.endswith("/" + selected_path)
            )
            and (root := self.repo.storage_root(location.storage_root_id)) is not None
            and root.compute_node_id == node.id
        }
        if target_paths != set(files):
            blockers.append("VERIFIED_ARTIFACT_LOCATION_NOT_ON_TARGET_NODE")

        if profile.modality not in environment.supported_modalities:
            blockers.append("RUNTIME_MODALITY_UNSUPPORTED")
        if not set(artifact["formats"]).intersection(environment.supported_formats):
            blockers.append("RUNTIME_FORMAT_UNSUPPORTED")
        required_package = {
            "sentence_transformers": "sentence-transformers",
            "qwen3_reranker": "transformers",
            "transformers_trocr": "transformers",
            "transformers_siglip2": "transformers",
            "transformers_whisper": "transformers",
            "transformers": "transformers",
            "vllm": "vllm",
            "llama_cpp": "llama-cpp-python",
            "diffusers": "diffusers",
        }.get(environment.adapter)
        if required_package and required_package not in environment.package_versions:
            blockers.append("RUNTIME_DEPENDENCY_MISSING:" + required_package)

        gpu = hardware.get("gpu") or {}
        required_compute = str(profile.gpu_memory_policy.get("minimum_compute_capability", ""))
        if required_compute and _numeric_version(gpu.get("compute_capability")) < _numeric_version(
            required_compute
        ):
            blockers.append("GPU_COMPUTE_CAPABILITY_INCOMPATIBLE")
        if (
            profile.device_policy != "cpu_only"
            and environment.cuda_runtime_version
            and _numeric_version(gpu.get("cuda_driver_capability"))
            < _numeric_version(environment.cuda_runtime_version)
        ):
            blockers.append("CUDA_DRIVER_RUNTIME_INCOMPATIBLE")

        adapter = environment.adapter
        adapter_result = inspect_runtime_support(
            adapter,
            artifact,
            environment.supported_model_types,
        )
        blockers.extend(adapter_result.blockers)
        warnings.extend(adapter_result.warnings)

        shard_files = [name for name in files if "-of-" in name and name.endswith(".safetensors")]
        if shard_files and "model.safetensors.index.json" not in files:
            blockers.append("SHARD_INDEX_MISSING")
        if profile.quantization and not any(
            profile.quantization.lower() in name.lower() for name in files
        ):
            blockers.append("QUANTIZATION_EVIDENCE_MISSING")
        if adapter == "ollama":
            # GGUF compression and runtime/KV allocations do not support the generic multiplier.
            # Only verified weights give a static lower bound; actual residency remains unproven.
            minimum_vram = sum(
                item.size_bytes for _, item in rows
                if item.artifact_type == "weights" and item.serialization_format == "gguf"
            )
            if minimum_vram <= 0:
                blockers.append("GGUF_WEIGHT_SIZE_UNKNOWN")
            if gpu.get("total_vram_bytes") and minimum_vram >= int(gpu["total_vram_bytes"]):
                blockers.append("INSUFFICIENT_VRAM_WEIGHT_LOWER_BOUND")
            warnings.append("OLLAMA_RUNTIME_OVERHEAD_UNKNOWN_REQUIRES_PROBE")
            adapter_result.requires_probe = True
            resource_estimate = {
                "kind": "lower_bound",
                "minimum_vram_bytes": minimum_vram,
                "estimated_peak_vram_bytes": None,
                "runtime_overhead": "unknown",
                "method": "verified_gguf_weight_bytes_only",
            }
        else:
            estimated_peak = int(artifact["total_size_bytes"] * 1.5 + 1024**3)
            if gpu.get("total_vram_bytes") and estimated_peak >= int(gpu["total_vram_bytes"]):
                blockers.append("INSUFFICIENT_VRAM_ESTIMATE")
            resource_estimate = {
                "kind": "estimated",
                "estimated_peak_vram_bytes": estimated_peak,
                "method": "artifact_bytes_x_1_5_plus_1GiB_guard",
            }
        status = "blocked" if blockers else "compatible"
        if adapter_result.requires_probe and not blockers:
            status = "requires_probe"
        evidence = {
            "published_support": {
                "runtime_declared_model_types": environment.supported_model_types,
                "runtime_declared_formats": environment.supported_formats,
                "runtime_declared_modalities": environment.supported_modalities,
            },
            "locally_proven_support": False,
            "resource_estimate": resource_estimate,
        }
        environment_fingerprint = _canonical_hash(
            {
                "runtime_environment": environment.fingerprint,
                "runtime_profile": profile.fingerprint,
                "artifact": artifact,
                "hardware": hardware,
            }
        )
        assessment = self.repo.add(
            RuntimeCompatibilityAssessment(
                artifact_set_id=profile.artifact_set_id,
                runtime_profile_id=profile.id,
                compute_node_id=node.id,
                adapter=adapter,
                runtime_version=environment.runtime_version,
                status=status,
                static_result={"result": status, "checks": len(blockers) + 1},
                evidence=evidence,
                blockers=blockers,
                warnings=warnings,
                required_approvals=["lab_execution"],
                hardware_facts=hardware,
                artifact_facts=artifact,
                environment_fingerprint=environment_fingerprint,
                stale=False,
            )
        )
        self.audit.write(
            "COMPATIBILITY_BLOCKED" if blockers else "COMPATIBILITY_ASSESSED",
            "runtime_compatibility_assessment",
            str(assessment.id),
            {"status": status, "blockers": blockers, "adapter": adapter},
            outcome="blocked" if blockers else "success",
        )
        self._commit()
        return self.assessment_response(assessment)

    def assessments(
        self,
        *,
        artifact_set_id: uuid.UUID | None = None,
        model_id: uuid.UUID | None = None,
        compute_node_id: uuid.UUID | None = None,
        runtime_profile_id: uuid.UUID | None = None,
        status: str | None = None,
    ) -> list[CompatibilityAssessmentResponse]:
        results: list[CompatibilityAssessmentResponse] = []
        for item in self.repo.assessments():
            artifact_set = self.repo.artifact_set(item.artifact_set_id)
            revision = self.repo.revision(artifact_set.revision_id) if artifact_set else None
            if artifact_set_id and item.artifact_set_id != artifact_set_id:
                continue
            if model_id and (not revision or revision.model_id != model_id):
                continue
            if compute_node_id and item.compute_node_id != compute_node_id:
                continue
            if runtime_profile_id and item.runtime_profile_id != runtime_profile_id:
                continue
            if status and item.status != status:
                continue
            results.append(self.assessment_response(item))
        return results

    def assessment(self, assessment_id: uuid.UUID) -> CompatibilityAssessmentResponse:
        item = self.repo.assessment(assessment_id)
        if not item:
            raise RegistryNotFound("compatibility assessment not found")
        return self.assessment_response(item)

    def approve(
        self, artifact_set_id: uuid.UUID, request: ExecutionApprovalCreate
    ) -> ExecutionApprovalResponse:
        facts = self._artifact_facts(artifact_set_id)
        blockers = []
        if not facts["required_complete"] or facts["integrity_status"] != "verified":
            blockers.append("ARTIFACT_NOT_VERIFIED")
        if facts["pickle_present"]:
            blockers.append("PICKLE_PRESENT")
        if facts["remote_code_required"]:
            blockers.append("REMOTE_CODE_REQUIRED")
        if blockers:
            self.audit.write(
                "LAB_EXECUTION_APPROVAL_BLOCKED",
                "artifact_set",
                str(artifact_set_id),
                {"blockers": blockers},
                outcome="blocked",
            )
            self._commit()
            raise RegistryConflict(
                "artifact set cannot be approved for lab execution", {"blockers": blockers}
            )
        approval = self.repo.add(
            ExecutionApproval(
                artifact_set_id=artifact_set_id,
                scope=request.scope,
                status="approved",
                evidence_fingerprint=_canonical_hash(facts),
                reason=request.reason,
                approved_by=request.approved_by,
                approved_at=_now(),
                expires_at=request.expires_at,
            )
        )
        self.audit.write(
            "LAB_EXECUTION_APPROVED",
            "execution_approval",
            str(approval.id),
            {"artifact_set_id": str(artifact_set_id), "production": False},
        )
        self._commit()
        return self.approval_response(approval)

    def approvals(
        self, artifact_set_id: uuid.UUID | None = None
    ) -> list[ExecutionApprovalResponse]:
        return [self.approval_response(item) for item in self.repo.approvals(artifact_set_id)]

    def create_probe(self, request: RuntimeProbeCreate) -> RuntimeProbeResponse:
        assessment = self.repo.assessment(request.compatibility_assessment_id)
        approval = self.repo.approval(request.execution_approval_id)
        if not assessment or not approval:
            raise RegistryNotFound("assessment or execution approval not found")
        if self.assessment_response(assessment).stale or assessment.status in {
            "blocked",
            "incompatible",
            "unknown",
        }:
            raise RegistryConflict("compatibility assessment does not allow a probe")
        if approval.artifact_set_id != assessment.artifact_set_id:
            raise RegistryConflict("execution approval belongs to another artifact set")
        approval_response = self.approval_response(approval)
        if approval_response.stale or approval.scope != "lab_execution":
            raise RegistryConflict("valid LAB execution approval is required")
        current_facts = self._artifact_facts(assessment.artifact_set_id)
        if approval.evidence_fingerprint != _canonical_hash(current_facts):
            raise RegistryConflict("execution approval is stale for current artifact evidence")
        node = self.repo.node(assessment.compute_node_id)
        if not node or "runtime.probe.v1" not in node.agent_capabilities:
            raise RegistryConflict("target node does not advertise runtime.probe.v1")
        key = _canonical_hash(
            {
                "assessment": str(assessment.id),
                "approval": str(approval.id),
                "input": request.input_text,
            }
        )
        existing = self.repo.probe_by_key(key)
        if existing:
            return self.probe_response(existing)
        probe = self.repo.add(
            RuntimeProbe(
                artifact_set_id=assessment.artifact_set_id,
                runtime_profile_id=assessment.runtime_profile_id,
                compute_node_id=assessment.compute_node_id,
                compatibility_assessment_id=assessment.id,
                execution_approval_id=approval.id,
                status="queued",
                phase="queued",
                probe_input=request.input_text,
                idempotency_key=key,
                attempt_count=0,
                environment_fingerprint=assessment.environment_fingerprint,
            )
        )
        self.audit.write(
            "RUNTIME_PROBE_QUEUED",
            "runtime_probe",
            str(probe.id),
            {"node_id": str(probe.compute_node_id), "production": False},
        )
        self._commit()
        return self.probe_response(probe)

    def probes(self) -> list[RuntimeProbeResponse]:
        return [self.probe_response(item) for item in self.repo.probes()]

    def probe(self, probe_id: uuid.UUID) -> RuntimeProbeResponse:
        item = self.repo.probe(probe_id)
        if not item:
            raise RegistryNotFound("runtime probe not found")
        return self.probe_response(item)

    def cancel(self, probe_id: uuid.UUID) -> RuntimeProbeResponse:
        probe = self.repo.probe(probe_id)
        if not probe:
            raise RegistryNotFound("runtime probe not found")
        if probe.status in {"completed", "failed", "cancelled"}:
            return self.probe_response(probe)
        probe.cancel_requested = True
        if probe.status == "queued":
            probe.status = "cancelled"
            probe.phase = "cancelled"
            probe.finished_at = _now()
        self.audit.write("RUNTIME_PROBE_CANCELLED", "runtime_probe", str(probe.id), {})
        self._commit()
        return self.probe_response(probe)

    def claim_next(self, node: ComputeNode) -> AgentRuntimeProbeLease | None:
        now = _now()
        probe = self.repo.claimable_probe(node.id, now)
        if not probe:
            return None
        assessment = self.repo.assessment(probe.compatibility_assessment_id)
        approval = self.repo.approval(probe.execution_approval_id)
        profile = self.repo.profile(probe.runtime_profile_id)
        if not assessment or not approval or not profile or not profile.runtime_environment_id:
            raise RegistryConflict("runtime probe provenance is incomplete")
        environment = self.repo.environment(profile.runtime_environment_id)
        if not environment:
            raise RegistryConflict("runtime environment is missing")
        if self.approval_response(approval).stale:
            raise RegistryConflict("runtime probe approval expired or was revoked")
        rows = self.repo.set_artifacts(probe.artifact_set_id)
        locations = self.repo.artifact_locations([artifact.id for _, artifact in rows])
        artifact_set = self.repo.artifact_set(probe.artifact_set_id)
        if not artifact_set:
            raise RegistryConflict("runtime probe artifact set disappeared")
        manifest_rows = _selected_manifest_rows(artifact_set.selected_paths, rows, locations)
        if len(manifest_rows) != len(artifact_set.selected_paths):
            raise RegistryConflict("runtime probe requires one location for every selected path")
        roots = {location.storage_root_id for _, location, _ in manifest_rows}
        if len(roots) != 1:
            raise RegistryConflict("artifact set locations span multiple storage roots")
        root = self.repo.storage_root(roots.pop())
        if not root or root.compute_node_id != node.id:
            raise RegistryConflict("artifact location does not belong to target node")
        relative_parent = _safe_parent([location.relative_path for _, location, _ in manifest_rows])
        token = secrets.token_urlsafe(32)
        probe.status = "preparing"
        probe.phase = "preparing"
        probe.attempt_count += 1
        probe.lease_token_hash = hashlib.sha256(token.encode()).hexdigest()
        probe.lease_expires_at = now + timedelta(minutes=30)
        probe.started_at = probe.started_at or now
        probe.logs_reference = (
            f"runtime-worker://{node.id}/{probe.id}/attempt/{probe.attempt_count}"
        )
        self.audit.write(
            "RUNTIME_PROBE_STARTED",
            "runtime_probe",
            str(probe.id),
            {"attempt": probe.attempt_count, "node_id": str(node.id)},
        )
        self._commit()
        revision = self.repo.revision(artifact_set.revision_id)
        if not revision:
            raise RegistryConflict("runtime probe revision disappeared")
        return AgentRuntimeProbeLease(
            probe_id=probe.id,
            lease_token=token,
            lease_expires_at=probe.lease_expires_at,
            artifact_set_id=probe.artifact_set_id,
            revision_sha=revision.resolved_commit_sha,
            artifact_root=self.settings.runtime_artifact_root,
            artifact_relative_path=relative_parent,
            expected_manifest={
                "artifact_set_id": str(probe.artifact_set_id),
                "revision_sha": revision.resolved_commit_sha,
                "files": [
                    {
                        "path": selected_path,
                        "sha256": artifact.sha256,
                        "size_bytes": artifact.size_bytes,
                    }
                    for selected_path, _, artifact in manifest_rows
                ],
            },
            runtime_profile=self.profile_response(profile).model_dump(mode="json"),
            runtime_environment=self.environment_response(environment).model_dump(mode="json"),
            probe_input="ModelForge runtime compatibility probe",
        )

    @staticmethod
    def _assert_lease(probe: RuntimeProbe, node: ComputeNode, lease_token: str) -> None:
        if probe.compute_node_id != node.id:
            raise RegistryConflict("runtime probe belongs to another node")
        digest = hashlib.sha256(lease_token.encode()).hexdigest()
        if not probe.lease_token_hash or not hmac.compare_digest(digest, probe.lease_token_hash):
            raise RegistryConflict("runtime probe lease is invalid")
        if not probe.lease_expires_at or _aware(probe.lease_expires_at) <= _now():
            raise RegistryConflict("runtime probe lease expired")

    def progress(
        self,
        probe_id: uuid.UUID,
        node: ComputeNode,
        request: AgentRuntimeProbeProgress,
    ) -> AgentRuntimeProbeControl:
        probe = self.repo.probe(probe_id)
        if not probe:
            raise RegistryNotFound("runtime probe not found")
        self._assert_lease(probe, node, request.lease_token)
        probe.status = request.status
        probe.phase = request.status
        probe.lease_expires_at = _now() + timedelta(minutes=30)
        self._commit()
        return AgentRuntimeProbeControl(
            accepted=True,
            cancel_requested=probe.cancel_requested,
            lease_expires_at=probe.lease_expires_at,
        )

    def complete(
        self,
        probe_id: uuid.UUID,
        node: ComputeNode,
        request: AgentRuntimeProbeComplete,
    ) -> RuntimeProbeResponse:
        probe = self.repo.probe(probe_id)
        if not probe:
            raise RegistryNotFound("runtime probe not found")
        self._assert_lease(probe, node, request.lease_token)
        if probe.cancel_requested:
            probe.status = "cancelled"
            probe.phase = "cancelled"
            probe.finished_at = _now()
            probe.lease_token_hash = None
            probe.lease_expires_at = None
            self.audit.write("RUNTIME_PROBE_CANCELLED", "runtime_probe", str(probe.id), {})
            self._commit()
            return self.probe_response(probe)
        health = request.health_result
        inference = request.inference_result
        unload = request.unload_result
        profile = self.repo.profile(probe.runtime_profile_id)
        environment = (
            self.repo.environment(profile.runtime_environment_id)
            if profile is not None and profile.runtime_environment_id is not None
            else None
        )
        reranking_probe = bool(
            profile is not None
            and environment is not None
            and (profile.modality == "reranking" or environment.adapter == "qwen3_reranker")
        )
        modality_probe = profile.modality if profile is not None else None
        if reranking_probe:
            score = inference.get("score")
            output_valid = (
                inference.get("output_type") == "ranked_scores"
                and inference.get("finite") is True
                and int(inference.get("count", 0)) > 0
                and isinstance(score, float | int)
                and math.isfinite(float(score))
            )
        elif modality_probe == "text_generation":
            output_valid = (
                environment is not None and environment.adapter == "ollama"
                and inference.get("output_type") == "assistant_text"
                and inference.get("output_valid") is True
            )
        elif modality_probe == "document":
            output_valid = (
                inference.get("output_type") == "ocr_text" and inference.get("output_valid") is True
            )
        elif modality_probe == "audio":
            output_valid = (
                inference.get("output_type") == "transcription"
                and inference.get("output_valid") is True
            )
        else:
            output_valid = (
                inference.get("finite") is True and int(inference.get("dimension", 0)) > 0
            )
        failure_code: str | None = None
        health_layers = (
            ("process", "runtime", "model", "capability")
            if reranking_probe or modality_probe in {"document", "vision", "audio", "text_generation"}
            else (
                "process",
                "runtime",
                "model",
            )
        )
        if not all(health.get(layer) == "healthy" for layer in health_layers):
            failure_code = "HEALTHCHECK_FAILED"
        elif not output_valid:
            failure_code = "INVALID_OUTPUT"
        elif unload.get("reclaimed") is not True:
            failure_code = "GPU_MEMORY_NOT_RECLAIMED"
        elif request.runtime_facts.get("offline_local_only") is not True:
            failure_code = "OFFLINE_LOAD_VIOLATION"
        elif environment is not None and environment.adapter == "ollama" and profile is not None:
            if (request.load_result.get("status") != "passed"
                or inference.get("status") != "passed"):
                failure_code = "OLLAMA_RESOURCE_EVIDENCE_INVALID"
            else:
                failure_code = ollama_resource_failure(
                    request.measured_resources, request.runtime_facts, unload,
                    gpu=self._hardware_facts(node).get("gpu"),
                    max_sequence_length=profile.profile_config.get("max_sequence_length", 0),
                )
        if failure_code:
            probe.status = "failed"
            probe.phase = "failed"
            probe.failure_code = failure_code
            probe.failure_message = "runtime probe completion evidence did not pass required gates"
            probe.load_result = request.load_result
            probe.health_result = health
            probe.inference_result = inference
            probe.unload_result = unload
            probe.measured_resources = request.measured_resources
            probe.runtime_facts = request.runtime_facts
            probe.finished_at = _now()
            probe.lease_token_hash = None
            probe.lease_expires_at = None
            self.audit.write(
                "RUNTIME_HEALTH_FAILED",
                "runtime_probe",
                str(probe.id),
                {"failure_code": failure_code},
                outcome="failed",
            )
            self._commit()
            return self.probe_response(probe)
        probe.status = "completed"
        probe.phase = "completed"
        probe.load_result = request.load_result
        probe.health_result = health
        probe.inference_result = inference
        probe.unload_result = unload
        probe.measured_resources = request.measured_resources
        probe.runtime_facts = request.runtime_facts
        probe.environment_fingerprint = request.environment_fingerprint
        probe.failure_code = None
        probe.failure_message = None
        probe.finished_at = _now()
        probe.lease_token_hash = None
        probe.lease_expires_at = None
        for phase, values in request.measured_resources.get("samples", {}).items():
            self.repo.add(
                RuntimeProbeMetric(
                    runtime_probe_id=probe.id,
                    phase=phase,
                    measurement_type="gpu_runtime",
                    source="nvml",
                    values=values,
                    observed_at=_now(),
                )
            )
        candidate = self.repo.candidate_for_probe(probe.id)
        profile = self.repo.profile(probe.runtime_profile_id)
        if not candidate:
            candidate = self.repo.add(
                DeploymentCandidate(
                    artifact_set_id=probe.artifact_set_id,
                    runtime_profile_id=probe.runtime_profile_id,
                    compute_node_id=probe.compute_node_id,
                    compatibility_assessment_id=probe.compatibility_assessment_id,
                    runtime_probe_id=probe.id,
                    channel="lab",
                    status="lab_ready",
                    production=False,
                    health_contract=profile.health_contract if profile else {},
                    measured_resources=request.measured_resources,
                )
            )
        self.audit.write(
            "MODEL_LOAD_SUCCEEDED", "runtime_probe", str(probe.id), request.load_result
        )
        self.audit.write("RUNTIME_HEALTH_PASSED", "runtime_probe", str(probe.id), health)
        self.audit.write("MODEL_UNLOADED", "runtime_probe", str(probe.id), unload)
        self.audit.write(
            "RUNTIME_PROBE_COMPLETED", "runtime_probe", str(probe.id), {"production": False}
        )
        self.audit.write(
            "DEPLOYMENT_CANDIDATE_CREATED",
            "deployment_candidate",
            str(candidate.id),
            {"status": "lab_ready", "production": False},
        )
        self._commit()
        return self.probe_response(probe)

    def fail(
        self,
        probe_id: uuid.UUID,
        node: ComputeNode,
        request: AgentRuntimeProbeFailure,
    ) -> RuntimeProbeResponse:
        probe = self.repo.probe(probe_id)
        if not probe:
            raise RegistryNotFound("runtime probe not found")
        self._assert_lease(probe, node, request.lease_token)
        cancelled = request.failure_code == "CANCELLED"
        probe.status = "cancelled" if cancelled else "failed"
        probe.phase = "cancelled" if cancelled else "failed"
        probe.failure_code = request.failure_code
        probe.failure_message = request.failure_message
        probe.runtime_facts = {"failure_details": request.details}
        probe.finished_at = _now()
        probe.lease_token_hash = None
        probe.lease_expires_at = None
        self.audit.write(
            "RUNTIME_PROBE_CANCELLED" if cancelled else "MODEL_LOAD_FAILED",
            "runtime_probe",
            str(probe.id),
            {"failure_code": request.failure_code},
            outcome="failed",
        )
        self._commit()
        return self.probe_response(probe)

    def candidates(self) -> list[DeploymentCandidateResponse]:
        return [self.candidate_response(item) for item in self.repo.candidates()]

    def candidate(self, candidate_id: uuid.UUID) -> DeploymentCandidateResponse:
        item = self.repo.candidate(candidate_id)
        if not item:
            raise RegistryNotFound("deployment candidate not found")
        return self.candidate_response(item)
