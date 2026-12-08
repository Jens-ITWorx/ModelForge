from __future__ import annotations

import asyncio
import logging

from sqlalchemy.orm import Session

from modelforge_api.db import engine
from modelforge_api.services.hardware_factory import build_hardware_service
from modelforge_api.settings import Settings

logger = logging.getLogger(__name__)


class HardwarePollingService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._stop = asyncio.Event()

    def _refresh_once(self) -> None:
        with Session(engine) as session:
            build_hardware_service(session, self.settings).refresh()

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(self._refresh_once)
            except Exception:
                logger.exception("hardware inventory poll failed")
            try:
                await asyncio.wait_for(
                    self._stop.wait(), self.settings.hardware_poll_interval_seconds
                )
            except TimeoutError:
                continue

    def stop(self) -> None:
        self._stop.set()
