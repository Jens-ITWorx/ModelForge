from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any, Literal, Protocol

import httpx
from huggingface_hub import HfApi
from huggingface_hub.errors import (
    GatedRepoError,
    HfHubHTTPError,
    RepositoryNotFoundError,
    RevisionNotFoundError,
)


class HuggingFaceProviderError(RuntimeError):
    code = "huggingface_error"
    access_state = "error"


class HuggingFaceNotFound(HuggingFaceProviderError):
    code = "repository_not_found"
    access_state = "not_found"


class HuggingFaceGated(HuggingFaceProviderError):
    code = "repository_gated"
    access_state = "gated"


class HuggingFaceRevisionNotFound(HuggingFaceProviderError):
    code = "revision_not_found"
    access_state = "revision_not_found"


class HuggingFaceUnavailable(HuggingFaceProviderError):
    code = "provider_unavailable"
    access_state = "unavailable"


@dataclass(frozen=True)
class ProviderFile:
    path: str
    size_bytes: int | None
    blob_id: str | None
    upstream_sha256: str | None
    file_format: str
    role: str
    risk_flags: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderSnapshot:
    repository_id: str
    requested_revision: str
    resolved_commit_sha: str
    access_state: str
    metadata: dict[str, Any]
    card_metadata: dict[str, Any]
    security_metadata: dict[str, Any]
    source_updated_at: datetime | None
    files: tuple[ProviderFile, ...]


class HuggingFaceProvider(Protocol):
    def search(
        self, query: str, *, limit: int, sort: str, pipeline_tag: str | None
    ) -> list[dict[str, Any]]: ...

    def snapshot(self, repository_id: str, revision: str) -> ProviderSnapshot: ...


def classify_file(path: str) -> tuple[str, str, tuple[str, ...]]:
    suffix = PurePosixPath(path.lower()).suffix
    name = PurePosixPath(path.lower()).name
    risks: list[str] = []
    if suffix == ".safetensors":
        return "safetensors", "weights", ()
    if suffix == ".gguf":
        return "gguf", "weights", ()
    if suffix in {".bin", ".pt", ".pth", ".ckpt", ".pkl", ".pickle"}:
        risks.append("pickle_or_executable_serialization")
        return suffix.lstrip("."), "weights", tuple(risks)
    if suffix == ".py":
        return "python", "repository_code", ("remote_code",)
    if name.endswith(".safetensors.index.json"):
        return "json", "weight_index", ()
    if suffix in {".json", ".model", ".txt", ".tiktoken"}:
        role = "configuration" if "config" in name else "tokenizer"
        return suffix.lstrip("."), role, ()
    if suffix in {".md", ".rst"}:
        return suffix.lstrip("."), "documentation", ()
    return suffix.lstrip(".") or "unknown", "other", ()


def _card_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if hasattr(value, "to_dict"):
        result = value.to_dict()
        return dict(result) if isinstance(result, dict) else {}
    return dict(value) if isinstance(value, dict) else {}


def _lfs_value(lfs: Any, name: str) -> Any:
    if lfs is None:
        return None
    return lfs.get(name) if isinstance(lfs, dict) else getattr(lfs, name, None)


class OfficialHuggingFaceProvider:
    """Narrow adapter over the official huggingface_hub client; no HTML scraping."""

    def __init__(self, *, token: str | None = None, timeout: float = 30) -> None:
        # Explicit False disables ambient HF_TOKEN/cache credentials. The official public
        # provider endpoint is fixed; HF_ENDPOINT must not redirect credentials elsewhere.
        self.api = HfApi(endpoint="https://huggingface.co", token=token or False)
        self.token: str | Literal[False] = token or False
        self.timeout = timeout

    @staticmethod
    def _search_item(item: Any) -> dict[str, Any]:
        return {
            "repository_id": item.id,
            "resolved_commit_sha": getattr(item, "sha", None),
            "access_state": "gated"
            if getattr(item, "gated", False)
            else "private"
            if getattr(item, "private", False)
            else "public",
            "pipeline_tag": getattr(item, "pipeline_tag", None),
            "library_name": getattr(item, "library_name", None),
            "tags": list(getattr(item, "tags", None) or []),
            "downloads": getattr(item, "downloads", None),
            "likes": getattr(item, "likes", None),
            "last_modified": getattr(item, "last_modified", None),
        }

    def search(
        self, query: str, *, limit: int, sort: str, pipeline_tag: str | None
    ) -> list[dict[str, Any]]:
        try:
            items: Iterable[Any] = self.api.list_models(
                search=query,
                pipeline_tag=pipeline_tag,
                sort=sort,
                limit=limit,
                full=True,
                cardData=True,
                token=self.token,
            )
            return [self._search_item(item) for item in items]
        except (HfHubHTTPError, httpx.TimeoutException) as exc:
            raise HuggingFaceUnavailable("Hugging Face search is unavailable") from exc

    def snapshot(self, repository_id: str, revision: str) -> ProviderSnapshot:
        try:
            info = self.api.model_info(
                repository_id,
                revision=revision,
                timeout=self.timeout,
                securityStatus=True,
                files_metadata=True,
                token=self.token,
            )
        except GatedRepoError as exc:
            raise HuggingFaceGated(f"repository {repository_id} is gated") from exc
        except RevisionNotFoundError as exc:
            raise HuggingFaceRevisionNotFound(
                f"revision {revision} was not found for {repository_id}"
            ) from exc
        except RepositoryNotFoundError as exc:
            raise HuggingFaceNotFound(
                f"repository {repository_id} was not found or is private"
            ) from exc
        except (HfHubHTTPError, httpx.TimeoutException) as exc:
            raise HuggingFaceUnavailable(
                f"Hugging Face metadata is unavailable for {repository_id}"
            ) from exc
        files: list[ProviderFile] = []
        for sibling in info.siblings or []:
            file_format, role, risks = classify_file(sibling.rfilename)
            lfs = getattr(sibling, "lfs", None)
            files.append(
                ProviderFile(
                    path=sibling.rfilename,
                    size_bytes=getattr(sibling, "size", None) or _lfs_value(lfs, "size"),
                    blob_id=getattr(sibling, "blob_id", None),
                    upstream_sha256=_lfs_value(lfs, "sha256"),
                    file_format=file_format,
                    role=role,
                    risk_flags=risks,
                    metadata={
                        "lfs_pointer_size": _lfs_value(lfs, "pointer_size"),
                        "source": "huggingface_hub.model_info(files_metadata=true)",
                    },
                )
            )
        card = _card_dict(getattr(info, "card_data", None))
        if not info.sha:
            raise HuggingFaceUnavailable(
                f"Hugging Face did not resolve an exact commit for {repository_id}"
            )
        access = (
            "gated"
            if getattr(info, "gated", False)
            else "private"
            if getattr(info, "private", False)
            else "public"
        )
        return ProviderSnapshot(
            repository_id=info.id,
            requested_revision=revision,
            resolved_commit_sha=info.sha,
            access_state=access,
            metadata={
                "repository_id": info.id,
                "author": getattr(info, "author", None),
                "pipeline_tag": getattr(info, "pipeline_tag", None),
                "library_name": getattr(info, "library_name", None),
                "tags": list(getattr(info, "tags", None) or []),
                "downloads": getattr(info, "downloads", None),
                "likes": getattr(info, "likes", None),
                "gated": getattr(info, "gated", False),
                "private": getattr(info, "private", False),
                "source": "huggingface_hub.model_info",
            },
            card_metadata=card,
            security_metadata={
                "upstream_scanner": getattr(info, "security_repo_status", None),
                "evidence_only": True,
                "local_static_inspection": "not_run",
            },
            source_updated_at=getattr(info, "last_modified", None),
            files=tuple(sorted(files, key=lambda item: item.path)),
        )
