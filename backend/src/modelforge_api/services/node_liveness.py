from __future__ import annotations

import asyncio
import logging

from sqlalchemy.orm import Session

from modelforge_api.db import engine
from modelforge_api.services.node_agent import NodeAgentService
from modelforge_api.settings import Settings

logger = logging.getLogger(__name__)


class NodeLivenessPollingService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._stop = asyncio.Event()

    def _evaluate_once(self) -> None:
        with Session(engine) as session:
            NodeAgentService(session, self.settings).evaluate_liveness()

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(self._evaluate_once)
            except Exception:
                logger.exception("node liveness evaluation failed")
            try:
                await asyncio.wait_for(
                    self._stop.wait(), self.settings.liveness_poll_interval_seconds
                )
            except TimeoutError:
                continue

    def stop(self) -> None:
        self._stop.set()
