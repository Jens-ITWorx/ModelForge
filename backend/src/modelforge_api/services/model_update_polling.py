"""Low-volume metadata checks for explicitly selected models; never model execution."""

import asyncio
import threading
import uuid
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import Engine, or_, select
from sqlalchemy.orm import Session

from modelforge_api.persistence.models import ModelUpdateWatch
from modelforge_api.services.acquisition import AcquisitionService
from modelforge_api.services.audit import AuditContext
from modelforge_api.services.model_updates import ModelUpdateService
from modelforge_api.services.registry import RegistryConflict
from modelforge_api.services.secret_slots import SecretAwareHuggingFaceProvider
from modelforge_api.settings import Settings

logger = structlog.get_logger()


class ModelUpdatePollingService:
    """One due watch per minute per API process, with database-fenced per-watch admission."""

    def __init__(self, settings: Settings, engine: Engine) -> None:
        self.settings = settings
        self.engine = engine
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def service(self, session: Session) -> ModelUpdateService:
        provider = SecretAwareHuggingFaceProvider(session, self.settings)
        acquisition = AcquisitionService(
            session, self.settings, provider,
            credential_configured=provider.credential_configured,
        )
        return ModelUpdateService(session, acquisition, AuditContext(
            "automation", "selected-model-update-monitor", str(uuid.uuid4()),
        ))

    def run_once(self) -> None:
        if self._stop.is_set() or not self.settings.model_update_monitor_enabled:
            return
        now = datetime.now(UTC)
        cutoff = now - timedelta(seconds=self.settings.model_update_check_interval_seconds)
        try:
            with Session(self.engine) as session:
                watch_id = session.scalar(select(ModelUpdateWatch.id).where(
                    ModelUpdateWatch.enabled.is_(True),
                    or_(ModelUpdateWatch.last_checked_at.is_(None),
                        ModelUpdateWatch.last_checked_at <= cutoff),
                    or_(ModelUpdateWatch.check_until.is_(None),
                        ModelUpdateWatch.check_until < now),
                ).order_by(ModelUpdateWatch.last_checked_at.asc().nulls_first(),
                           ModelUpdateWatch.id).limit(1))
                if watch_id is None:
                    return
                # The service rechecks due/enabled state in its atomic claim, so another
                # API process completing this watch cannot cause an immediate second poll.
                self.service(session).check(watch_id, if_checked_before=cutoff)
        except RegistryConflict:
            # A manual action or another process won admission. Its state remains authoritative.
            return
        except Exception as error:  # noqa: BLE001 - keep the background loop alive; never log credentials
            logger.error("model_update_monitor_check_failed", error_type=type(error).__name__)

    async def run(self) -> None:
        while not self._stop.is_set():
            await asyncio.to_thread(self.run_once)
            for _ in range(60):
                if self._stop.is_set():
                    return
                await asyncio.sleep(1)
