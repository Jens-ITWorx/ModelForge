from __future__ import annotations

import threading
import time
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

from modelforge_api.services import serving as serving_module
from modelforge_api.services.serving import ServingService
from modelforge_api.services.serving_signals import (
    CLAIM_FALLBACK_SECONDS,
    SERVING_JOB_QUEUED,
    ServingSignal,
)


def test_wait_returns_immediately_when_a_notification_already_happened() -> None:
    signal = ServingSignal()
    seen = signal.generation()
    signal.notify()
    started = time.monotonic()
    assert signal.wait(seen, 5.0) is True
    assert time.monotonic() - started < 0.5


def test_wait_times_out_without_a_notification() -> None:
    signal = ServingSignal()
    assert signal.wait(signal.generation(), 0.05) is False
    assert signal.wait(signal.generation(), 0) is False


def test_wait_wakes_on_a_notification_from_another_thread() -> None:
    signal = ServingSignal()
    seen = signal.generation()
    threading.Timer(0.05, signal.notify).start()
    started = time.monotonic()
    assert signal.wait(seen, 5.0) is True
    assert time.monotonic() - started < 2.0


class _CountingRepo:
    def __init__(self) -> None:
        self.calls = 0

    def claimable_job(self, _node_id: uuid.UUID, _now: object) -> None:
        self.calls += 1


def _idle_service() -> tuple[ServingService, _CountingRepo, Mock]:
    repo = _CountingRepo()
    rollback = Mock()
    service = object.__new__(ServingService)
    service.repo = repo  # type: ignore[assignment]
    service.session = SimpleNamespace(rollback=rollback)  # type: ignore[assignment]
    return service, repo, rollback


def test_an_idle_long_poll_does_not_hammer_the_database() -> None:
    service, repo, rollback = _idle_service()
    wait = 1.0
    started = time.monotonic()
    assert service.claim_next(SimpleNamespace(id=uuid.uuid4()), wait_seconds=wait) is None
    elapsed = time.monotonic() - started
    assert elapsed >= wait * 0.9
    # The former 25 ms busy-poll ran ~40 queries per waiting second.
    assert repo.calls <= wait / CLAIM_FALLBACK_SECONDS + 2
    assert rollback.call_count == repo.calls


def test_a_queued_job_wakes_a_waiting_claim_early() -> None:
    service, repo, rollback = _idle_service()
    threading.Timer(0.05, SERVING_JOB_QUEUED.notify).start()
    started = time.monotonic()
    service.claim_next(SimpleNamespace(id=uuid.uuid4()), wait_seconds=0.15 + 0.05)
    # Woken once by the notification, then by the fallback until the deadline.
    assert repo.calls >= 2
    assert rollback.call_count == repo.calls
    assert time.monotonic() - started < 1.0
    assert serving_module.SERVING_JOB_QUEUED is SERVING_JOB_QUEUED
