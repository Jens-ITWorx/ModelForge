"""Audited import of a staged, hash-verified local Ollama artifact set.

This operator seam registers existing files; it grants neither execution nor promotion.
There is no model-server request, download, shell command or credential input.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.persistence.models import (
    ArtifactLocation,
    ArtifactSet,
    ArtifactSetMember,
    Model,
    ModelArtifact,
    ModelRevision,
    StorageRoot,
    UpstreamSnapshot,
)
from modelforge_api.services.audit import AuditWriter
from modelforge_api.services.registry import RegistryConflict

_PRIMARY_WEIGHT_MEDIA = "application/vnd.ollama.image.model"
#: Extra GGUF weight layers beside the primary weight: a vision projector or a speculative-decoding
#: draft model. They are registered as weights, never as metadata.
_EXTRA_WEIGHT_MEDIA = frozenset(
    {"application/vnd.ollama.image.projector", "application/vnd.ollama.image.draft"}
)
_METADATA_MEDIA = frozenset(
    {
        "application/vnd.docker.container.image.v1+json",
        "application/vnd.ollama.image.template",
        "application/vnd.ollama.image.params",
        "application/vnd.ollama.image.system",
        "application/vnd.ollama.image.license",
        "application/vnd.ollama.image.messages",
    }
)


class LocalOllamaImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    storage_root_id: uuid.UUID
    manifest_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    model_key: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,127}$")
    display_name: str = Field(min_length=1, max_length=255)
    provider: str = Field(pattern=r"^[A-Za-z0-9._-]{1,64}$")
    license_identifier: str = Field(pattern=r"^[A-Za-z0-9.+-]{1,64}$")


class StagedFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(pattern=r"^(model\.gguf|ollama-manifest\.json|layer-[a-f0-9]{64}\.blob)$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size_bytes: int = Field(gt=0, strict=True)
    artifact_type: Literal["weights", "configuration"]
    serialization_format: Literal["gguf", "json", "ollama_metadata"]


class StagingReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    source_tag: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]*:[A-Za-z0-9._-]+$")
    manifest_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    alias: str = Field(pattern=r"^modelforge-[a-f0-9]{64}:approved$")
    relative_parent: str = Field(pattern=r"^local-ollama/[a-f0-9]{64}$")
    files: list[StagedFile] = Field(min_length=2, max_length=32)


def _file_digest(path: Path) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _confined_file(root: Path, relative: str) -> Path:
    current = root
    for segment in Path(relative).parts:
        current = current / segment
        if current.is_symlink():
            raise RegistryConflict("local artifact symlinks are forbidden")
    resolved = current.resolve()
    if root not in resolved.parents or not resolved.is_file():
        raise RegistryConflict("local artifact is outside the mounted storage root")
    return resolved


class OllamaImportService:
    def __init__(
        self, session: Session, mounted_root: Path, *, actor_id: str = "local-operator"
    ) -> None:
        self.session, self.root = session, mounted_root.resolve()
        self.audit = AuditWriter(session, "operator", actor_id)

    def import_set(self, request: LocalOllamaImport) -> dict[str, Any]:
        storage = self.session.get(StorageRoot, request.storage_root_id)
        if not storage or storage.status != "ready" or storage.deprecated_at is not None:
            raise RegistryConflict("an active verified storage root is required")
        relative = "local-ollama/" + request.manifest_digest
        receipt_path = _confined_file(self.root, relative + "/import-receipt.json")
        if receipt_path.stat().st_size > 65536:
            raise RegistryConflict("local artifact receipt is too large")
        receipt = StagingReceipt.model_validate_json(receipt_path.read_bytes())
        if (
            receipt.manifest_digest != request.manifest_digest
            or receipt.relative_parent != relative
            or receipt.alias != "modelforge-" + request.manifest_digest + ":approved"
        ):
            raise RegistryConflict(
                "local artifact receipt identity differs from the requested revision"
            )
        names = [item.filename for item in receipt.files]
        if len(set(names)) != len(names) or len({item.sha256 for item in receipt.files}) != len(
            names
        ):
            raise RegistryConflict("duplicate local artifact identities")
        weights = [item for item in receipt.files if item.artifact_type == "weights"]
        primary = [item for item in weights if item.filename == "model.gguf"]
        if len(primary) != 1 or any(item.serialization_format != "gguf" for item in weights):
            raise RegistryConflict("one exact GGUF weight artifact is required")
        weight = primary[0]
        for item in receipt.files:
            path = _confined_file(self.root, relative + "/" + item.filename)
            if _file_digest(path) != (item.sha256, item.size_bytes):
                raise RegistryConflict("local artifact verification failed")
            if item.artifact_type == "weights":
                with path.open("rb") as handle:
                    if handle.read(4) != b"GGUF":
                        raise RegistryConflict("local weight format is not GGUF")
            elif item.artifact_type != "configuration" or item.serialization_format == "gguf":
                raise RegistryConflict("local metadata type is invalid")
        manifest_file = next(
            (item for item in receipt.files if item.filename == "ollama-manifest.json"), None
        )
        if (
            not manifest_file
            or manifest_file.sha256 != request.manifest_digest
            or manifest_file.size_bytes > 1048576
        ):
            raise RegistryConflict("exact bounded Ollama manifest is required")
        manifest = json.loads(
            _confined_file(self.root, relative + "/ollama-manifest.json").read_bytes()
        )
        layers = [manifest["config"], *manifest["layers"]]
        # Classification per layer: the receipt must name every weight layer as GGUF weights and
        # every metadata layer as metadata, so a weight file cannot pass as configuration.
        actual_layers = {
            (item.sha256, item.size_bytes, item.artifact_type, item.filename == "model.gguf")
            for item in receipt.files
            if item.filename != "ollama-manifest.json"
        }
        expected_layers = set()
        for layer in layers:
            media = layer.get("mediaType", "")
            digest = layer.get("digest", "")
            if media == _PRIMARY_WEIGHT_MEDIA:
                kind, is_primary = "weights", True
            elif media in _EXTRA_WEIGHT_MEDIA:
                kind, is_primary = "weights", False
            elif media in _METADATA_MEDIA:
                kind, is_primary = "configuration", False
            else:
                raise RegistryConflict("unrecognized local Ollama layer")
            if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
                raise RegistryConflict("unrecognized local Ollama layer")
            expected_layers.add((digest.removeprefix("sha256:"), layer.get("size"), kind, is_primary))
        model_layers = [layer for layer in layers if layer.get("mediaType") == _PRIMARY_WEIGHT_MEDIA]
        if (
            expected_layers != actual_layers
            or len(model_layers) != 1
            or model_layers[0]["digest"] != "sha256:" + weight.sha256
        ):
            raise RegistryConflict("manifest does not match the complete staged artifact set")
        source = "ollama-library/" + receipt.source_tag.split(":", 1)[0]
        model = self.session.scalar(select(Model).where(Model.key == request.model_key))
        if model and (model.upstream_source != source or model.source_type != "local"):
            raise RegistryConflict("model key is already bound to a different source")
        now = datetime.now(UTC)
        if not model:
            model = Model(
                key=request.model_key,
                display_name=request.display_name,
                source_type="local",
                upstream_provider=request.provider,
                upstream_source=source,
                modalities=["text"],
                upstream_metadata={"pipeline_tag": "text-generation", "serialization": "gguf"},
                license_metadata={
                    "identifier": request.license_identifier,
                    "status": "captured_unreviewed",
                },
                local_metadata={"import_method": "verified_local_ollama"},
                lifecycle="candidate",
            )
            self.session.add(model)
            self.session.flush()
        revision = self.session.scalar(
            select(ModelRevision).where(
                ModelRevision.model_id == model.id,
                ModelRevision.resolved_commit_sha == request.manifest_digest,
            )
        )
        if revision:
            existing = self.session.scalar(
                select(ArtifactSet).where(
                    ArtifactSet.revision_id == revision.id, ArtifactSet.variant_key == "ollama-gguf"
                )
            )
            if not existing or set(existing.selected_paths) != set(names):
                raise RegistryConflict("existing local revision differs from the staging receipt")
            return self._result(model, revision, existing, receipt, weight)
        revision = ModelRevision(
            model_id=model.id,
            upstream_revision=receipt.source_tag,
            resolved_commit_sha=request.manifest_digest,
            immutable_at=now,
            metadata_snapshot={
                "source_type": "local_ollama",
                "manifest_digest": request.manifest_digest,
                "alias": receipt.alias,
            },
        )
        self.session.add(revision)
        snapshot = UpstreamSnapshot(
            model_id=model.id,
            provider="ollama",
            repository_id=source,
            requested_revision=receipt.source_tag,
            resolved_commit_sha=request.manifest_digest,
            access_state="local",
            metadata_snapshot=revision.metadata_snapshot,
            card_metadata={},
            security_metadata={"trust_remote_code": False},
            stale_after=now + timedelta(days=365),
        )
        self.session.add(snapshot)
        self.session.flush()
        artifact_set = ArtifactSet(
            revision_id=revision.id,
            snapshot_id=snapshot.id,
            variant_key="ollama-gguf",
            label="Verified local Ollama GGUF",
            selection_reason="Operator staged exact installed model; execution and production approval remain separate",
            selected_paths=names,
            total_size_bytes=sum(item.size_bytes for item in receipt.files),
            file_count=len(names),
            availability="local",
            status="verified",
            completeness="complete",
            security_status="static_checks_passed_unapproved",
            license_status="captured_unreviewed",
            immutable_at=now,
        )
        self.session.add(artifact_set)
        self.session.flush()
        for ordinal, item in enumerate(receipt.files):
            artifact = ModelArtifact(
                revision_id=revision.id,
                filename=item.filename,
                artifact_type=item.artifact_type,
                serialization_format=item.serialization_format,
                sha256=item.sha256,
                size_bytes=item.size_bytes,
                status="verified",
                security_status="static_checks_passed_unapproved",
                license_status="captured_unreviewed",
                verification_details={
                    "risk_flags": [],
                    "import_method": "verified_local_ollama",
                    "manifest_digest": request.manifest_digest,
                },
                quarantined=False,
                verified_at=now,
                immutable_at=now,
            )
            self.session.add(artifact)
            self.session.flush()
            self.session.add_all(
                [
                    ArtifactSetMember(
                        artifact_set_id=artifact_set.id,
                        artifact_id=artifact.id,
                        ordinal=ordinal,
                        required=True,
                    ),
                    ArtifactLocation(
                        artifact_id=artifact.id,
                        storage_root_id=storage.id,
                        relative_path=relative + "/" + item.filename,
                        status="verified",
                        size_bytes=item.size_bytes,
                        observed_sha256=item.sha256,
                        last_checked_at=now,
                    ),
                ]
            )
        self.audit.write(
            "LOCAL_OLLAMA_ARTIFACT_SET_IMPORTED",
            "artifact_set",
            str(artifact_set.id),
            {
                "manifest_digest": request.manifest_digest,
                "weight_sha256": weight.sha256,
                "extra_weight_count": len(weights) - 1,
                "file_count": len(names),
                "production": False,
            },
        )
        self.session.commit()
        return self._result(model, revision, artifact_set, receipt, weight)

    @staticmethod
    def _result(
        model: Model,
        revision: ModelRevision,
        artifact_set: ArtifactSet,
        receipt: StagingReceipt,
        weight: StagedFile,
    ) -> dict[str, Any]:
        return {
            "model_id": str(model.id),
            "revision_id": str(revision.id),
            "artifact_set_id": str(artifact_set.id),
            "manifest_digest": receipt.manifest_digest,
            "weight_sha256": weight.sha256,
            "alias": receipt.alias,
            "production": False,
        }
