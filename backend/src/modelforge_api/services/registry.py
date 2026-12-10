from __future__ import annotations

import hashlib
import math
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modelforge_api.domain.enums import ArtifactStatus, ModelLifecycle, StorageRootStatus
from modelforge_api.domain.lifecycle import InvalidTransition, assert_model_transition
from modelforge_api.domain.registry import (
    ArtifactCreate,
    ArtifactLocationResponse,
    ArtifactResponse,
    CapacityDecision,
    DerivedArtifactCreate,
    DerivedArtifactResponse,
    DerivedSourceResponse,
    ModelCreate,
    ModelResponse,
    ModelUpdate,
    Page,
    RevisionCreate,
    RevisionResponse,
    StorageRootCreate,
    StorageRootObservation,
    StorageRootResponse,
    StorageRootUpdate,
    VerifyResponse,
)
from modelforge_api.persistence.models import (
    ArtifactLocation,
    ComputeNode,
    DerivedArtifact,
    DerivedArtifactSource,
    Model,
    ModelArtifact,
    ModelRevision,
    StorageRoot,
)
from modelforge_api.persistence.registry_repository import RegistryRepository
from modelforge_api.services.audit import AuditWriter
from modelforge_api.services.manifest_registry import ManifestRegistry


class RegistryError(Exception):
    status_code = 400
    code = "registry_error"

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.details = details or {}


class RegistryNotFound(RegistryError):
    status_code = 404
    code = "registry_not_found"


class RegistryConflict(RegistryError):
    status_code = 409
    code = "registry_conflict"


class RegistryService:
    def __init__(self, session: Session, *, actor_id: str = "local-operator") -> None:
        self.session = session
        self.repo = RegistryRepository(session)
        self.audit = AuditWriter(session, "operator", actor_id)

    def _commit(self) -> None:
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise RegistryConflict("registry identity already exists") from exc

    @staticmethod
    def _model_response(model: Model) -> ModelResponse:
        revisions = model.revisions
        artifacts = [artifact for revision in revisions for artifact in revision.artifacts]
        verification_status = (
            "verified"
            if artifacts and all(item.status == ArtifactStatus.VERIFIED for item in artifacts)
            else "quarantined"
            if any(item.quarantined for item in artifacts)
            else "unverified"
        )
        return ModelResponse(
            id=model.id,
            key=model.key,
            display_name=model.display_name,
            description=model.description,
            source_type=cast(Literal["huggingface", "local", "custom"], model.source_type),
            upstream_provider=model.upstream_provider,
            upstream_source=model.upstream_source,
            upstream_metadata=model.upstream_metadata,
            local_metadata=model.local_metadata,
            interpretation_metadata=model.interpretation_metadata,
            family=model.family,
            modalities=model.modalities,
            parameter_metadata=model.parameter_metadata,
            license_metadata=model.license_metadata,
            lifecycle=ModelLifecycle(model.lifecycle),
            deprecated_at=model.deprecated_at,
            created_at=model.created_at,
            updated_at=model.updated_at,
            revision_count=len(revisions),
            artifact_count=sum(len(item.artifacts) for item in revisions),
            verification_status=verification_status,
            deployment_status="not_deployed",
        )

    @staticmethod
    def _revision_response(revision: ModelRevision) -> RevisionResponse:
        return RevisionResponse.model_validate(revision)

    @staticmethod
    def _location_response(location: ArtifactLocation) -> ArtifactLocationResponse:
        return ArtifactLocationResponse.model_validate(location)

    def _artifact_response(self, artifact: ModelArtifact) -> ArtifactResponse:
        return ArtifactResponse(
            id=artifact.id,
            revision_id=artifact.revision_id,
            filename=artifact.filename,
            artifact_type=artifact.artifact_type,
            serialization_format=artifact.serialization_format,
            sha256=artifact.sha256,
            size_bytes=artifact.size_bytes,
            status=ArtifactStatus(artifact.status),
            security_status=artifact.security_status,
            license_status=artifact.license_status,
            quarantined=artifact.quarantined,
            verification_details=artifact.verification_details,
            verified_at=artifact.verified_at,
            immutable_at=artifact.immutable_at,
            deprecated_at=artifact.deprecated_at,
            archived_at=artifact.archived_at,
            created_at=artifact.created_at,
            updated_at=artifact.updated_at,
            locations=[self._location_response(item) for item in artifact.locations],
        )

    def _derived_response(self, artifact: DerivedArtifact) -> DerivedArtifactResponse:
        sources = self.repo.derived_sources(artifact.id)
        return DerivedArtifactResponse(
            id=artifact.id,
            revision_id=artifact.revision_id,
            filename=artifact.filename,
            artifact_type=artifact.artifact_type,
            sha256=artifact.sha256,
            size_bytes=artifact.size_bytes,
            transformation_type=artifact.transformation_type,
            tool=artifact.derivation_tool,
            tool_version=artifact.derivation_tool_version,
            configuration=artifact.derivation_arguments,
            environment_snapshot=artifact.environment_snapshot,
            status=ArtifactStatus(artifact.status),
            immutable_at=artifact.immutable_at,
            created_at=artifact.created_at,
            updated_at=artifact.updated_at,
            sources=[
                DerivedSourceResponse(
                    artifact_id=item.source_artifact_id,
                    sha256=item.source_sha256,
                    ordinal=item.ordinal,
                )
                for item in sources
            ],
            locations=[self._location_response(item) for item in artifact.locations],
        )

    @staticmethod
    def _storage_response(root: StorageRoot) -> StorageRootResponse:
        return StorageRootResponse.model_validate(root)

    def list_models(
        self,
        *,
        page: int,
        page_size: int,
        search: str | None,
        lifecycle: str | None,
        source_type: str | None,
    ) -> Page[ModelResponse]:
        items, total = self.repo.page_models(
            page=page,
            page_size=page_size,
            search=search,
            lifecycle=lifecycle,
            source_type=source_type,
        )
        return Page(
            items=[self._model_response(item) for item in items],
            page=page,
            page_size=page_size,
            total=total,
            pages=math.ceil(total / page_size) if total else 0,
        )

    def get_model(self, model_id: uuid.UUID) -> ModelResponse:
        model = self.repo.model(model_id)
        if not model:
            raise RegistryNotFound("model not found")
        return self._model_response(model)

    def create_model(self, request: ModelCreate) -> ModelResponse:
        model = Model(**request.model_dump(mode="json"))
        self.repo.add(model)
        self.audit.write("MODEL_CREATED", "model", str(model.id), {"key": model.key})
        self._commit()
        return self.get_model(model.id)

    def update_model(self, model_id: uuid.UUID, request: ModelUpdate) -> ModelResponse:
        model = self.repo.model(model_id)
        if not model:
            raise RegistryNotFound("model not found")
        changes = request.model_dump(exclude_unset=True, mode="json")
        if "lifecycle" in changes and changes["lifecycle"] != model.lifecycle:
            try:
                assert_model_transition(
                    ModelLifecycle(model.lifecycle), ModelLifecycle(changes["lifecycle"])
                )
            except InvalidTransition as exc:
                raise RegistryConflict(str(exc)) from exc
        for field, value in changes.items():
            setattr(model, field, value)
        self.audit.write("MODEL_UPDATED", "model", str(model.id), {"fields": sorted(changes)})
        self._commit()
        return self.get_model(model.id)

    def deprecate_model(self, model_id: uuid.UUID) -> ModelResponse:
        model = self.repo.model(model_id)
        if not model:
            raise RegistryNotFound("model not found")
        if model.lifecycle != ModelLifecycle.DEPRECATED:
            try:
                assert_model_transition(ModelLifecycle(model.lifecycle), ModelLifecycle.DEPRECATED)
            except InvalidTransition as exc:
                raise RegistryConflict(str(exc)) from exc
        model.lifecycle = ModelLifecycle.DEPRECATED
        model.deprecated_at = datetime.now(UTC)
        self.audit.write("MODEL_DEPRECATED", "model", str(model.id), {})
        self._commit()
        return self.get_model(model.id)

    def archive_model(self, model_id: uuid.UUID) -> ModelResponse:
        model = self.repo.model(model_id)
        if not model:
            raise RegistryNotFound("model not found")
        try:
            assert_model_transition(ModelLifecycle(model.lifecycle), ModelLifecycle.ARCHIVED)
        except InvalidTransition as exc:
            raise RegistryConflict(str(exc)) from exc
        model.lifecycle = ModelLifecycle.ARCHIVED
        self.audit.write("MODEL_ARCHIVED", "model", str(model.id), {})
        self._commit()
        return self.get_model(model.id)

    def delete(self, resource_type: str, resource_id: uuid.UUID) -> None:
        entity_types = {
            "model": Model,
            "model_revision": ModelRevision,
            "model_artifact": ModelArtifact,
            "derived_artifact": DerivedArtifact,
            "storage_root": StorageRoot,
        }
        entity_type = entity_types[resource_type]
        entity = self.session.get(entity_type, resource_id)
        if not entity:
            raise RegistryNotFound(f"{resource_type.replace('_', ' ')} not found")
        dependencies = self.repo.dependencies(resource_type, resource_id)
        if dependencies:
            self.audit.write(
                "REGISTRY_DELETE_BLOCKED",
                resource_type,
                str(resource_id),
                {"dependencies": dependencies},
                outcome="blocked",
            )
            self.session.commit()
            raise RegistryConflict(
                "resource has provenance or operational dependencies",
                {"dependencies": dependencies},
            )
        self.session.delete(entity)
        self.audit.write(f"{resource_type.upper()}_DELETED", resource_type, str(resource_id), {})
        self._commit()

    def create_revision(self, model_id: uuid.UUID, request: RevisionCreate) -> RevisionResponse:
        if not self.repo.model(model_id):
            raise RegistryNotFound("model not found")
        if self.repo.revision_by_commit(model_id, request.resolved_commit_sha):
            raise RegistryConflict("exact revision is already registered")
        now = datetime.now(UTC)
        revision = ModelRevision(
            model_id=model_id,
            immutable_at=now,
            **request.model_dump(mode="json"),
        )
        self.repo.add(revision)
        self.audit.write(
            "MODEL_REVISION_REGISTERED",
            "model_revision",
            str(revision.id),
            {"model_id": str(model_id), "resolved_commit_sha": revision.resolved_commit_sha},
        )
        self._commit()
        return self._revision_response(revision)

    def page_revisions(
        self, model_id: uuid.UUID, *, page: int, page_size: int
    ) -> Page[RevisionResponse]:
        if not self.repo.model_exists(model_id):
            raise RegistryNotFound("model not found")
        items, total = self.repo.page_revisions(model_id, page=page, page_size=page_size)
        return Page(
            items=[self._revision_response(item) for item in items],
            page=page,
            page_size=page_size,
            total=total,
            pages=math.ceil(total / page_size) if total else 0,
        )

    def create_artifact(self, revision_id: uuid.UUID, request: ArtifactCreate) -> ArtifactResponse:
        if not self.repo.revision(revision_id):
            raise RegistryNotFound("revision not found")
        if self.repo.artifact_by_digest(revision_id, request.sha256):
            raise RegistryConflict("artifact digest already exists for this revision")
        now = datetime.now(UTC)
        values = request.model_dump(exclude={"locations"}, mode="json")
        artifact = ModelArtifact(
            revision_id=revision_id,
            storage_uri=None,
            quarantined=request.status != ArtifactStatus.VERIFIED,
            immutable_at=now,
            **values,
        )
        self.repo.add(artifact)
        for location_request in request.locations:
            self._add_location(artifact.id, None, location_request.model_dump(mode="json"))
        self.audit.write(
            "ARTIFACT_REGISTERED",
            "model_artifact",
            str(artifact.id),
            {"revision_id": str(revision_id), "sha256": artifact.sha256},
        )
        self._commit()
        return self._artifact_response(self.repo.artifact(artifact.id))  # type: ignore[arg-type]

    def page_artifacts(
        self, revision_id: uuid.UUID, *, page: int, page_size: int
    ) -> Page[ArtifactResponse]:
        if not self.repo.revision(revision_id):
            raise RegistryNotFound("revision not found")
        items, total = self.repo.page_artifacts(revision_id, page=page, page_size=page_size)
        return Page(
            items=[self._artifact_response(item) for item in items],
            page=page,
            page_size=page_size,
            total=total,
            pages=math.ceil(total / page_size) if total else 0,
        )

    def create_derived(self, request: DerivedArtifactCreate) -> DerivedArtifactResponse:
        revision = self.repo.revision(request.revision_id)
        if not revision:
            raise RegistryNotFound("revision not found")
        sources: list[ModelArtifact] = []
        for source_id in request.source_artifact_ids:
            source = self.repo.artifact(source_id)
            if not source:
                raise RegistryNotFound(f"source artifact not found: {source_id}")
            if source.revision_id != request.revision_id:
                raise RegistryConflict("all source artifacts must belong to the derived revision")
            sources.append(source)
        if len(set(request.source_artifact_ids)) != len(request.source_artifact_ids):
            raise RegistryConflict("source artifacts must be unique")
        now = datetime.now(UTC)
        artifact = DerivedArtifact(
            source_artifact_id=sources[0].id,
            revision_id=request.revision_id,
            filename=request.filename,
            artifact_type=request.artifact_type,
            transformation_type=request.transformation_type,
            storage_uri=None,
            sha256=request.sha256,
            size_bytes=request.size_bytes,
            quantization=None,
            derivation_tool=request.tool,
            derivation_tool_version=request.tool_version,
            derivation_arguments=request.configuration,
            environment_snapshot=request.environment_snapshot,
            status=request.status,
            verification_details={},
            immutable_at=now,
        )
        self.repo.add(artifact)
        for ordinal, source in enumerate(sources):
            self.repo.add(
                DerivedArtifactSource(
                    derived_artifact_id=artifact.id,
                    source_artifact_id=source.id,
                    source_sha256=source.sha256,
                    ordinal=ordinal,
                )
            )
        for location_request in request.locations:
            self._add_location(None, artifact.id, location_request.model_dump(mode="json"))
        self.audit.write(
            "DERIVED_ARTIFACT_REGISTERED",
            "derived_artifact",
            str(artifact.id),
            {
                "source_artifact_ids": [str(item.id) for item in sources],
                "source_hashes": [item.sha256 for item in sources],
                "output_hash": artifact.sha256,
                "transformation_type": artifact.transformation_type,
                "tool": artifact.derivation_tool,
                "tool_version": artifact.derivation_tool_version,
                "configuration": artifact.derivation_arguments,
                "environment": artifact.environment_snapshot,
            },
        )
        self._commit()
        return self._derived_response(self.repo.derived(artifact.id))  # type: ignore[arg-type]

    def page_derived_artifacts(
        self, revision_id: uuid.UUID, *, page: int, page_size: int
    ) -> Page[DerivedArtifactResponse]:
        if not self.repo.revision(revision_id):
            raise RegistryNotFound("revision not found")
        items, total = self.repo.page_derived_artifacts(
            revision_id, page=page, page_size=page_size
        )
        return Page(
            items=[self._derived_response(item) for item in items],
            page=page,
            page_size=page_size,
            total=total,
            pages=math.ceil(total / page_size) if total else 0,
        )

    def _add_location(
        self,
        artifact_id: uuid.UUID | None,
        derived_id: uuid.UUID | None,
        values: dict[str, Any],
    ) -> ArtifactLocation:
        root = self.repo.storage_root(uuid.UUID(str(values["storage_root_id"])))
        if not root:
            raise RegistryNotFound("storage root not found")
        values["storage_root_id"] = root.id
        return self.repo.add(
            ArtifactLocation(
                artifact_id=artifact_id,
                derived_artifact_id=derived_id,
                **values,
            )
        )

    def create_storage_root(self, request: StorageRootCreate) -> StorageRootResponse:
        node = self.session.get(ComputeNode, request.compute_node_id)
        if not node:
            raise RegistryNotFound("compute node not found")
        if node.decommissioned_at is not None:
            raise RegistryConflict("storage roots cannot be added to a decommissioned node")
        root = StorageRoot(
            **request.model_dump(),
            status=StorageRootStatus.UNKNOWN,
            writable=False,
            validation_details={"reason": "capacity not observed"},
        )
        self.repo.add(root)
        self.audit.write(
            "STORAGE_ROOT_REGISTERED",
            "storage_root",
            str(root.id),
            {"compute_node_id": str(root.compute_node_id), "path": root.path},
        )
        self._commit()
        return self._storage_response(root)

    def storage_roots(self, node_id: uuid.UUID | None = None) -> list[StorageRootResponse]:
        return [self._storage_response(item) for item in self.repo.storage_roots(node_id)]

    def update_storage_root(
        self, root_id: uuid.UUID, request: StorageRootUpdate
    ) -> StorageRootResponse:
        root = self.repo.storage_root(root_id)
        if not root:
            raise RegistryNotFound("storage root not found")
        normalized = request.agent_path.replace("\\", "/")
        if not normalized.startswith("/data/artifacts/") or ".." in normalized.split("/"):
            raise RegistryConflict("agent_path must be confined below /data/artifacts")
        root.agent_path = normalized.rstrip("/")
        self.audit.write(
            "STORAGE_ROOT_AGENT_PATH_MAPPED",
            "storage_root",
            str(root.id),
            {"agent_path": root.agent_path},
        )
        self._commit()
        return self._storage_response(root)

    def observe_storage_root(
        self, root_id: uuid.UUID, observation: StorageRootObservation
    ) -> StorageRootResponse:
        root = self.repo.storage_root(root_id)
        if not root:
            raise RegistryNotFound("storage root not found")
        root.writable = observation.writable
        root.capacity_bytes = observation.capacity_bytes
        root.free_bytes = observation.free_bytes
        root.capacity_observed_at = datetime.now(UTC)
        root.validation_details = observation.details
        root.status = self.capacity_decision(root, 0).status
        self.audit.write(
            "STORAGE_ROOT_VALIDATED",
            "storage_root",
            str(root.id),
            {
                "status": root.status,
                "writable": root.writable,
                "capacity_bytes": root.capacity_bytes,
                "free_bytes": root.free_bytes,
            },
        )
        self._commit()
        return self._storage_response(root)

    @staticmethod
    def capacity_decision(root: StorageRoot, requested_bytes: int) -> CapacityDecision:
        if root.capacity_bytes is None or root.free_bytes is None:
            return CapacityDecision(
                allowed=False,
                status=StorageRootStatus.UNKNOWN,
                requested_bytes=requested_bytes,
                usable_bytes=None,
                reason="capacity is unknown; placement is blocked",
            )
        if not root.writable:
            return CapacityDecision(
                allowed=False,
                status=StorageRootStatus.READ_ONLY,
                requested_bytes=requested_bytes,
                usable_bytes=0,
                reason="storage root is not writable",
            )
        reserve = max(root.reserve_bytes, root.capacity_bytes * root.reserve_percent // 100)
        usable = max(0, root.free_bytes - reserve)
        allowed = requested_bytes <= usable
        return CapacityDecision(
            allowed=allowed,
            status=StorageRootStatus.READY if allowed else StorageRootStatus.CAPACITY_BLOCKED,
            requested_bytes=requested_bytes,
            usable_bytes=usable,
            reason="capacity guard passed"
            if allowed
            else "reserved free-space threshold would be crossed",
        )

    def check_capacity(self, root_id: uuid.UUID, requested_bytes: int) -> CapacityDecision:
        root = self.repo.storage_root(root_id)
        if not root:
            raise RegistryNotFound("storage root not found")
        decision = self.capacity_decision(root, requested_bytes)
        self.audit.write(
            "STORAGE_CAPACITY_CHECKED",
            "storage_root",
            str(root.id),
            decision.model_dump(mode="json"),
            outcome="success" if decision.allowed else "blocked",
        )
        self._commit()
        return decision

    def verify_artifact(self, artifact_id: uuid.UUID, location_id: uuid.UUID) -> VerifyResponse:
        artifact = self.repo.artifact(artifact_id)
        location = self.repo.location(location_id)
        if not artifact:
            raise RegistryNotFound("artifact not found")
        if not location or location.artifact_id != artifact.id:
            raise RegistryNotFound("artifact location not found")
        root = self.repo.storage_root(location.storage_root_id)
        if not root:
            raise RegistryNotFound("storage root not found")
        base = Path(root.path).resolve()
        target = (base / location.relative_path).resolve()
        if target != base and base not in target.parents:
            raise RegistryConflict("artifact path escapes its storage root")
        checked_at = datetime.now(UTC)
        observed_sha: str | None = None
        observed_size: int | None = None
        if not target.is_file():
            status = ArtifactStatus.MISSING
        else:
            digest = hashlib.sha256()
            observed_size = 0
            with target.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    observed_size += len(chunk)
                    digest.update(chunk)
            observed_sha = digest.hexdigest()
            status = (
                ArtifactStatus.VERIFIED
                if observed_sha == artifact.sha256 and observed_size == artifact.size_bytes
                else ArtifactStatus.CORRUPT
            )
        location.status = status
        location.observed_sha256 = observed_sha
        location.size_bytes = observed_size
        location.last_checked_at = checked_at
        artifact.status = status
        artifact.verified_at = checked_at if status == ArtifactStatus.VERIFIED else None
        artifact.quarantined = status != ArtifactStatus.VERIFIED
        artifact.verification_details = {
            "location_id": str(location.id),
            "expected_size_bytes": artifact.size_bytes,
            "observed_size_bytes": observed_size,
            "observed_sha256": observed_sha,
            "inspection": "streaming_sha256_only",
        }
        self.audit.write(
            "ARTIFACT_VERIFIED"
            if status == ArtifactStatus.VERIFIED
            else "ARTIFACT_VERIFICATION_FAILED",
            "model_artifact",
            str(artifact.id),
            artifact.verification_details | {"status": status},
            outcome="success" if status == ArtifactStatus.VERIFIED else "blocked",
        )
        self._commit()
        return VerifyResponse(
            artifact_id=artifact.id,
            status=status,
            expected_sha256=artifact.sha256,
            observed_sha256=observed_sha,
            observed_size_bytes=observed_size,
            checked_at=checked_at,
            location_id=location.id,
        )


def seed_candidate_registry(session: Session, manifests: ManifestRegistry) -> int:
    """Idempotently materialize M0 candidates without overwriting operator-owned metadata."""
    repo = RegistryRepository(session)
    audit = AuditWriter(session, "system", "candidate-seed")
    inserted = 0
    for candidate in manifests.candidates().candidates:
        provider = candidate.source.split("/", 1)[0] if "/" in candidate.source else "unknown"
        existing = repo.model_by_key(candidate.id) or repo.model_by_source(candidate.source)
        interpretation = {
            "intended_capabilities": candidate.intended_capabilities,
            "proposed_role": candidate.proposed_role,
            "preferred_runtime": candidate.preferred_runtime,
            "evidence_status": "unverified_seed_claim",
        }
        if existing:
            existing.display_name = candidate.display_name
            existing.upstream_provider = provider
            existing.upstream_source = candidate.source
            existing.interpretation_metadata = interpretation
            continue
        model = Model(
            key=candidate.id,
            display_name=candidate.display_name,
            description=None,
            source_type="huggingface",
            upstream_provider=provider,
            upstream_source=candidate.source,
            upstream_metadata={"repository_id": candidate.source, "verification": "unverified"},
            local_metadata={},
            interpretation_metadata=interpretation,
            family=None,
            modalities=[],
            parameter_metadata={},
            license_metadata={"status": "unknown", "spdx_id": None, "source": None},
            lifecycle=ModelLifecycle.CANDIDATE,
        )
        repo.add(model)
        audit.write("MODEL_SEEDED", "model", str(model.id), {"key": model.key})
        inserted += 1
    session.commit()
    return inserted
