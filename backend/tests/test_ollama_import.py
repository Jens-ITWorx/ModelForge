from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.persistence.models import ArtifactSet, ModelRevision, StorageRoot
from modelforge_api.services.ollama_import import LocalOllamaImport, OllamaImportService
from modelforge_api.services.registry import RegistryConflict
from tests.test_runtime import setup_runtime

pytest_plugins = ["tests.test_runtime"]


def staged(tmp_path: Path):
    spec = importlib.util.spec_from_file_location(
        "stage_local_ollama",
        Path(__file__).parents[2] / "scripts/stage_ollama_assistant_artifacts.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source, artifacts, store = (tmp_path / name for name in ("source", "artifacts", "store"))
    (source / "blobs").mkdir(parents=True)
    layers = []
    for content, media in (
        (b'{"model_format":"gguf"}', "application/vnd.docker.container.image.v1+json"),
        (b"GGUFfixture-weight", "application/vnd.ollama.image.model"),
    ):
        digest = hashlib.sha256(content).hexdigest()
        (source / "blobs" / ("sha256-" + digest)).write_bytes(content)
        layers.append({"mediaType": media, "digest": "sha256:" + digest, "size": len(content)})
    raw = json.dumps({"schemaVersion": 2, "config": layers[0], "layers": layers[1:]}).encode()
    digest = hashlib.sha256(raw).hexdigest()
    manifest = source / "manifests/registry.ollama.ai/library/gpt-oss/20b"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(raw)
    result = module.stage(source, "gpt-oss:20b", digest, artifacts, store)
    assert module.stage(source, "gpt-oss:20b", digest, artifacts, store) == result
    return artifacts, digest, module, source, store


def test_local_import_registers_exact_unapproved_artifacts_and_is_idempotent(
    session: Session, tmp_path: Path
) -> None:
    setup_runtime(session)
    root = session.scalar(select(StorageRoot))
    artifacts, digest, *_ = staged(tmp_path)
    request = LocalOllamaImport(
        storage_root_id=root.id,
        manifest_digest=digest,
        model_key="gpt-oss-local",
        display_name="GPT OSS local",
        provider="OpenAI",
        license_identifier="Apache-2.0",
    )
    service = OllamaImportService(session, artifacts)
    result = service.import_set(request)
    assert result["manifest_digest"] == digest and result["production"] is False
    assert service.import_set(request) == result
    revision = session.scalar(
        select(ModelRevision).where(ModelRevision.resolved_commit_sha == digest)
    )
    artifact_set = session.scalar(select(ArtifactSet).where(ArtifactSet.revision_id == revision.id))
    assert (
        revision.approved_at is None
        and artifact_set.security_status == "static_checks_passed_unapproved"
    )
    assert artifact_set.file_count == 3 and artifact_set.status == "verified"


def test_local_import_rejects_changed_bytes_before_registry_write(
    session: Session, tmp_path: Path
) -> None:
    setup_runtime(session)
    root = session.scalar(select(StorageRoot))
    artifacts, digest, *_ = staged(tmp_path)
    weight = artifacts / "local-ollama" / digest / "model.gguf"
    weight.chmod(0o644)
    weight.write_bytes(b"GGUFchanged")
    request = LocalOllamaImport(
        storage_root_id=root.id,
        manifest_digest=digest,
        model_key="gpt-oss-local",
        display_name="GPT OSS local",
        provider="OpenAI",
        license_identifier="Apache-2.0",
    )
    with pytest.raises(RegistryConflict):
        OllamaImportService(session, artifacts).import_set(request)
    assert (
        session.scalar(select(ModelRevision).where(ModelRevision.resolved_commit_sha == digest))
        is None
    )


def test_staging_rejects_identity_drift_and_overlapping_storage(tmp_path: Path) -> None:
    artifacts, digest, module, source, store = staged(tmp_path)
    with pytest.raises(ValueError, match="MANIFEST_DIGEST_CHANGED"):
        module.stage(source, "gpt-oss:20b", "0" * 64, artifacts, store)
    with pytest.raises(ValueError, match="STORAGE_BOUNDARIES_OVERLAP"):
        module.stage(source, "gpt-oss:20b", digest, source / "nested", store)
