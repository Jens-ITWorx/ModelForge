from __future__ import annotations

import asyncio
import uuid

import redis
import structlog
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from modelforge_api.services.manifest_registry import ManifestRegistry
from modelforge_api.services.serving import ServingError, ServingService
from modelforge_api.services.transient_payloads import RedisPayloadStore
from modelforge_api.settings import Settings

logger = structlog.get_logger()


class ServingReconciliationService:
    def __init__(self, settings: Settings, engine: Engine) -> None:
        self.settings = settings
        self.engine = engine
        self._stop = asyncio.Event()
        # Built once: the manifests cannot change while the process runs, and a fresh Redis
        # client per pass opened a new connection pool every few seconds.
        self._manifests: ManifestRegistry | None = None
        self._payloads: RedisPayloadStore | None = None

    def _reconcile_once(self) -> None:
        if self._manifests is None:
            self._manifests = ManifestRegistry(self.settings.config_root)
        if self._payloads is None:
            self._payloads = RedisPayloadStore(self.settings.redis_url)
        with Session(self.engine) as session:
            ServingService(
                session,
                self.settings,
                self._manifests,
                self._payloads,
                actor_type="system",
                actor_id="serving-reconciler",
            ).reconcile()

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                # Row locks may wait for a request to release its session. Keep
                # the event loop available to finish those HTTP requests.
                await asyncio.to_thread(self._reconcile_once)
            except (OSError, RuntimeError, ValueError, ServingError, redis.RedisError,
                    SQLAlchemyError) as error:
                # Database/Redis failures must not silently terminate reconciliation. Exception
                # messages can contain SQL parameters or credentials, so retain only their type.
                logger.error(
                    "serving_reconciliation_failed",
                    error_type=type(error).__name__,
                    correlation_id=str(uuid.uuid4()),
                )
            try:
                await asyncio.wait_for(
                    self._stop.wait(), self.settings.serving_reconciliation_interval_seconds
                )
            except TimeoutError:
                continue

    def stop(self) -> None:
        self._stop.set()
