"""Stage an already-installed exact Ollama model; no downloads, inference or secret access."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

PRIMARY_WEIGHT_MEDIA = "application/vnd.ollama.image.model"
#: Extra GGUF weight layers some packages carry beside the primary weight (a vision projector, a
#: speculative-decoding draft model). They are weights, not metadata, and are verified as GGUF.
EXTRA_WEIGHT_MEDIA = frozenset(
    {"application/vnd.ollama.image.projector", "application/vnd.ollama.image.draft"}
)
METADATA_MEDIA = frozenset(
    {
        "application/vnd.docker.container.image.v1+json",
        "application/vnd.ollama.image.template",
        "application/vnd.ollama.image.params",
        "application/vnd.ollama.image.system",
        "application/vnd.ollama.image.license",
        "application/vnd.ollama.image.messages",
    }
)


def confined_path(root: Path, relative: Path) -> Path:
    current = root
    for segment in relative.parts:
        current = current / segment
        if current.is_symlink():
            raise ValueError("SYMLINK_STORAGE_BOUNDARY")
    if root not in current.resolve().parents:
        raise ValueError("STORAGE_PATH_INVALID")
    return current


def copy_verified(source: Path, destination: Path, digest: str, size: int) -> None:
    with tempfile.NamedTemporaryFile(
        dir=destination.parent, prefix=".staging-", delete=False
    ) as handle:
        temporary = Path(handle.name)
    try:
        shutil.copyfile(source, temporary)
        if digest_file(temporary) != (digest, size):
            raise ValueError("STAGED_ARTIFACT_CORRUPT")
        # Link atomically without replacing existing identities, then remove our temporary name.
        os.link(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def digest_file(path: Path) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def stage(
    source_models: Path,
    source_tag: str,
    expected_digest: str,
    artifacts_root: Path,
    model_store: Path,
) -> dict[str, Any]:
    if not re.fullmatch(
        r"[a-z0-9][a-z0-9._-]*:[a-zA-Z0-9._-]+", source_tag
    ) or not re.fullmatch(r"[a-f0-9]{64}", expected_digest):
        raise ValueError("IDENTITY_INVALID")
    source, artifacts, store = (
        source_models.resolve(),
        artifacts_root.resolve(),
        model_store.resolve(),
    )
    if any(
        left == right or left in right.parents or right in left.parents
        for left, right in ((source, artifacts), (source, store), (artifacts, store))
    ):
        raise ValueError("STORAGE_BOUNDARIES_OVERLAP")
    name, tag = source_tag.split(":", 1)
    manifest_path = confined_path(
        source, Path("manifests") / "registry.ollama.ai" / "library" / name / tag
    )
    if (
        manifest_path.is_symlink()
        or not manifest_path.is_file()
        or manifest_path.stat().st_size > 1024 * 1024
    ):
        raise ValueError("MANIFEST_MISSING")
    raw = manifest_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_digest:
        raise ValueError("MANIFEST_DIGEST_CHANGED")
    manifest = json.loads(raw)
    rows = [manifest["config"], *manifest["layers"]]
    if any(
        item.get("mediaType")
        not in {PRIMARY_WEIGHT_MEDIA, *EXTRA_WEIGHT_MEDIA, *METADATA_MEDIA}
        for item in rows
    ):
        raise ValueError("LAYER_MEDIA_TYPE_UNSUPPORTED")
    weights = [item for item in manifest["layers"] if item["mediaType"] == PRIMARY_WEIGHT_MEDIA]
    if len(weights) != 1:
        raise ValueError("WEIGHT_VARIANT_UNSUPPORTED")
    total = sum(int(item["size"]) for item in rows)
    artifacts.mkdir(parents=True, exist_ok=True)
    store.mkdir(parents=True, exist_ok=True)
    if (
        shutil.disk_usage(artifacts).free < total + 1024**3
        or shutil.disk_usage(store).free < total + 1024**3
    ):
        raise ValueError("STORAGE_CAPACITY_INSUFFICIENT")
    relative = "local-ollama/" + expected_digest
    target = confined_path(artifacts, Path(relative))
    target.mkdir(parents=True, exist_ok=True)
    confined_path(store, Path("blobs")).mkdir(parents=True, exist_ok=True)
    files = []
    for item in rows:
        digest = str(item["digest"]).removeprefix("sha256:")
        if not re.fullmatch(r"[a-f0-9]{64}", digest) or int(item["size"]) <= 0:
            raise ValueError("LAYER_IDENTITY_INVALID")
        source_blob = confined_path(source, Path("blobs") / ("sha256-" + digest))
        if (
            source_blob.is_symlink()
            or not source_blob.is_file()
            or digest_file(source_blob) != (digest, int(item["size"]))
        ):
            raise ValueError("SOURCE_LAYER_DIGEST_CHANGED")
        primary = item["mediaType"] == PRIMARY_WEIGHT_MEDIA
        weight = primary or item["mediaType"] in EXTRA_WEIGHT_MEDIA
        if weight:
            with source_blob.open("rb") as handle:
                if handle.read(4) != b"GGUF":
                    raise ValueError("WEIGHT_FORMAT_INVALID")
        filename = "model.gguf" if primary else "layer-" + digest + ".blob"
        staged = target / filename
        if staged.exists():
            if staged.is_symlink() or digest_file(staged) != (
                digest,
                int(item["size"]),
            ):
                raise ValueError("STAGED_ARTIFACT_CONFLICT")
        else:
            copy_verified(source_blob, staged, digest, int(item["size"]))
        staged.chmod(0o444)
        installed = store / "blobs" / ("sha256-" + digest)
        if installed.exists():
            if installed.is_symlink() or digest_file(installed) != (
                digest,
                int(item["size"]),
            ):
                raise ValueError("DEDICATED_STORE_CONFLICT")
        else:
            try:
                os.link(staged, installed)
            except OSError:
                copy_verified(staged, installed, digest, int(item["size"]))
            installed.chmod(0o444)
        files.append(
            {
                "filename": filename,
                "sha256": digest,
                "size_bytes": int(item["size"]),
                "artifact_type": "weights" if weight else "configuration",
                "serialization_format": "gguf" if weight else "ollama_metadata",
            }
        )
    alias = "modelforge-" + expected_digest + ":approved"
    manifest_targets = [
        target / "ollama-manifest.json",
        store
        / "manifests"
        / "registry.ollama.ai"
        / "library"
        / ("modelforge-" + expected_digest)
        / "approved",
    ]
    for path in manifest_targets:
        boundary = artifacts if path.is_relative_to(artifacts) else store
        confined_path(boundary, path.relative_to(boundary))
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and (path.is_symlink() or path.read_bytes() != raw):
            raise ValueError("MANIFEST_TARGET_CONFLICT")
        if not path.exists():
            path.write_bytes(raw)
        path.chmod(0o444)
    files.append(
        {
            "filename": "ollama-manifest.json",
            "sha256": expected_digest,
            "size_bytes": len(raw),
            "artifact_type": "configuration",
            "serialization_format": "json",
        }
    )
    receipt = {
        "version": 1,
        "source_tag": source_tag,
        "manifest_digest": expected_digest,
        "alias": alias,
        "relative_parent": relative,
        "files": files,
    }
    receipt_path = target / "import-receipt.json"
    encoded = json.dumps(receipt, sort_keys=True, indent=2).encode()
    if receipt_path.exists() and receipt_path.read_bytes() != encoded:
        raise ValueError("RECEIPT_CONFLICT")
    if not receipt_path.exists():
        receipt_path.write_bytes(encoded)
    receipt_path.chmod(0o444)
    return {
        "manifest_digest": expected_digest,
        "alias": alias,
        "relative_parent": relative,
        "file_count": len(files),
        "total_size_bytes": sum(item["size_bytes"] for item in files),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-models", type=Path, required=True)
    parser.add_argument("--source-tag", required=True)
    parser.add_argument("--expected-digest", required=True)
    parser.add_argument("--artifacts-root", type=Path, required=True)
    parser.add_argument("--model-store", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                stage(
                    args.source_models,
                    args.source_tag,
                    args.expected_digest,
                    args.artifacts_root,
                    args.model_store,
                )
            )
        )
    except (ValueError, KeyError, OSError):
        print(json.dumps({"status": "failed", "code": "LOCAL_ARTIFACT_STAGING_FAILED"}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
