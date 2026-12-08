"""Idempotent, secret-free reconciliation of repository inventory into project identities."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modelforge_api.domain.portfolio import (
    PROJECT_LINK_CLASSIFICATIONS,
    PortfolioCodeEvidence,
    PortfolioInventoryResponse,
    PortfolioReconcileRequest,
    PortfolioReconcileResponse,
    PortfolioRepositoryInput,
    PortfolioRepositoryView,
    PortfolioRuntimeEvidence,
)
from modelforge_api.persistence.models import (
    PortfolioReconciliationRun,
    PortfolioRepositoryObservation,
    Project,
)
from modelforge_api.services.audit import AuditContext, AuditWriter


class PortfolioRegistryError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def snapshot_digest(request: PortfolioReconcileRequest) -> str:
    """Hash normalized, order-independent content so replay does not depend on JSON formatting."""

    payload = request.model_dump(mode="json")
    repositories = cast(list[dict[str, Any]], payload["repositories"])
    for repository in repositories:
        repository["code_evidence"] = sorted(
            repository["code_evidence"],
            key=lambda item: (item["path"], item["signal"], tuple(item["capabilities"])),
        )
        repository["runtime_evidence"] = sorted(
            repository["runtime_evidence"], key=lambda item: item["component"]
        )
        for evidence in repository["code_evidence"]:
            evidence["capabilities"] = sorted(evidence["capabilities"])
    payload["repositories"] = sorted(repositories, key=lambda item: item["external_repository_id"])
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class PortfolioRegistryService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def inventory(self) -> PortfolioInventoryResponse:
        rows = self.session.execute(
            select(PortfolioRepositoryObservation, Project)
            .outerjoin(Project, Project.id == PortfolioRepositoryObservation.project_id)
            .order_by(
                PortfolioRepositoryObservation.slug,
                PortfolioRepositoryObservation.external_repository_id,
            )
        ).all()
        return PortfolioInventoryResponse(
            repositories=[
                PortfolioRepositoryView(
                    id=str(repository.id),
                    project_key=repository.project_key,
                    project_name=project.name if project is not None else None,
                    project_id=str(project.id) if project is not None else None,
                    source_system=repository.source_system,
                    external_repository_id=repository.external_repository_id,
                    slug=repository.slug,
                    default_branch=repository.default_branch,
                    head_sha=repository.head_sha,
                    classification=repository.classification,
                    code_evidence=[
                        PortfolioCodeEvidence.model_validate(item)
                        for item in repository.code_evidence
                    ],
                    runtime_evidence=[
                        PortfolioRuntimeEvidence.model_validate(item)
                        for item in repository.runtime_evidence
                    ],
                    observed_at=_utc(repository.source_observed_at),
                    snapshot_id=repository.source_snapshot_id,
                    snapshot_digest=repository.source_snapshot_digest,
                    pending_head_sha=repository.pending_head_sha,
                    pending_default_branch=repository.pending_default_branch,
                    pending_project_key=repository.pending_project_key,
                    pending_classification=repository.pending_classification,
                    pending_code_evidence=[
                        PortfolioCodeEvidence.model_validate(item)
                        for item in (repository.pending_code_evidence or [])
                    ],
                    pending_observed_at=(
                        _utc(repository.pending_observed_at)
                        if repository.pending_observed_at
                        else None
                    ),
                    pending_snapshot_id=repository.pending_snapshot_id,
                    pending_snapshot_digest=repository.pending_snapshot_digest,
                    last_seen_at=_utc(repository.last_seen_at),
                    stale_at=_utc(repository.stale_at) if repository.stale_at else None,
                )
                for repository, project in rows
            ]
        )

    def reconcile(
        self, request: PortfolioReconcileRequest, audit_context: AuditContext
    ) -> PortfolioReconcileResponse:
        digest = snapshot_digest(request)
        try:
            existing_run = self.session.scalar(
                select(PortfolioReconciliationRun).where(
                    PortfolioReconciliationRun.source_system == request.source_system,
                    PortfolioReconciliationRun.snapshot_id == request.snapshot_id,
                )
            )
            if existing_run is not None:
                if existing_run.payload_digest != digest:
                    raise PortfolioRegistryError(
                        409,
                        "PORTFOLIO_SNAPSHOT_CONFLICT",
                        "snapshot ID was already used with different content",
                    )
                return self._run_response(existing_run, replayed=True)

            latest_complete = self.session.scalar(
                select(func.max(PortfolioReconciliationRun.observed_at)).where(
                    PortfolioReconciliationRun.source_system == request.source_system,
                    PortfolioReconciliationRun.complete.is_(True),
                    PortfolioReconciliationRun.stale_snapshot.is_(False),
                )
            )
            observation_time = _utc(request.observed_at)
            latest_complete_time = _utc(latest_complete) if latest_complete else None
            stale_snapshot = bool(
                latest_complete_time
                and (
                    observation_time < latest_complete_time
                    or (request.complete and observation_time <= latest_complete_time)
                )
            )
            counts = {
                "projects_created": 0,
                "repositories_created": 0,
                "repositories_updated": 0,
                "stale_observations": len(request.repositories) if stale_snapshot else 0,
                "repositories_marked_stale": 0,
                "runtime_observations_updated": 0,
                "head_changes_review_required": 0,
                "head_changes_accepted": 0,
            }
            seen_repository_ids = {item.external_repository_id for item in request.repositories}

            for item in request.repositories:
                repository = self.session.scalar(
                    select(PortfolioRepositoryObservation).where(
                        PortfolioRepositoryObservation.source_system == request.source_system,
                        PortfolioRepositoryObservation.external_repository_id
                        == item.external_repository_id,
                    )
                )
                if item.project_key is not None:
                    key_owner = self.session.scalar(
                        select(PortfolioRepositoryObservation).where(
                            PortfolioRepositoryObservation.source_system == request.source_system,
                            PortfolioRepositoryObservation.project_key == item.project_key,
                            PortfolioRepositoryObservation.external_repository_id
                            != item.external_repository_id,
                        )
                    )
                    if key_owner is not None:
                        raise PortfolioRegistryError(
                            409,
                            "PORTFOLIO_PROJECT_KEY_CONFLICT",
                            "project key is already proposed for another repository",
                        )
                project: Project | None = None
                if repository is not None and repository.project_id is not None:
                    project = self.session.get(Project, repository.project_id)
                    if project is None:
                        raise PortfolioRegistryError(
                            409,
                            "PORTFOLIO_PROJECT_MISSING",
                            "repository is linked to a missing project identity",
                        )
                    if item.project_key is not None and project.key != item.project_key:
                        raise PortfolioRegistryError(
                            409,
                            "PORTFOLIO_IDENTITY_CONFLICT",
                            "repository identity cannot be reassigned to another project",
                        )

                source_is_newer = repository is None or observation_time > _utc(
                    repository.last_seen_at
                )
                if not stale_snapshot and source_is_newer:
                    if repository is None:
                        project = (
                            self._project_for_observation(item, counts)
                            if item.classification in PROJECT_LINK_CLASSIFICATIONS
                            else None
                        )
                        repository = PortfolioRepositoryObservation(
                            project_id=project.id if project is not None else None,
                            project_key=item.project_key,
                            source_system=request.source_system,
                            external_repository_id=item.external_repository_id,
                            slug=item.slug,
                            default_branch=item.default_branch,
                            head_sha=item.head_sha,
                            classification=item.classification,
                            code_evidence=self._code_evidence(item),
                            runtime_evidence=[],
                            source_observed_at=observation_time,
                            source_snapshot_id=request.snapshot_id,
                            source_snapshot_digest=digest,
                            pending_head_sha=None,
                            pending_default_branch=None,
                            pending_project_key=None,
                            pending_classification=None,
                            pending_code_evidence=None,
                            pending_observed_at=None,
                            pending_snapshot_id=None,
                            pending_snapshot_digest=None,
                            last_seen_at=observation_time,
                            stale_at=None,
                        )
                        self.session.add(repository)
                        self.session.flush()
                        counts["repositories_created"] += 1
                    else:
                        repository.last_seen_at = observation_time
                        repository.stale_at = None
                        head_changed = (
                            item.head_sha != repository.head_sha
                            or item.default_branch != repository.default_branch
                        )
                        pending_review = repository.pending_head_sha is not None
                        if pending_review and item.accept_head_update and not self._pending_matches(
                            repository, item
                        ):
                            raise PortfolioRegistryError(
                                409,
                                "PORTFOLIO_PENDING_HEAD_CONFLICT",
                                "head acceptance must match the pending repository observation",
                            )
                        if pending_review and not item.accept_head_update:
                            if head_changed:
                                self._set_pending_head(
                                    repository, item, request, observation_time, digest
                                )
                            counts["head_changes_review_required"] += 1
                        elif head_changed and not item.accept_head_update:
                            self._set_pending_head(
                                repository, item, request, observation_time, digest
                            )
                            counts["head_changes_review_required"] += 1
                        else:
                            if (
                                repository.project_id is None
                                and item.classification in PROJECT_LINK_CLASSIFICATIONS
                            ):
                                project = self._project_for_observation(item, counts)
                                repository.project_id = project.id
                                repository.project_key = item.project_key
                            if repository.project_id is not None and item.project_key is not None:
                                linked_project = project or self.session.get(
                                    Project, repository.project_id
                                )
                                if linked_project is None or linked_project.key != item.project_key:
                                    raise PortfolioRegistryError(
                                        409,
                                        "PORTFOLIO_IDENTITY_CONFLICT",
                                        "repository identity cannot be reassigned to another project",
                                    )
                            elif repository.project_id is None:
                                repository.project_key = item.project_key
                            if head_changed:
                                counts["head_changes_accepted"] += 1
                            repository.slug = item.slug
                            repository.default_branch = item.default_branch
                            repository.head_sha = item.head_sha
                            repository.classification = item.classification
                            repository.code_evidence = self._code_evidence(item)
                            repository.source_observed_at = observation_time
                            repository.source_snapshot_id = request.snapshot_id
                            repository.source_snapshot_digest = digest
                            self._clear_pending_head(repository)
                            counts["repositories_updated"] += 1
                elif (
                    not stale_snapshot
                    and repository is not None
                    and (
                        observation_time < _utc(repository.last_seen_at)
                        or not self._source_matches(repository, item)
                    )
                ):
                    counts["stale_observations"] += 1

                if repository is not None:
                    counts["runtime_observations_updated"] += self._merge_runtime_evidence(
                        repository, item.runtime_evidence
                    )

            if request.complete and not stale_snapshot:
                for repository in self.session.scalars(
                    select(PortfolioRepositoryObservation).where(
                        PortfolioRepositoryObservation.source_system == request.source_system
                    )
                ):
                    if repository.external_repository_id in seen_repository_ids:
                        continue
                    repository_time = _utc(repository.last_seen_at)
                    if observation_time <= repository_time:
                        if observation_time < repository_time:
                            counts["stale_observations"] += 1
                        continue
                    if repository.stale_at is None or observation_time > _utc(repository.stale_at):
                        repository.stale_at = observation_time
                        counts["repositories_marked_stale"] += 1

            run = PortfolioReconciliationRun(
                source_system=request.source_system,
                snapshot_id=request.snapshot_id,
                payload_digest=digest,
                observed_at=observation_time,
                complete=request.complete,
                stale_snapshot=stale_snapshot,
                **counts,
            )
            self.session.add(run)
            self.session.flush()
            AuditWriter(self.session, context=audit_context).write(
                "PORTFOLIO_RECONCILED",
                "portfolio_snapshot",
                str(run.id),
                {
                    "source_system": run.source_system,
                    "snapshot_id": run.snapshot_id,
                    "payload_digest": run.payload_digest,
                    "complete": run.complete,
                    "stale_snapshot": run.stale_snapshot,
                    **counts,
                },
            )
            self.session.commit()
            return self._run_response(run, replayed=False)
        except PortfolioRegistryError:
            self.session.rollback()
            raise
        except IntegrityError as exc:
            self.session.rollback()
            persisted_run = self.session.scalar(
                select(PortfolioReconciliationRun).where(
                    PortfolioReconciliationRun.source_system == request.source_system,
                    PortfolioReconciliationRun.snapshot_id == request.snapshot_id,
                )
            )
            if persisted_run is not None:
                if persisted_run.payload_digest == digest:
                    return self._run_response(persisted_run, replayed=True)
                raise PortfolioRegistryError(
                    409,
                    "PORTFOLIO_SNAPSHOT_CONFLICT",
                    "snapshot ID was already used with different content",
                ) from exc
            raise PortfolioRegistryError(
                409,
                "PORTFOLIO_IDENTITY_CONFLICT",
                "repository or project identity conflicts with existing inventory",
            ) from exc
        except Exception:
            self.session.rollback()
            raise

    @staticmethod
    def _project_name(item: PortfolioRepositoryInput) -> str:
        return item.slug.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ").title()

    def _project_for_observation(
        self, item: PortfolioRepositoryInput, counts: dict[str, int]
    ) -> Project:
        if item.project_key is None:
            raise PortfolioRegistryError(
                422,
                "PORTFOLIO_PROJECT_KEY_REQUIRED",
                "project key is required before linking a local consumer or provider",
            )
        project = self.session.scalar(select(Project).where(Project.key == item.project_key))
        if project is None:
            project = Project(
                key=item.project_key,
                name=self._project_name(item),
                description=f"Repository inventory for {item.slug}.",
                active=True,
            )
            self.session.add(project)
            self.session.flush()
            counts["projects_created"] += 1
        linked_repository = self.session.scalar(
            select(PortfolioRepositoryObservation).where(
                PortfolioRepositoryObservation.project_id == project.id,
                PortfolioRepositoryObservation.external_repository_id
                != item.external_repository_id,
            )
        )
        if linked_repository is not None:
            raise PortfolioRegistryError(
                409,
                "PORTFOLIO_PROJECT_ALREADY_LINKED",
                "project identity is already linked to another repository",
            )
        return project

    @staticmethod
    def _code_evidence(item: PortfolioRepositoryInput) -> list[dict[str, Any]]:
        payloads = [evidence.model_dump(mode="json") for evidence in item.code_evidence]
        for evidence in payloads:
            evidence["capabilities"] = sorted(evidence["capabilities"])
        return sorted(
            payloads,
            key=lambda evidence: (
                evidence["path"], evidence["signal"], tuple(evidence["capabilities"])
            ),
        )

    @staticmethod
    def _source_matches(
        repository: PortfolioRepositoryObservation, item: PortfolioRepositoryInput
    ) -> bool:
        return (
            repository.slug == item.slug
            and repository.default_branch == item.default_branch
            and repository.head_sha == item.head_sha
            and repository.classification == item.classification
            and repository.code_evidence == PortfolioRegistryService._code_evidence(item)
        )

    @staticmethod
    def _clear_pending_head(repository: PortfolioRepositoryObservation) -> None:
        repository.pending_head_sha = None
        repository.pending_default_branch = None
        repository.pending_project_key = None
        repository.pending_classification = None
        repository.pending_code_evidence = None
        repository.pending_observed_at = None
        repository.pending_snapshot_id = None
        repository.pending_snapshot_digest = None

    @staticmethod
    def _set_pending_head(
        repository: PortfolioRepositoryObservation,
        item: PortfolioRepositoryInput,
        request: PortfolioReconcileRequest,
        observed_at: datetime,
        digest: str,
    ) -> None:
        repository.pending_head_sha = item.head_sha
        repository.pending_default_branch = item.default_branch
        repository.pending_project_key = item.project_key
        repository.pending_classification = item.classification
        repository.pending_code_evidence = PortfolioRegistryService._code_evidence(item)
        repository.pending_observed_at = observed_at
        repository.pending_snapshot_id = request.snapshot_id
        repository.pending_snapshot_digest = digest

    @staticmethod
    def _pending_matches(
        repository: PortfolioRepositoryObservation, item: PortfolioRepositoryInput
    ) -> bool:
        return (
            repository.pending_head_sha == item.head_sha
            and repository.pending_default_branch == item.default_branch
            and repository.pending_project_key == item.project_key
            and repository.pending_classification == item.classification
            and repository.pending_code_evidence == PortfolioRegistryService._code_evidence(item)
        )

    @staticmethod
    def _merge_runtime_evidence(
        repository: PortfolioRepositoryObservation,
        incoming: list[PortfolioRuntimeEvidence],
    ) -> int:
        if not incoming:
            return 0
        current = {
            evidence.component: evidence
            for evidence in (
                PortfolioRuntimeEvidence.model_validate(item)
                for item in repository.runtime_evidence
            )
        }
        updated = 0
        for evidence in incoming:
            previous = current.get(evidence.component)
            if previous is not None and _utc(evidence.observed_at) <= _utc(previous.observed_at):
                continue
            current[evidence.component] = evidence
            updated += 1
        if updated:
            repository.runtime_evidence = [
                item.model_dump(mode="json") for item in sorted(current.values(), key=lambda x: x.component)
            ]
        return updated

    @staticmethod
    def _run_response(
        run: PortfolioReconciliationRun, *, replayed: bool
    ) -> PortfolioReconcileResponse:
        return PortfolioReconcileResponse(
            source_system=run.source_system,
            snapshot_id=run.snapshot_id,
            snapshot_digest=run.payload_digest,
            observed_at=_utc(run.observed_at),
            complete=run.complete,
            replayed=replayed,
            stale_snapshot=run.stale_snapshot,
            projects_created=run.projects_created,
            repositories_created=run.repositories_created,
            repositories_updated=run.repositories_updated,
            stale_observations=run.stale_observations,
            repositories_marked_stale=run.repositories_marked_stale,
            runtime_observations_updated=run.runtime_observations_updated,
            head_changes_review_required=run.head_changes_review_required,
            head_changes_accepted=run.head_changes_accepted,
        )
