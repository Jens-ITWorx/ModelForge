from __future__ import annotations

import asyncio
import threading

import structlog
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from modelforge_api.domain.observability import metrics
from modelforge_api.services.alert_notifications import dispatch_pending
from modelforge_api.services.observability import ObservabilityService
from modelforge_api.settings import Settings

logger = structlog.get_logger()


class ObservabilityPollingService:
    """Minute-scale aggregation; it never participates in inference admission or completion."""

    def __init__(self, settings: Settings, engine: Engine) -> None:
        self.settings = settings
        self.engine = engine
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run_once(self) -> None:
        try:
            with Session(self.engine) as session:
                service = ObservabilityService(session, self.settings)
                evaluation_enabled = (
                    self.settings.observability_monitor_enabled
                    or self.settings.alert_notifications_enabled
                )
                if evaluation_enabled:
                    service.ensure_defaults()
                if self.settings.observability_monitor_enabled:
                    service.collect_capacity()
                    service.evaluate_slos()
                if evaluation_enabled:
                    service.evaluate_alerts()
                if self.settings.observability_monitor_enabled:
                    service.apply_retention()
                dispatch_pending(session, self.settings)
            metrics.gauge("modelforge_observability_degraded", {}, 0)
        except (SQLAlchemyError, OSError, RuntimeError, ValueError) as error:
            metrics.gauge("modelforge_observability_degraded", {}, 1)
            logger.error(
                "observability_collection_failed",
                error_type=type(error).__name__,
            )

    async def run(self) -> None:
        while not self._stop.is_set():
            await asyncio.to_thread(self.run_once)
            for _ in range(self.settings.observability_poll_interval_seconds):
                if self._stop.is_set():
                    break
                await asyncio.sleep(1)
