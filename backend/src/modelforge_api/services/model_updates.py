import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modelforge_api.domain.model_updates import (
    ModelUpdateNoticeResponse,
    ModelWatchCreate,
    ModelWatchResponse,
    ModelWatchUpdate,
)
from modelforge_api.persistence.models import (
    Model,
    ModelRevision,
    ModelUpdateNotice,
    ModelUpdateWatch,
)
from modelforge_api.services.acquisition import AcquisitionService, ProviderBoundaryError
from modelforge_api.services.audit import AuditContext, AuditWriter
from modelforge_api.services.registry import RegistryConflict, RegistryNotFound


class ModelUpdateService:
    def __init__(self, session: Session, acquisition: AcquisitionService, context: AuditContext) -> None:
        self.session = session
        self.acquisition = acquisition
        self.audit = AuditWriter(session, context=context)
        self.acquisition.audit = self.audit

    def watches(self, limit: int = 50, offset: int = 0) -> list[ModelWatchResponse]:
        return [ModelWatchResponse.model_validate(item) for item in self.session.scalars(
            select(ModelUpdateWatch).order_by(ModelUpdateWatch.id).limit(limit).offset(offset)
        )]

    def create(self, request: ModelWatchCreate) -> ModelWatchResponse:
        model = self.session.get(Model, request.model_id)
        revision = self.session.get(ModelRevision, request.baseline_revision_id)
        if model is None or revision is None:
            raise RegistryNotFound("model or baseline revision not found")
        if model.source_type != "huggingface" or revision.model_id != model.id:
            raise RegistryConflict("watch requires a Hugging Face model and its own exact revision")
        existing = self.session.scalar(select(ModelUpdateWatch).where(
            ModelUpdateWatch.model_id == model.id,
            ModelUpdateWatch.upstream_ref == request.upstream_ref,
        ))
        if existing:
            if existing.baseline_revision_id != revision.id:
                raise RegistryConflict("watch baseline requires an explicit tracking update; review the existing watch")
            return ModelWatchResponse.model_validate(existing)
        item = ModelUpdateWatch(id=uuid.uuid4(), model_id=model.id,
            baseline_revision_id=revision.id, baseline_commit_sha=revision.resolved_commit_sha,
            upstream_ref=request.upstream_ref)
        # The audit chain lock serializes admission, including the global watch limit.
        self.audit.write("MODEL_WATCH_CREATED", "model_update_watch", str(item.id),
                         {"model_id": str(model.id), "baseline_revision_id": str(revision.id)})
        if (self.session.scalar(select(func.count()).select_from(ModelUpdateWatch)) or 0) >= 100:
            self.session.rollback()
            raise RegistryConflict("maximum of 100 explicitly selected model watches reached")
        self.session.add(item)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise RegistryConflict("watch already exists; refresh the watch list") from exc
        return ModelWatchResponse.model_validate(item)

    def change(self, watch_id: uuid.UUID, request: ModelWatchUpdate) -> ModelWatchResponse:
        item = self.session.scalar(select(ModelUpdateWatch).where(
            ModelUpdateWatch.id == watch_id).with_for_update().execution_options(populate_existing=True))
        if item is None:
            raise RegistryNotFound("model watch not found")
        if item.version != request.expected_version or item.baseline_revision_id != request.expected_baseline_revision_id:
            raise RegistryConflict("model watch changed; refresh before changing tracking")
        revision = self.session.get(ModelRevision, request.baseline_revision_id)
        if revision is None:
            raise RegistryNotFound("baseline revision not found")
        if revision.model_id != item.model_id:
            raise RegistryConflict("watch baseline must belong to the same model")
        baseline_changed = revision.id != item.baseline_revision_id
        until = item.check_until
        if until is not None and until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        if baseline_changed and item.check_token is not None and until is not None and until > datetime.now(UTC):
            raise RegistryConflict("wait for the active check or pause the watch before changing its baseline")
        if not baseline_changed and item.enabled == request.enabled:
            return ModelWatchResponse.model_validate(item)
        previous = {"baseline_revision_id": str(item.baseline_revision_id),
                    "baseline_commit_sha": item.baseline_commit_sha, "enabled": item.enabled,
                    "version": item.version}
        item.enabled = request.enabled
        item.baseline_revision_id = revision.id
        item.baseline_commit_sha = revision.resolved_commit_sha
        item.version += 1
        if not item.enabled or baseline_changed:
            # Any result from the old check must fail its token fence, even after resume.
            item.check_token = None
            item.check_until = None
        if baseline_changed:
            item.last_checked_at = None
            item.last_error_code = None
        self.audit.write("MODEL_WATCH_TRACKING_CHANGED", "model_update_watch", str(item.id), {
            "previous": previous, "baseline_revision_id": str(revision.id),
            "baseline_commit_sha": item.baseline_commit_sha, "enabled": item.enabled,
            "version": item.version, "reason": request.reason.strip(),
        })
        self.session.commit()
        return ModelWatchResponse.model_validate(item)

    def check(self, watch_id: uuid.UUID, *, if_checked_before: datetime | None = None) -> ModelWatchResponse:
        item = self.session.get(ModelUpdateWatch, watch_id)
        if item is None:
            raise RegistryNotFound("model watch not found")
        now = datetime.now(UTC)
        token = uuid.uuid4()
        claim = update(ModelUpdateWatch).where(
            ModelUpdateWatch.id == watch_id,
            ModelUpdateWatch.enabled.is_(True),
            or_(ModelUpdateWatch.check_until.is_(None), ModelUpdateWatch.check_until < now),
        )
        if if_checked_before is not None:
            claim = claim.where(or_(ModelUpdateWatch.last_checked_at.is_(None),
                                    ModelUpdateWatch.last_checked_at <= if_checked_before))
        claimed = self.session.execute(claim.values(check_until=now + timedelta(minutes=5), check_token=token)
            .execution_options(synchronize_session="fetch").returning(ModelUpdateWatch.id)).first()
        if claimed is None:
            self.session.rollback()
            raise RegistryConflict("model watch is paused, not due, or a check is already in progress")
        self.session.commit()
        self.session.refresh(item)
        if not item.enabled or item.check_token != token:
            raise RegistryConflict("model watch check superseded; refresh its status")
        model_id, upstream_ref, baseline_sha = item.model_id, item.upstream_ref, item.baseline_commit_sha
        error = None
        candidate = None
        try:
            snapshot = self.acquisition.refresh_model(model_id, upstream_ref)
            candidate = self.session.scalar(select(ModelRevision).where(
                ModelRevision.model_id == model_id,
                ModelRevision.resolved_commit_sha == snapshot.resolved_commit_sha,
            ))
            if candidate is None:
                raise RegistryConflict("upstream refresh did not resolve an exact revision")
        except ProviderBoundaryError:
            error = "upstream_unavailable"
        except Exception:
            self.session.rollback()
            self.session.execute(update(ModelUpdateWatch).where(
                ModelUpdateWatch.id == watch_id, ModelUpdateWatch.check_token == token,
            ).values(check_token=None, check_until=None, last_checked_at=datetime.now(UTC),
                     last_error_code="check_failed"))
            self.audit.write("MODEL_WATCH_CHECK_FAILED", "model_update_watch", str(watch_id),
                             {"error_code": "check_failed"}, outcome="blocked")
            self.session.commit()
            raise
        # An expired check cannot overwrite a subsequent check's state or create a stale notice.
        finished = self.session.execute(update(ModelUpdateWatch).where(
            ModelUpdateWatch.id == watch_id, ModelUpdateWatch.check_token == token,
        ).values(check_token=None, check_until=None, last_checked_at=datetime.now(UTC),
                 last_error_code=error).returning(ModelUpdateWatch.id)).first()
        if finished is None:
            self.session.rollback()
            raise RegistryConflict("model watch check superseded; refresh its status")
        if candidate and candidate.resolved_commit_sha != baseline_sha:
            existing = self.session.scalar(select(ModelUpdateNotice).where(
                ModelUpdateNotice.watch_id == watch_id,
                ModelUpdateNotice.candidate_commit_sha == candidate.resolved_commit_sha,
            ))
            if existing is None:
                self.session.add(ModelUpdateNotice(watch_id=watch_id, model_id=model_id,
                    baseline_commit_sha=baseline_sha,
                    candidate_revision_id=candidate.id, candidate_commit_sha=candidate.resolved_commit_sha))
        self.audit.write("MODEL_WATCH_CHECKED", "model_update_watch", str(watch_id),
                         {"error_code": error}, outcome="blocked" if error else "success")
        self.session.commit()
        self.session.refresh(item)
        return ModelWatchResponse.model_validate(item)

    def notices(self, limit: int = 50, offset: int = 0) -> list[ModelUpdateNoticeResponse]:
        return [ModelUpdateNoticeResponse.model_validate(item) for item in self.session.scalars(
            select(ModelUpdateNotice).order_by(ModelUpdateNotice.discovered_at.desc(), ModelUpdateNotice.id)
            .limit(limit).offset(offset)
        )]

    def dismiss(self, notice_id: uuid.UUID) -> ModelUpdateNoticeResponse:
        item = self.session.scalar(select(ModelUpdateNotice).where(
            ModelUpdateNotice.id == notice_id).with_for_update())
        if item is None:
            raise RegistryNotFound("model update notice not found")
        if item.status != "dismissed":
            item.status = "dismissed"
            self.audit.write("MODEL_UPDATE_DISMISSED", "model_update_notice", str(item.id), {})
            self.session.commit()
        return ModelUpdateNoticeResponse.model_validate(item)
