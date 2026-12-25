from __future__ import annotations

import hashlib
import importlib.util
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.domain.runtime import RuntimeEnvironmentCreate, RuntimeProfileCreate
from modelforge_api.persistence.models import (
    ArtifactSet,
    ArtifactSetMember,
    ModelArtifact,
    ModelRevision,
    StorageRoot,
)
from modelforge_api.services.ollama_import import LocalOllamaImport, OllamaImportService
from modelforge_api.services.registry import RegistryConflict
from tests.test_runtime import setup_runtime

pytest_plugins = ["tests.test_runtime"]


PROJECTOR = "application/vnd.ollama.image.projector"
DRAFT = "application/vnd.ollama.image.draft"
GEMMA4_LAYERS = (
    (b"GGUFfixture-projector", PROJECTOR),
    (b"GGUFfixture-weight", "application/vnd.ollama.image.model"),
    (b"GGUFfixture-draft", DRAFT),
    (b"Apache License 2.0", "application/vnd.ollama.image.license"),
)


def staged(tmp_path: Path, extra_layers=()):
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
    ) + (tuple(extra_layers) or ((b"GGUFfixture-weight", "application/vnd.ollama.image.model"),)):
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


def import_request(root: StorageRoot, digest: str) -> LocalOllamaImport:
    return LocalOllamaImport(
        storage_root_id=root.id,
        manifest_digest=digest,
        model_key="gemma4-local",
        display_name="Gemma 4 local",
        provider="Google",
        license_identifier="Apache-2.0",
    )


def rewrite_receipt(artifacts: Path, digest: str, change) -> None:
    path = artifacts / "local-ollama" / digest / "import-receipt.json"
    receipt = json.loads(path.read_bytes())
    change(receipt)
    path.chmod(0o644)
    path.write_text(json.dumps(receipt))


def test_staging_classifies_projector_and_draft_as_gguf_weights(tmp_path: Path) -> None:
    artifacts, digest, *_ = staged(tmp_path, GEMMA4_LAYERS)
    receipt = json.loads((artifacts / "local-ollama" / digest / "import-receipt.json").read_bytes())
    kinds = {
        hashlib.sha256(content).hexdigest(): media for content, media in GEMMA4_LAYERS
    }
    files = {item["sha256"]: item for item in receipt["files"]}
    for sha, media in kinds.items():
        item = files[sha]
        if media in {PROJECTOR, DRAFT}:
            assert (item["artifact_type"], item["serialization_format"]) == ("weights", "gguf")
            assert item["filename"] == "layer-" + sha + ".blob"
        elif media.endswith("image.model"):
            assert item["filename"] == "model.gguf" and item["artifact_type"] == "weights"
        else:
            assert item["artifact_type"] == "configuration"


@pytest.mark.parametrize(
    ("layers", "code"),
    [
        (((b"GGUFw", "application/vnd.ollama.image.model"),
          (b"adapter", "application/vnd.ollama.image.adapter")), "LAYER_MEDIA_TYPE_UNSUPPORTED"),
        (((b"not-gguf-projector", PROJECTOR),
          (b"GGUFw", "application/vnd.ollama.image.model")), "WEIGHT_FORMAT_INVALID"),
        (((b"GGUFdraft", DRAFT),), "WEIGHT_VARIANT_UNSUPPORTED"),
    ],
)
def test_staging_refuses_unknown_layers_and_non_gguf_extra_weights(
    tmp_path: Path, layers, code: str
) -> None:
    with pytest.raises(ValueError, match=code):
        staged(tmp_path, layers)


def test_import_registers_projector_and_draft_and_profile_keeps_primary_weight(
    session: Session, tmp_path: Path
) -> None:
    runtime, *_ = setup_runtime(session)
    root = session.scalar(select(StorageRoot))
    artifacts, digest, *_ = staged(tmp_path, GEMMA4_LAYERS)
    service = OllamaImportService(session, artifacts)
    result = service.import_set(import_request(root, digest))
    assert service.import_set(import_request(root, digest)) == result
    primary = hashlib.sha256(b"GGUFfixture-weight").hexdigest()
    assert result["weight_sha256"] == primary
    artifact_set = session.get(ArtifactSet, uuid.UUID(result["artifact_set_id"]))
    members = session.scalars(
        select(ModelArtifact)
        .join(ArtifactSetMember, ArtifactSetMember.artifact_id == ModelArtifact.id)
        .where(ArtifactSetMember.artifact_set_id == artifact_set.id)
        .order_by(ArtifactSetMember.ordinal)
    ).all()
    weights = [item for item in members if item.artifact_type == "weights"]
    assert len(weights) == 3 and all(item.serialization_format == "gguf" for item in weights)
    # The projector precedes the primary weight in the manifest; the profile must still pin
    # the primary weight, which is what the worker compares with the manifest's model layer.
    assert weights[0].filename != "model.gguf"
    environment = runtime.create_environment(RuntimeEnvironmentCreate(
        name="Ollama fixture", adapter="ollama", runtime_version="0.13.0",
        image_repository="runtime-worker", image_digest="sha256:" + "a" * 64,
        python_version="3.12", supported_formats=["gguf", "json", "ollama_metadata"],
        supported_modalities=["text_generation"], package_versions={},
    ))
    profile = runtime.create_profile(RuntimeProfileCreate(
        name="Gemma profile", runtime_environment_id=environment.id,
        artifact_set_id=artifact_set.id, modality="text_generation", max_sequence_length=8192,
        launch_parameters={"ollama_model": "modelforge-" + digest + ":approved",
                           "ollama_manifest_digest": digest},
    ))
    assert runtime.profile(profile.id).artifact_sha256 == primary


@pytest.mark.parametrize("media", [PROJECTOR, DRAFT])
def test_import_refuses_extra_weight_recorded_as_configuration(
    session: Session, tmp_path: Path, media: str
) -> None:
    setup_runtime(session)
    root = session.scalar(select(StorageRoot))
    artifacts, digest, *_ = staged(tmp_path, GEMMA4_LAYERS)
    sha = hashlib.sha256(next(c for c, m in GEMMA4_LAYERS if m == media)).hexdigest()

    def demote(receipt: dict) -> None:
        for item in receipt["files"]:
            if item["sha256"] == sha:
                item["artifact_type"], item["serialization_format"] = "configuration", "ollama_metadata"

    rewrite_receipt(artifacts, digest, demote)
    with pytest.raises(RegistryConflict):
        OllamaImportService(session, artifacts).import_set(import_request(root, digest))
    assert session.scalar(select(ModelRevision).where(ModelRevision.resolved_commit_sha == digest)) is None


def test_import_refuses_extra_weight_without_gguf_magic(session: Session, tmp_path: Path) -> None:
    setup_runtime(session)
    root = session.scalar(select(StorageRoot))
    artifacts, digest, *_ = staged(tmp_path, GEMMA4_LAYERS)
    sha = hashlib.sha256(b"GGUFfixture-projector").hexdigest()
    blob = artifacts / "local-ollama" / digest / ("layer-" + sha + ".blob")
    fake = b"XXXXfixture-projector"
    blob.chmod(0o644)
    blob.write_bytes(fake)

    def point(receipt: dict) -> None:
        for item in receipt["files"]:
            if item["sha256"] == sha:
                item["sha256"] = hashlib.sha256(fake).hexdigest()

    rewrite_receipt(artifacts, digest, point)
    with pytest.raises(RegistryConflict):
        OllamaImportService(session, artifacts).import_set(import_request(root, digest))


def test_import_refuses_unrecognized_manifest_layer(session: Session, tmp_path: Path) -> None:
    setup_runtime(session)
    root = session.scalar(select(StorageRoot))
    artifacts, digest, *_ = staged(tmp_path, GEMMA4_LAYERS)
    manifest = artifacts / "local-ollama" / digest / "ollama-manifest.json"
    data = json.loads(manifest.read_bytes())
    data["layers"][0]["mediaType"] = "application/vnd.ollama.image.adapter"
    raw = json.dumps(data).encode()
    manifest.chmod(0o644)
    manifest.write_bytes(raw)
    new_digest = hashlib.sha256(raw).hexdigest()
    target = artifacts / "local-ollama" / new_digest
    (artifacts / "local-ollama" / digest).rename(target)

    def retarget(receipt: dict) -> None:
        receipt["manifest_digest"] = new_digest
        receipt["alias"] = "modelforge-" + new_digest + ":approved"
        receipt["relative_parent"] = "local-ollama/" + new_digest
        for item in receipt["files"]:
            if item["filename"] == "ollama-manifest.json":
                item["sha256"], item["size_bytes"] = new_digest, len(raw)

    rewrite_receipt(artifacts, new_digest, retarget)
    with pytest.raises(RegistryConflict):
        OllamaImportService(session, artifacts).import_set(import_request(root, new_digest))
