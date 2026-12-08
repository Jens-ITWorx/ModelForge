from __future__ import annotations

import hashlib
import json
import os
import shutil
import ssl
import struct
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from urllib.parse import quote

import certifi
import httpx
from modelforge_api.domain.acquisition import (
    AgentArtifactJobLease,
    AgentJobComplete,
    AgentJobFailure,
    AgentJobProgress,
    CompletedFile,
)

from modelforge_node_agent.settings import AgentSettings


class AcquisitionFailure(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class AcquisitionCancelled(AcquisitionFailure):
    def __init__(self) -> None:
        super().__init__("cancelled", "artifact acquisition was cancelled")


def _confined(base: Path, candidate: Path) -> Path:
    resolved_base = base.resolve()
    resolved = candidate.resolve()
    if resolved != resolved_base and resolved_base not in resolved.parents:
        raise AcquisitionFailure("path_escape", "artifact path escaped its approved storage root")
    return resolved


def _relative_path(value: str) -> PurePosixPath:
    path = PurePosixPath(value.replace("\\", "/"))
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise AcquisitionFailure("invalid_path", "upstream file path is not confined")
    return path


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _inspect_file(path: Path, plan_file: Any) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if path.is_symlink():
        return [{"type": "symlink", "status": "blocked", "severity": "block", "evidence": {}}]
    risks = set(plan_file.risk_flags)
    if "pickle_or_executable_serialization" in risks:
        findings.append(
            {
                "type": "serialization",
                "status": "blocked",
                "severity": "block",
                "evidence": {"format": plan_file.file_format},
            }
        )
    if plan_file.file_format == "python" or "remote_code" in risks:
        findings.append(
            {
                "type": "remote_code",
                "status": "blocked",
                "severity": "block",
                "evidence": {"trust_remote_code": False},
            }
        )
    if plan_file.file_format == "safetensors":
        with path.open("rb") as handle:
            raw = handle.read(8)
            if len(raw) != 8:
                raise AcquisitionFailure(
                    "invalid_safetensors", f"truncated safetensors header: {plan_file.path}"
                )
            header_size = struct.unpack("<Q", raw)[0]
            if header_size > 100 * 1024 * 1024 or header_size > path.stat().st_size - 8:
                raise AcquisitionFailure(
                    "invalid_safetensors", f"unsafe safetensors header: {plan_file.path}"
                )
            try:
                header = json.loads(handle.read(header_size))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise AcquisitionFailure(
                    "invalid_safetensors", f"invalid safetensors JSON header: {plan_file.path}"
                ) from exc
            if not isinstance(header, dict):
                raise AcquisitionFailure(
                    "invalid_safetensors", f"invalid safetensors structure: {plan_file.path}"
                )
        findings.append(
            {
                "type": "safetensors_header",
                "status": "passed",
                "severity": "info",
                "evidence": {"header_bytes": header_size, "tensor_entries": len(header)},
            }
        )
    if plan_file.file_format == "json" and path.stat().st_size <= 16 * 1024 * 1024:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = None
        if isinstance(payload, dict) and payload.get("auto_map"):
            findings.append(
                {
                    "type": "remote_code_configuration",
                    "status": "blocked",
                    "severity": "block",
                    "evidence": {"auto_map_present": True, "trust_remote_code": False},
                }
            )
    if not findings:
        findings.append(
            {
                "type": "file_policy",
                "status": "passed",
                "severity": "info",
                "evidence": {"format": plan_file.file_format},
            }
        )
    return findings


class ArtifactAcquirer:
    def __init__(self, settings: AgentSettings, transport: Any, credential: str) -> None:
        self.settings = settings
        self.transport = transport
        self.credential = credential

    def _progress(
        self,
        lease: AgentArtifactJobLease,
        status: Literal["claimed", "downloading", "verifying", "promoting"],
        progress_bytes: int,
        current_file: str | None,
        quarantine_relative_path: str | None,
    ) -> None:
        response = self.transport.artifact_progress(
            str(lease.job_id),
            AgentJobProgress(
                lease_token=lease.lease_token,
                status=status,
                progress_bytes=progress_bytes,
                current_file=current_file,
                quarantine_relative_path=quarantine_relative_path,
            ).model_dump(mode="json"),
            self.credential,
        )
        if response.get("cancel_requested"):
            raise AcquisitionCancelled()

    def _download(
        self,
        client: httpx.Client,
        lease: AgentArtifactJobLease,
        plan_file: Any,
        destination: Path,
        progress_before: int,
        quarantine_relative_path: str,
    ) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_suffix(destination.suffix + ".part")
        offset = partial.stat().st_size if partial.is_file() else 0
        if offset > plan_file.size_bytes:
            partial.unlink()
            offset = 0
        elif offset == plan_file.size_bytes:
            # A transport may fail while closing a response after every expected byte was
            # durably written. Treat the complete partial as resumable input and let the
            # normal verification phase decide whether its digest is acceptable.
            os.replace(partial, destination)
            return
        headers: dict[str, str] = {}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        token = self.settings.hf_token
        if token and token.get_secret_value():
            headers["Authorization"] = f"Bearer {token.get_secret_value()}"
        url = (
            "https://huggingface.co/"
            f"{quote(lease.repository_id, safe='/')}/resolve/"
            f"{quote(lease.resolved_commit_sha, safe='')}/{quote(plan_file.path, safe='/')}"
        )
        with client.stream("GET", url, headers=headers) as response:
            response.raise_for_status()
            append = offset > 0 and response.status_code == 206
            if not append:
                offset = 0
            mode = "ab" if append else "wb"
            last_report = offset
            with partial.open(mode) as handle:
                for chunk in response.iter_bytes(1024 * 1024):
                    if offset + len(chunk) > plan_file.size_bytes:
                        raise AcquisitionFailure(
                            "download_size_mismatch",
                            f"download exceeded declared size for {plan_file.path}",
                            retryable=False,
                        )
                    handle.write(chunk)
                    offset += len(chunk)
                    if offset - last_report >= 8 * 1024 * 1024:
                        self._progress(
                            lease,
                            "downloading",
                            progress_before + offset,
                            plan_file.path,
                            quarantine_relative_path,
                        )
                        last_report = offset
                handle.flush()
                os.fsync(handle.fileno())
        if offset != plan_file.size_bytes:
            raise AcquisitionFailure(
                "download_size_mismatch",
                f"downloaded size mismatch for {plan_file.path}",
                retryable=True,
            )
        os.replace(partial, destination)

    def execute(self, raw_lease: dict[str, Any]) -> None:
        lease = AgentArtifactJobLease.model_validate(raw_lease)
        configured_root = self.settings.artifact_path.resolve()
        root = _confined(configured_root, Path(lease.target_root))
        root.mkdir(parents=True, exist_ok=True)
        if root.is_symlink():
            raise AcquisitionFailure("symlink_root", "approved artifact root is a symlink")
        usage = shutil.disk_usage(root)
        reserve = max(lease.reserve_bytes, usage.total * lease.reserve_percent // 100)
        if lease.total_size_bytes > max(0, usage.free - reserve):
            raise AcquisitionFailure("capacity_changed", "execution capacity preflight failed")
        safe_repo = lease.repository_id.replace("/", "--").replace("\\", "--")
        final = _confined(root, root / "repositories" / safe_repo / lease.resolved_commit_sha)
        stage = _confined(root, root / ".quarantine" / str(lease.job_id))
        reconcile_promoted = final.exists()
        if reconcile_promoted:
            existing_manifest = final / ".modelforge-manifest.json"
            if not existing_manifest.is_file():
                raise AcquisitionFailure(
                    "promotion_conflict", "existing target has no ModelForge manifest"
                )
            existing = json.loads(existing_manifest.read_text(encoding="utf-8"))
            if (
                existing.get("repository_id") != lease.repository_id
                or existing.get("resolved_commit_sha") != lease.resolved_commit_sha
            ):
                raise AcquisitionFailure("promotion_conflict", "existing target provenance differs")
        else:
            stage.mkdir(parents=True, exist_ok=True)
        worktree = final if reconcile_promoted else stage
        quarantine_relative = stage.relative_to(root).as_posix()
        self._progress(lease, "claimed", 0, None, quarantine_relative)
        completed: list[CompletedFile] = []
        progress = 0
        with httpx.Client(
            timeout=self.settings.artifact_download_timeout_seconds,
            follow_redirects=True,
            verify=ssl.create_default_context(cafile=certifi.where()),
        ) as client:
            for plan_file in lease.files:
                relative = _relative_path(plan_file.path)
                destination = _confined(worktree, worktree.joinpath(*relative.parts))
                if not destination.is_file():
                    if reconcile_promoted:
                        raise AcquisitionFailure(
                            "promotion_conflict",
                            f"promoted set is incomplete: {plan_file.path}",
                        )
                    self._download(
                        client,
                        lease,
                        plan_file,
                        destination,
                        progress,
                        quarantine_relative,
                    )
                self._progress(
                    lease,
                    "verifying",
                    progress + plan_file.size_bytes,
                    plan_file.path,
                    quarantine_relative,
                )
                digest, size = _hash_file(destination)
                if size != plan_file.size_bytes:
                    raise AcquisitionFailure(
                        "verification_size_mismatch", f"size mismatch for {plan_file.path}"
                    )
                if plan_file.upstream_sha256 and digest != plan_file.upstream_sha256:
                    raise AcquisitionFailure(
                        "verification_digest_mismatch", f"digest mismatch for {plan_file.path}"
                    )
                inspections = _inspect_file(destination, plan_file)
                if any(item["severity"] == "block" for item in inspections):
                    raise AcquisitionFailure(
                        "static_inspection_blocked", f"static inspection blocked {plan_file.path}"
                    )
                progress += size
                completed.append(
                    CompletedFile(
                        path=plan_file.path,
                        relative_path="pending",
                        size_bytes=size,
                        sha256=digest,
                        inspections=inspections,
                    )
                )
        self._progress(lease, "promoting", progress, None, quarantine_relative)
        if not reconcile_promoted:
            final.parent.mkdir(parents=True, exist_ok=True)
            manifest = {
                "job_id": str(lease.job_id),
                "repository_id": lease.repository_id,
                "resolved_commit_sha": lease.resolved_commit_sha,
                "files": [item.model_dump(mode="json") for item in completed],
            }
            (stage / ".modelforge-manifest.json").write_text(
                json.dumps(manifest, sort_keys=True, indent=2), encoding="utf-8"
            )
            os.replace(stage, final)
        promoted_base = final.relative_to(root).as_posix()
        promoted_files = [
            item.model_copy(update={"relative_path": f"{promoted_base}/{item.path}"})
            for item in completed
        ]
        after = shutil.disk_usage(root)
        self.transport.artifact_complete(
            str(lease.job_id),
            AgentJobComplete(
                lease_token=lease.lease_token,
                promoted_relative_path=promoted_base,
                capacity_observation={
                    "capacity_bytes": after.total,
                    "free_bytes": after.free,
                    "reserve_bytes": reserve,
                    "agent_path": str(root),
                },
                files=promoted_files,
            ).model_dump(mode="json"),
            self.credential,
        )

    def fail(self, raw_lease: dict[str, Any], error: AcquisitionFailure) -> None:
        lease = AgentArtifactJobLease.model_validate(raw_lease)
        self.transport.artifact_fail(
            str(lease.job_id),
            AgentJobFailure(
                lease_token=lease.lease_token,
                error_code=error.code,
                error_message=str(error),
                retryable=error.retryable,
                details={"exception_type": type(error).__name__},
            ).model_dump(mode="json"),
            self.credential,
        )
