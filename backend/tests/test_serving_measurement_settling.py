from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from modelforge_api.services.serving import _measurement_settling

NOW = datetime(2026, 11, 20, 3, 0, tzinfo=UTC)


def telemetry(seconds_ago: float) -> SimpleNamespace:
    return SimpleNamespace(received_at=NOW - timedelta(seconds=seconds_ago), observed_at=None)


def residency(state: str, seconds_ago: float, load_count: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        state=state, updated_at=NOW - timedelta(seconds=seconds_ago), load_count=load_count
    )


def test_a_release_after_the_last_sample_is_settling() -> None:
    assert _measurement_settling(telemetry(20), [residency("cold", 2)], NOW)  # type: ignore[list-item]


def test_a_release_already_reflected_in_telemetry_is_not_settling() -> None:
    assert not _measurement_settling(telemetry(2), [residency("cold", 20)], NOW)  # type: ignore[list-item]


def test_future_residency_timestamp_does_not_extend_the_settling_window() -> None:
    assert not _measurement_settling(telemetry(2), [residency("cold", -30)], NOW)  # type: ignore[list-item]


def test_resident_or_old_releases_do_not_keep_queueing() -> None:
    assert not _measurement_settling(telemetry(600), [residency("resident", 2)], NOW)  # type: ignore[list-item]
    assert not _measurement_settling(telemetry(900), [residency("cold", 300)], NOW)  # type: ignore[list-item]


def test_missing_telemetry_is_not_settling() -> None:
    assert not _measurement_settling(None, [residency("cold", 1)], NOW)  # type: ignore[list-item]


def test_a_never_loaded_residency_freed_nothing() -> None:
    assert not _measurement_settling(telemetry(20), [residency("cold", 2, load_count=0)], NOW)  # type: ignore[list-item]
