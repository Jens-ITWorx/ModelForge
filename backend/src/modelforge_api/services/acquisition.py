from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.domain.acquisition import (
    AgentArtifactJobFile,
    AgentArtifactJobLease,
    AgentJobComplete,
    AgentJobControl,
    AgentJobFailure,
    AgentJobProgress,
    ArtifactJobResponse,
    ArtifactSetResponse,
    DiscoveryCandidate,
    DiscoverySearchRequest,
    DownloadPlanCreate,
    DownloadPlanFileResponse,
    DownloadPlanResponse,
    UpstreamFileResponse,
    UpstreamSnapshotResponse,
)
from modelforge_api.domain.enums import ArtifactStatus, NodeLiveness
from modelforge_api.persistence.acquisition_repository import AcquisitionRepository
from modelforge_api.persistence.models import (
    ArtifactInspection,
    ArtifactJob,
    ArtifactJobAttempt,
    ArtifactLocation,
    ArtifactSet,
    ArtifactSetMember,
    ComputeNode,
    DownloadPlan,
    DownloadPlanFile,
    Model,
    ModelArtifact,
    ModelRevision,
    StorageRoot,
    UpstreamFile,
    UpstreamSnapshot,
)
from modelforge_api.providers.huggingface import (
    HuggingFaceProvider,
    HuggingFaceProviderError,
    ProviderFile,
)
from modelforge_api.services.audit import AuditWriter
from modelforge_api.services.registry import RegistryConflict, RegistryNotFound, RegistryService
from modelforge_api.settings import Settings


class AcquisitionError(RegistryConflict):
    code = "acquisition_error"


class ProviderBoundaryError(AcquisitionError):
    status_code = 502


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _canonical_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _safe_key(repository_id: str) -> str:
    return repository_id.lower().replace("/", "--").replace("_", "-")[:120]


def _select_artifact_files(files: list[ProviderFile]) -> tuple[str, str, list[ProviderFile]]:
    safe_weights = [
        item for item in files if item.role == "weights" and item.file_format == "safetensors"
    ]
    gguf_weights = [item for item in files if item.role == "weights" and item.file_format == "gguf"]
    other_weights = [
        item
        for item in files
        if item.role == "weights" and item not in safe_weights and item not in gguf_weights
    ]
    support = [
        item
        for item in files
        if item.role in {"configuration", "tokenizer", "weight_index"}
        and "remote_code" not in item.risk_flags
    ]
    if safe_weights:
        return (
            "safetensors-default",
            "Safetensors files were preferred; duplicate pickle/GGUF weight variants were excluded.",
            sorted(safe_weights + support, key=lambda item: item.path),
        )
    if gguf_weights:
        return (
            "gguf-default",
            "No safetensors were advertised; the GGUF variant was selected without pickle weights.",
            sorted(gguf_weights + support, key=lambda item: item.path),
        )
    return (
        "upstream-default",
        "No safe tensor variant was advertised; upstream weights retain explicit risk flags.",
        sorted(other_weights + support, key=lambda item: item.path),
    )


class AcquisitionService:
    def __init__(
        self,
        session: Session,
        settings: Settings,
        provider: HuggingFaceProvider,
        *,
        actor_type: str = "operator",
        actor_id: str = "local-operator",
        credential_configured: bool | Callable[[], bool] | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.provider = provider
        self._credential_configured = bool(settings.hf_token) if credential_configured is None else credential_configured
        self.repo = AcquisitionRepository(session)
        self.audit = AuditWriter(session, actor_type, actor_id)

    @property
    def credential_configured(self) -> bool:
        value = self._credential_configured
        return value() if callable(value) else value

    def _commit(self) -> None:
        self.session.commit()

    def search(self, request: DiscoverySearchRequest) -> list[DiscoveryCandidate]:
        try:
            results = self.provider.search(
                request.query,
                limit=request.limit,
                sort=request.sort,
                pipeline_tag=request.pipeline_tag,
            )
        except HuggingFaceProviderError as exc:
            raise ProviderBoundaryError(str(exc), {"provider_code": exc.code}) from exc
        sources = {
            item.upstream_source: item.id
            for item in self.session.scalars(
                select(Model).where(Model.source_type == "huggingface")
            )
        }
        response: list[DiscoveryCandidate] = []
        for item in results:
            repository_id = str(item["repository_id"])
            response.append(
                DiscoveryCandidate(
                    **item,
                    matched_model_id=sources.get(repository_id),
                    upstream_facts={
                        "source": "huggingface_hub.list_models",
                        "pipeline_tag": item.get("pipeline_tag"),
                        "tags": item.get("tags", []),
                    },
                    local_interpretation={
                        "candidate_only": True,
                        "approval": "not_evaluated",
                        "hardware_compatibility": "not_measured",
                    },
                )
            )
        self.audit.write(
            "HF_DISCOVERY_SEARCHED",
            "upstream_provider",
            "huggingface",
            {"query": request.query, "result_count": len(response)},
        )
        self._commit()
        return response

    def refresh_model(self, model_id: uuid.UUID, revision: str) -> UpstreamSnapshotResponse:
        model = self.session.get(Model, model_id)
        if not model:
            raise RegistryNotFound("model not found")
        if model.source_type != "huggingface":
            raise AcquisitionError("only Hugging Face models can use this provider boundary")
        try:
            source = self.provider.snapshot(model.upstream_source, revision)
        except HuggingFaceProviderError as exc:
            self.audit.write(
                "HF_METADATA_REFRESH_FAILED",
                "model",
                str(model.id),
                {"provider_code": exc.code, "access_state": exc.access_state},
                outcome="blocked",
            )
            self._commit()
            raise ProviderBoundaryError(
                str(exc), {"provider_code": exc.code, "access_state": exc.access_state}
            ) from exc
        now = _utcnow()
        snapshot = self.repo.add(
            UpstreamSnapshot(
                model_id=model.id,
                provider="huggingface",
                repository_id=source.repository_id,
                requested_revision=revision,
                resolved_commit_sha=source.resolved_commit_sha,
                access_state=source.access_state,
                metadata_snapshot=source.metadata,
                card_metadata=source.card_metadata,
                security_metadata=source.security_metadata,
                source_updated_at=source.source_updated_at,
                observed_at=now,
                stale_after=now + timedelta(seconds=self.settings.hf_snapshot_ttl_seconds),
            )
        )
        for item in source.files:
            self.repo.add(
                UpstreamFile(
                    snapshot_id=snapshot.id,
                    path=item.path,
                    size_bytes=item.size_bytes,
                    blob_id=item.blob_id,
                    upstream_sha256=item.upstream_sha256,
                    file_format=item.file_format,
                    role=item.role,
                    risk_flags=list(item.risk_flags),
                    metadata_snapshot=item.metadata,
                )
            )
        existing_revision = self.session.scalar(
            select(ModelRevision).where(
                ModelRevision.model_id == model.id,
                ModelRevision.resolved_commit_sha == source.resolved_commit_sha,
            )
        )
        exact_revision = existing_revision or self.repo.add(
            ModelRevision(
                model_id=model.id,
                upstream_revision=revision,
                resolved_commit_sha=source.resolved_commit_sha,
                metadata_snapshot={
                    "upstream_snapshot_id": str(snapshot.id),
                    "provider": "huggingface",
                    "observed_at": now.isoformat(),
                },
                discovered_at=now,
                immutable_at=now,
            )
        )
        variant, reason, selected = _select_artifact_files(list(source.files))
        artifact_set = self.repo.artifact_set_for_variant(exact_revision.id, variant)
        if artifact_set is None and selected:
            missing_sizes = [item.path for item in selected if item.size_bytes is None]
            artifact_set = self.repo.add(
                ArtifactSet(
                    revision_id=exact_revision.id,
                    snapshot_id=snapshot.id,
                    variant_key=variant,
                    label=variant.replace("-", " ").title(),
                    selection_reason=reason,
                    selected_paths=[item.path for item in selected],
                    total_size_bytes=sum(item.size_bytes or 0 for item in selected),
                    file_count=len(selected),
                    availability="remote",
                    status="remote",
                    completeness="incomplete_metadata" if missing_sizes else "planned",
                    security_status="risk_detected"
                    if any(item.risk_flags for item in selected)
                    else "unverified",
                    license_status="captured_unreviewed"
                    if source.card_metadata.get("license")
                    else "unknown",
                    immutable_at=now,
                )
            )
        model.upstream_metadata = source.metadata | {
            "resolved_commit_sha": source.resolved_commit_sha,
            "latest_snapshot_id": str(snapshot.id),
            "metadata_observed_at": now.isoformat(),
        }
        model.license_metadata = {
            "status": "captured_unreviewed" if source.card_metadata.get("license") else "unknown",
            "declared": source.card_metadata.get("license"),
            "source": "huggingface_model_card",
            "approval": "not_evaluated",
        }
        model.interpretation_metadata = model.interpretation_metadata | {
            "discovery_interpretation": {
                "pipeline_tag": source.metadata.get("pipeline_tag"),
                "safe_default_variant": variant if selected else None,
                "hardware_compatibility": "not_measured",
                "evidence_status": "upstream_metadata_only",
            }
        }
        self.audit.write(
            "HF_METADATA_REFRESHED",
            "model",
            str(model.id),
            {
                "snapshot_id": str(snapshot.id),
                "resolved_commit_sha": source.resolved_commit_sha,
                "file_count": len(source.files),
                "artifact_set_id": str(artifact_set.id) if artifact_set else None,
            },
        )
        self.audit.write(
            "REVISION_RESOLVED",
            "model_revision",
            str(exact_revision.id),
            {
                "requested_revision": revision,
                "resolved_commit_sha": source.resolved_commit_sha,
                "new_revision": existing_revision is None,
            },
        )
        self._commit()
        return self.snapshot_response(snapshot.id)

    def snapshot_response(self, snapshot_id: uuid.UUID) -> UpstreamSnapshotResponse:
        snapshot = self.repo.snapshot(snapshot_id)
        if not snapshot:
            raise RegistryNotFound("upstream snapshot not found")
        return UpstreamSnapshotResponse(
            id=snapshot.id,
            model_id=snapshot.model_id,
            provider=snapshot.provider,
            repository_id=snapshot.repository_id,
            requested_revision=snapshot.requested_revision,
            resolved_commit_sha=snapshot.resolved_commit_sha,
            access_state=snapshot.access_state,
            metadata_snapshot=snapshot.metadata_snapshot,
            card_metadata=snapshot.card_metadata,
            security_metadata=snapshot.security_metadata,
            source_updated_at=snapshot.source_updated_at,
            observed_at=snapshot.observed_at,
            stale=_aware(snapshot.stale_after) <= _utcnow(),
            stale_after=snapshot.stale_after,
            files=[
                UpstreamFileResponse.model_validate(item) for item in self.repo.files(snapshot.id)
            ],
        )

    def latest_snapshot(self, model_id: uuid.UUID) -> UpstreamSnapshotResponse:
        if not self.session.get(Model, model_id):
            raise RegistryNotFound("model not found")
        snapshot = self.repo.latest_snapshot(model_id)
        if not snapshot:
            raise RegistryNotFound("model has no upstream metadata snapshot")
        return self.snapshot_response(snapshot.id)

    def artifact_sets(self, revision_id: uuid.UUID) -> list[ArtifactSetResponse]:
        if not self.session.get(ModelRevision, revision_id):
            raise RegistryNotFound("model revision not found")
        return [
            ArtifactSetResponse.model_validate(item)
            for item in self.repo.artifact_sets(revision_id)
        ]

    def create_plan(self, request: DownloadPlanCreate) -> DownloadPlanResponse:
        artifact_set = self.repo.artifact_set(request.artifact_set_id)
        root = self.session.get(StorageRoot, request.storage_root_id)
        node = self.session.get(ComputeNode, request.compute_node_id)
        if not artifact_set:
            raise RegistryNotFound("artifact set not found")
        if not root:
            raise RegistryNotFound("storage root not found")
        if not node:
            raise RegistryNotFound("compute node not found")
        if root.compute_node_id != node.id:
            raise AcquisitionError("storage root belongs to a different compute node")
        if not root.agent_path:
            raise AcquisitionError("storage root has no node-agent path mapping")
        if (
            node.decommissioned_at is not None
            or not node.enabled
            or node.liveness_state != NodeLiveness.ONLINE
        ):
            raise AcquisitionError("target compute node is not online and enabled")
        if "artifact.acquire.v1" not in node.agent_capabilities:
            raise AcquisitionError("target agent does not advertise artifact.acquire.v1")
        snapshot = self.repo.snapshot(artifact_set.snapshot_id)
        revision = self.session.get(ModelRevision, artifact_set.revision_id)
        if not snapshot or not revision:
            raise AcquisitionError("artifact set provenance is incomplete")
        if snapshot.access_state != "public" and not self.credential_configured:
            raise AcquisitionError(
                f"repository access is {snapshot.access_state}; Hugging Face authentication is required"
            )
        source_files = {item.path: item for item in self.repo.files(snapshot.id)}
        files = [source_files[path] for path in artifact_set.selected_paths if path in source_files]
        if len(files) != artifact_set.file_count or any(item.size_bytes is None for item in files):
            raise AcquisitionError("artifact set has incomplete file-size metadata")
        decision = RegistryService.capacity_decision(root, artifact_set.total_size_bytes)
        if not decision.allowed:
            self.audit.write(
                "DOWNLOAD_PLAN_BLOCKED",
                "artifact_set",
                str(artifact_set.id),
                decision.model_dump(mode="json"),
                outcome="blocked",
            )
            self._commit()
            raise AcquisitionError(decision.reason, decision.model_dump(mode="json"))
        now = _utcnow()
        payload = {
            "artifact_set_id": str(artifact_set.id),
            "repository_id": snapshot.repository_id,
            "resolved_commit_sha": revision.resolved_commit_sha,
            "compute_node_id": str(node.id),
            "storage_root_id": str(root.id),
            "target_root": root.agent_path,
            "files": [
                {
                    "path": item.path,
                    "size_bytes": item.size_bytes,
                    "upstream_sha256": item.upstream_sha256,
                    "file_format": item.file_format,
                    "role": item.role,
                    "risk_flags": item.risk_flags,
                }
                for item in files
            ],
        }
        key = _canonical_hash(payload)
        existing = self.repo.plan_by_key(key)
        if existing:
            return self.plan_response(existing.id)
        preflight = {
            "capacity": decision.model_dump(mode="json"),
            "node_liveness": node.liveness_state,
            "agent_capability": "artifact.acquire.v1",
            "storage_agent_path": root.agent_path,
            "exact_revision": True,
            "trust_remote_code": False,
        }
        plan = self.repo.add(
            DownloadPlan(
                artifact_set_id=artifact_set.id,
                compute_node_id=node.id,
                storage_root_id=root.id,
                repository_id=snapshot.repository_id,
                resolved_commit_sha=revision.resolved_commit_sha,
                total_size_bytes=artifact_set.total_size_bytes,
                file_count=len(files),
                status="planned",
                idempotency_key=key,
                preflight=preflight,
                immutable_payload=payload,
                planned_at=now,
                expires_at=now + timedelta(seconds=request.expires_in_seconds),
                immutable_at=now,
            )
        )
        for ordinal, item in enumerate(files):
            self.repo.add(
                DownloadPlanFile(
                    plan_id=plan.id,
                    ordinal=ordinal,
                    path=item.path,
                    size_bytes=int(item.size_bytes or 0),
                    upstream_sha256=item.upstream_sha256,
                    file_format=item.file_format,
                    role=item.role,
                    risk_flags=item.risk_flags,
                )
            )
        self.audit.write(
            "DOWNLOAD_PLAN_CREATED",
            "download_plan",
            str(plan.id),
            {"idempotency_key": key, "total_size_bytes": plan.total_size_bytes},
        )
        self._commit()
        return self.plan_response(plan.id)

    def approve_plan(self, plan_id: uuid.UUID) -> DownloadPlanResponse:
        plan = self.repo.plan(plan_id)
        if not plan:
            raise RegistryNotFound("download plan not found")
        if plan.status == "ready":
            return self.plan_response(plan.id)
        if plan.status != "planned":
            raise AcquisitionError("only a planned download plan can be approved")
        if _aware(plan.expires_at) <= _utcnow():
            plan.status = "stale"
            self._commit()
            raise AcquisitionError("download plan is stale; create a new immutable plan")
        artifact_set = self.repo.artifact_set(plan.artifact_set_id)
        if not artifact_set:
            raise AcquisitionError("download plan lost its artifact set")
        if artifact_set.security_status == "risk_detected":
            self.audit.write(
                "DOWNLOAD_PLAN_APPROVAL_BLOCKED",
                "download_plan",
                str(plan.id),
                {"reason": "artifact selection contains blocked security risks"},
                outcome="blocked",
            )
            self._commit()
            raise AcquisitionError("artifact selection contains blocked security risks")
        plan.status = "ready"
        artifact_set.status = "ready"
        self.audit.write(
            "DOWNLOAD_PLAN_APPROVED",
            "download_plan",
            str(plan.id),
            {
                "resolved_commit_sha": plan.resolved_commit_sha,
                "file_count": plan.file_count,
                "security_preflight": "passed",
            },
        )
        self._commit()
        return self.plan_response(plan.id)

    def plan_response(self, plan_id: uuid.UUID) -> DownloadPlanResponse:
        plan = self.repo.plan(plan_id)
        if not plan:
            raise RegistryNotFound("download plan not found")
        return DownloadPlanResponse(
            **{
                name: getattr(plan, name)
                for name in DownloadPlanResponse.model_fields
                if name not in {"files", "stale"}
            },
            stale=_aware(plan.expires_at) <= _utcnow(),
            files=[
                DownloadPlanFileResponse.model_validate(item)
                for item in self.repo.plan_files(plan.id)
            ],
        )

    def execute_plan(self, plan_id: uuid.UUID) -> ArtifactJobResponse:
        plan = self.repo.plan(plan_id)
        if not plan:
            raise RegistryNotFound("download plan not found")
        existing = self.repo.job_for_plan(plan.id)
        if existing:
            return ArtifactJobResponse.model_validate(existing)
        if plan.status != "ready":
            raise AcquisitionError("download plan requires explicit approval before execution")
        if _aware(plan.expires_at) <= _utcnow():
            plan.status = "stale"
            self._commit()
            raise AcquisitionError("download plan is stale; create a new immutable plan")
        root = self.session.get(StorageRoot, plan.storage_root_id)
        node = self.session.get(ComputeNode, plan.compute_node_id)
        if not root or not node:
            raise AcquisitionError("download target no longer exists")
        decision = RegistryService.capacity_decision(root, plan.total_size_bytes)
        if not decision.allowed:
            self.audit.write(
                "ARTIFACT_DOWNLOAD_BLOCKED",
                "download_plan",
                str(plan.id),
                decision.model_dump(mode="json"),
                outcome="blocked",
            )
            self._commit()
            raise AcquisitionError(
                "execution capacity preflight failed", decision.model_dump(mode="json")
            )
        if node.liveness_state != NodeLiveness.ONLINE or not node.enabled:
            raise AcquisitionError("target compute node is not online and enabled")
        job = self.repo.add(
            ArtifactJob(
                plan_id=plan.id,
                compute_node_id=plan.compute_node_id,
                storage_root_id=plan.storage_root_id,
                status="queued",
                idempotency_key=_canonical_hash({"job_for_plan": str(plan.id)}),
                total_bytes=plan.total_size_bytes,
            )
        )
        plan.status = "queued"
        artifact_set = self.repo.artifact_set(plan.artifact_set_id)
        if artifact_set:
            artifact_set.status = "queued"
        self.audit.write(
            "ARTIFACT_DOWNLOAD_QUEUED",
            "artifact_job",
            str(job.id),
            {"plan_id": str(plan.id), "compute_node_id": str(job.compute_node_id)},
        )
        self._commit()
        return ArtifactJobResponse.model_validate(job)

    def jobs(self) -> list[ArtifactJobResponse]:
        return [ArtifactJobResponse.model_validate(item) for item in self.repo.jobs()]

    def job(self, job_id: uuid.UUID) -> ArtifactJobResponse:
        job = self.repo.job(job_id)
        if not job:
            raise RegistryNotFound("artifact job not found")
        return ArtifactJobResponse.model_validate(job)

    def cancel(self, job_id: uuid.UUID) -> ArtifactJobResponse:
        job = self.repo.job(job_id)
        if not job:
            raise RegistryNotFound("artifact job not found")
        if job.status in {"completed", "failed", "cancelled"}:
            raise AcquisitionError("terminal artifact jobs cannot be cancelled")
        job.cancel_requested = True
        if job.status == "queued":
            job.status = "cancelled"
            job.completed_at = _utcnow()
        self.audit.write(
            "DOWNLOAD_CANCELLED" if job.status == "cancelled" else "ARTIFACT_JOB_CANCEL_REQUESTED",
            "artifact_job",
            str(job.id),
            {},
        )
        self._commit()
        return ArtifactJobResponse.model_validate(job)

    def retry(self, job_id: uuid.UUID) -> ArtifactJobResponse:
        job = self.repo.job(job_id)
        if not job:
            raise RegistryNotFound("artifact job not found")
        if job.status != "failed":
            raise AcquisitionError("only failed artifact jobs can be retried explicitly")
        plan = self.repo.plan(job.plan_id)
        node = self.session.get(ComputeNode, job.compute_node_id)
        root = self.session.get(StorageRoot, job.storage_root_id)
        if not plan or not node or not root:
            raise AcquisitionError("artifact job target or immutable plan no longer exists")
        if not node.enabled or node.liveness_state != NodeLiveness.ONLINE:
            raise AcquisitionError("target compute node is not online and enabled")
        decision = RegistryService.capacity_decision(root, plan.total_size_bytes)
        if not decision.allowed:
            raise AcquisitionError(
                "retry capacity preflight failed", decision.model_dump(mode="json")
            )
        previous_error = {"code": job.error_code, "message": job.error_message}
        job.status = "queued"
        job.cancel_requested = False
        job.progress_bytes = 0
        job.current_file = None
        job.error_code = None
        job.error_message = None
        job.completed_at = None
        job.lease_token_hash = None
        job.lease_expires_at = None
        job.result = {
            "operator_retry": True,
            "previous_error": previous_error,
            "resume_from_quarantine": bool(job.quarantine_relative_path),
        }
        plan.status = "queued"
        artifact_set = self.repo.artifact_set(plan.artifact_set_id)
        if artifact_set:
            artifact_set.status = "queued"
        self.audit.write(
            "ARTIFACT_JOB_OPERATOR_RETRY",
            "artifact_job",
            str(job.id),
            {
                "previous_attempts": job.attempt_count,
                "resume_from_quarantine": bool(job.quarantine_relative_path),
            },
        )
        self._commit()
        return ArtifactJobResponse.model_validate(job)

    @staticmethod
    def _lease_hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def claim_next(self, node: ComputeNode) -> AgentArtifactJobLease | None:
        now = _utcnow()
        job = self.repo.claimable_job(node.id, now)
        if not job:
            return None
        plan = self.repo.plan(job.plan_id)
        root = self.session.get(StorageRoot, job.storage_root_id)
        if not plan or not root or not root.agent_path:
            raise AcquisitionError("claimable job has an invalid target")
        token = f"mflease_{secrets.token_urlsafe(48)}"
        job.lease_token_hash = self._lease_hash(token)
        job.lease_expires_at = now + timedelta(seconds=120)
        job.status = "claimed"
        job.attempt_count += 1
        job.started_at = job.started_at or now
        self.repo.add(
            ArtifactJobAttempt(job_id=job.id, attempt=job.attempt_count, status="claimed")
        )
        self.audit.write(
            "ARTIFACT_DOWNLOAD_STARTED",
            "artifact_job",
            str(job.id),
            {"attempt": job.attempt_count, "compute_node_id": str(node.id)},
        )
        self._commit()
        return AgentArtifactJobLease(
            job_id=job.id,
            lease_token=token,
            lease_expires_at=job.lease_expires_at,
            repository_id=plan.repository_id,
            resolved_commit_sha=plan.resolved_commit_sha,
            storage_root_id=root.id,
            target_root=root.agent_path,
            total_size_bytes=plan.total_size_bytes,
            reserve_bytes=root.reserve_bytes,
            reserve_percent=root.reserve_percent,
            files=[
                AgentArtifactJobFile.model_validate(item) for item in self.repo.plan_files(plan.id)
            ],
        )

    def _leased_job(self, job_id: uuid.UUID, node: ComputeNode, token: str) -> ArtifactJob:
        job = self.repo.job(job_id)
        if not job:
            raise RegistryNotFound("artifact job not found")
        if job.compute_node_id != node.id:
            raise AcquisitionError("artifact job belongs to a different node")
        if not job.lease_token_hash or not secrets.compare_digest(
            job.lease_token_hash, self._lease_hash(token)
        ):
            raise AcquisitionError("invalid artifact-job lease")
        if not job.lease_expires_at or _aware(job.lease_expires_at) <= _utcnow():
            raise AcquisitionError("artifact-job lease expired")
        return job

    def progress(
        self, job_id: uuid.UUID, node: ComputeNode, request: AgentJobProgress
    ) -> AgentJobControl:
        job = self._leased_job(job_id, node, request.lease_token)
        if request.progress_bytes < job.progress_bytes or request.progress_bytes > job.total_bytes:
            raise AcquisitionError("artifact-job progress is out of bounds")
        job.status = request.status
        job.progress_bytes = request.progress_bytes
        job.current_file = request.current_file
        first_quarantine_observation = (
            job.quarantine_relative_path is None and request.quarantine_relative_path is not None
        )
        job.quarantine_relative_path = request.quarantine_relative_path
        job.lease_expires_at = _utcnow() + timedelta(seconds=120)
        if first_quarantine_observation:
            self.audit.write(
                "ARTIFACT_QUARANTINED",
                "artifact_job",
                str(job.id),
                {"quarantine_relative_path": request.quarantine_relative_path},
            )
        self._commit()
        return AgentJobControl(
            accepted=True,
            cancel_requested=job.cancel_requested,
            lease_expires_at=job.lease_expires_at,
        )

    def complete(
        self, job_id: uuid.UUID, node: ComputeNode, request: AgentJobComplete
    ) -> ArtifactJobResponse:
        job = self._leased_job(job_id, node, request.lease_token)
        if job.cancel_requested:
            raise AcquisitionError("artifact job was cancelled")
        plan = self.repo.plan(job.plan_id)
        if not plan:
            raise AcquisitionError("artifact job lost its immutable plan")
        expected = {item.path: item for item in self.repo.plan_files(plan.id)}
        if set(expected) != {item.path for item in request.files}:
            raise AcquisitionError("completed file inventory does not match immutable plan")
        for item in request.files:
            planned = expected[item.path]
            if planned.size_bytes != item.size_bytes:
                raise AcquisitionError(f"size mismatch for {item.path}")
            if planned.upstream_sha256 and planned.upstream_sha256 != item.sha256:
                raise AcquisitionError(f"upstream checksum mismatch for {item.path}")
            for finding in item.inspections:
                self.repo.add(
                    ArtifactInspection(
                        job_id=job.id,
                        file_path=item.path,
                        inspection_type=str(finding.get("type", "static"))[:64],
                        status=str(finding.get("status", "observed"))[:32],
                        severity=str(finding.get("severity", "info"))[:32],
                        evidence=dict(finding.get("evidence", {})),
                    )
                )
                if finding.get("severity") == "block":
                    raise AcquisitionError(f"blocking static inspection for {item.path}")
        artifact_set = self.repo.artifact_set(plan.artifact_set_id)
        if not artifact_set:
            raise AcquisitionError("artifact set not found")
        for ordinal, item in enumerate(request.files):
            planned = expected[item.path]
            artifact = self.session.scalar(
                select(ModelArtifact).where(
                    ModelArtifact.revision_id == artifact_set.revision_id,
                    ModelArtifact.sha256 == item.sha256,
                )
            )
            if artifact is None:
                artifact = self.repo.add(
                    ModelArtifact(
                        revision_id=artifact_set.revision_id,
                        filename=item.path,
                        artifact_type=planned.role,
                        serialization_format=planned.file_format,
                        sha256=item.sha256,
                        size_bytes=item.size_bytes,
                        security_status="static_checks_passed_unapproved",
                        license_status=artifact_set.license_status,
                        status=ArtifactStatus.VERIFIED,
                        verification_details={
                            "job_id": str(job.id),
                            "integrity": "streaming_sha256",
                            "upstream_checksum": planned.upstream_sha256,
                            "supply_chain_approval": "not_evaluated_m4",
                        },
                        quarantined=False,
                        verified_at=_utcnow(),
                        immutable_at=_utcnow(),
                    )
                )
            location = self.session.scalar(
                select(ArtifactLocation).where(
                    ArtifactLocation.storage_root_id == job.storage_root_id,
                    ArtifactLocation.relative_path == item.relative_path,
                )
            )
            if location is None:
                self.repo.add(
                    ArtifactLocation(
                        artifact_id=artifact.id,
                        storage_root_id=job.storage_root_id,
                        relative_path=item.relative_path,
                        status=ArtifactStatus.VERIFIED,
                        size_bytes=item.size_bytes,
                        observed_sha256=item.sha256,
                        last_checked_at=_utcnow(),
                    )
                )
            if self.session.get(ArtifactSetMember, (artifact_set.id, artifact.id)) is None:
                self.repo.add(
                    ArtifactSetMember(
                        artifact_set_id=artifact_set.id,
                        artifact_id=artifact.id,
                        ordinal=ordinal,
                        required=True,
                    )
                )
        artifact_set.status = "verified"
        artifact_set.availability = "local"
        artifact_set.completeness = "complete"
        artifact_set.security_status = "static_checks_passed_unapproved"
        plan.status = "completed"
        job.status = "completed"
        job.progress_bytes = job.total_bytes
        job.current_file = None
        job.promoted_relative_path = request.promoted_relative_path
        job.completed_at = _utcnow()
        job.lease_token_hash = None
        job.lease_expires_at = None
        job.result = {
            "files": len(request.files),
            "capacity_observation": request.capacity_observation,
            "integrity_verified": True,
            "supply_chain_approved": False,
        }
        root = self.session.get(StorageRoot, job.storage_root_id)
        capacity = request.capacity_observation
        if root:
            observed_capacity = capacity.get("capacity_bytes")
            observed_free = capacity.get("free_bytes")
            if isinstance(observed_capacity, int) and isinstance(observed_free, int):
                root.capacity_bytes = observed_capacity
                root.free_bytes = observed_free
                root.capacity_observed_at = _utcnow()
                root.status = RegistryService.capacity_decision(root, 0).status
                root.validation_details = {
                    "source": "artifact_job_completion",
                    "job_id": str(job.id),
                    "agent_path": capacity.get("agent_path"),
                }
        attempt = self.session.scalar(
            select(ArtifactJobAttempt)
            .where(ArtifactJobAttempt.job_id == job.id)
            .order_by(ArtifactJobAttempt.attempt.desc(), ArtifactJobAttempt.started_at.desc())
            .limit(1)
        )
        if attempt:
            attempt.status = "completed"
            attempt.completed_at = _utcnow()
        self.audit.write(
            "ARTIFACT_SET_ACQUIRED",
            "artifact_set",
            str(artifact_set.id),
            {"job_id": str(job.id), "file_count": len(request.files), "approved": False},
        )
        for action in ("ARTIFACT_DOWNLOADED", "ARTIFACT_VERIFIED", "ARTIFACT_PROMOTED"):
            self.audit.write(
                action,
                "artifact_set",
                str(artifact_set.id),
                {"job_id": str(job.id), "file_count": len(request.files)},
            )
        self._commit()
        return ArtifactJobResponse.model_validate(job)

    def fail(
        self, job_id: uuid.UUID, node: ComputeNode, request: AgentJobFailure
    ) -> ArtifactJobResponse:
        job = self._leased_job(job_id, node, request.lease_token)
        retry = request.retryable and job.attempt_count < 3 and not job.cancel_requested
        job.status = "queued" if retry else "cancelled" if job.cancel_requested else "failed"
        job.error_code = request.error_code
        job.error_message = request.error_message
        job.result = {"failure_details": request.details, "retry_scheduled": retry}
        job.lease_token_hash = None
        job.lease_expires_at = None
        if not retry:
            job.completed_at = _utcnow()
        attempt = self.session.scalar(
            select(ArtifactJobAttempt)
            .where(ArtifactJobAttempt.job_id == job.id)
            .order_by(ArtifactJobAttempt.attempt.desc(), ArtifactJobAttempt.started_at.desc())
            .limit(1)
        )
        if attempt:
            attempt.status = "retry_scheduled" if retry else job.status
            attempt.completed_at = _utcnow()
        plan = self.repo.plan(job.plan_id)
        if plan:
            plan.status = job.status
        action = (
            "DOWNLOAD_CANCELLED"
            if job.status == "cancelled"
            else "ARTIFACT_JOB_RETRY_SCHEDULED"
            if retry
            else "ARTIFACT_REJECTED"
            if request.error_code in {"static_inspection_blocked", "verification_digest_mismatch"}
            else "ARTIFACT_DOWNLOAD_FAILED"
        )
        self.audit.write(
            action,
            "artifact_job",
            str(job.id),
            {"error_code": request.error_code, "retryable": request.retryable},
            outcome="blocked",
        )
        self._commit()
        return ArtifactJobResponse.model_validate(job)
