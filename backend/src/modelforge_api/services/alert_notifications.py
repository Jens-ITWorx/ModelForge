from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Principal
from modelforge_api.domain.alert_notifications import (
    NotificationDeliveryResponse,
    NotificationKind,
    NotificationStatus,
    NotificationTestResponse,
)
from modelforge_api.persistence.models import (
    AlertHistoryEvent,
    AlertNotificationDelivery,
    OperationalAlert,
)
from modelforge_api.services.audit import AuditContext, AuditWriter
from modelforge_api.settings import Settings

logger = structlog.get_logger()
_SEVERITY_RANK = {"INFO": 0, "WARNING": 1, "CRITICAL": 2}
_ACTIVE_STATES = ("PENDING", "DISPATCHING", "RETRY_WAIT")


class AlertNotificationError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


def _route_ready(settings: Settings) -> bool:
    if not settings.alert_notifications_enabled or settings.alert_webhook_url is None:
        return False
    try:
        parsed = urlsplit(settings.alert_webhook_url.get_secret_value())
        hostname = (parsed.hostname or "").casefold().rstrip(".")
        allowed = set(settings.alert_webhook_allowed_hosts.split(","))
        return (
            parsed.scheme.casefold() == "https"
            and hostname in allowed
            and parsed.username is None
            and parsed.password is None
            and not parsed.fragment
            and parsed.port in (None, 443)
        )
    except ValueError:
        return False


def _payload(alert: OperationalAlert, event: AlertHistoryEvent) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "event_id": str(event.id),
        "event": event.to_state,
        "alert_id": str(alert.id),
        "alert_type": alert.alert_type[:64],
        "severity": alert.severity,
        "subject_type": alert.subject_type[:64],
        "subject_ref": alert.subject_ref[:255],
        "summary": alert.summary[:500],
        "occurred_at": event.occurred_at.isoformat(),
    }


def enqueue_alert_transition(
    session: Session,
    settings: Settings,
    alert: OperationalAlert,
    event: AlertHistoryEvent,
) -> None:
    """Add one route delivery in the caller's alert/history transaction."""
    kind = event.to_state
    if (
        not settings.alert_notifications_enabled
        or kind not in {NotificationKind.FIRING.value, NotificationKind.RESOLVED.value}
        or _SEVERITY_RANK.get(alert.severity, -1)
        < _SEVERITY_RANK[settings.alert_webhook_min_severity]
    ):
        return
    session.add(
        AlertNotificationDelivery(
            alert_history_event_id=event.id,
            route_key="default",
            idempotency_key=f"alert:{event.id}:default",
            event_kind=kind,
            severity=alert.severity,
            payload=_payload(alert, event),
            status=NotificationStatus.PENDING.value,
            attempt_count=0,
            next_attempt_at=None,
        )
    )


class AlertNotificationService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self.session = session
        self.settings = settings

    def queue_test(self, principal: Principal, correlation_id: str | None) -> NotificationTestResponse:
        if not _route_ready(self.settings):
            raise AlertNotificationError(
                503,
                "NOTIFICATION_ROUTE_UNAVAILABLE",
                "The deployment-managed alert notification route is unavailable",
            )
        event_id = secrets.token_hex(16)
        row = AlertNotificationDelivery(
            alert_history_event_id=None,
            route_key="default",
            idempotency_key=f"test:{event_id}:default",
            event_kind=NotificationKind.TEST.value,
            severity=None,
            payload={
                "schema_version": 1,
                "event_id": event_id,
                "event": "TEST",
                "summary": "ModelForge operational alert webhook test",
                "occurred_at": _now().isoformat(),
            },
            status=NotificationStatus.PENDING.value,
            attempt_count=0,
            next_attempt_at=None,
        )
        self.session.add(row)
        self.session.flush()
        AuditWriter(
            self.session,
            context=AuditContext("operator", principal.subject, correlation_id),
        ).write(
            "ALERT_NOTIFICATION_TEST_QUEUED",
            "alert_notification_delivery",
            str(row.id),
            {"route_key": "default", "delivery_id": str(row.id)},
        )
        self.session.commit()
        return NotificationTestResponse(
            delivery=NotificationDeliveryResponse.model_validate(row),
            message="Test notification queued for asynchronous delivery",
        )

    def deliveries(self, limit: int) -> list[NotificationDeliveryResponse]:
        rows = self.session.scalars(
            select(AlertNotificationDelivery)
            .order_by(AlertNotificationDelivery.created_at.desc(), AlertNotificationDelivery.id.desc())
            .limit(limit)
        )
        return [NotificationDeliveryResponse.model_validate(row) for row in rows]


def _claim(
    session: Session, settings: Settings, now: datetime
) -> list[tuple[Any, str, str, dict[str, Any], int]]:
    due = or_(
        AlertNotificationDelivery.status == NotificationStatus.PENDING.value,
        (
            (AlertNotificationDelivery.status == NotificationStatus.RETRY_WAIT.value)
            & (AlertNotificationDelivery.next_attempt_at <= now)
        ),
        (
            (AlertNotificationDelivery.status == NotificationStatus.DISPATCHING.value)
            & (AlertNotificationDelivery.lease_expires_at <= now)
        ),
    )
    rows = list(
        session.scalars(
            select(AlertNotificationDelivery)
            .where(due)
            .order_by(AlertNotificationDelivery.created_at, AlertNotificationDelivery.id)
            .limit(settings.alert_notification_batch_size)
            .with_for_update(skip_locked=True)
        )
    )
    claims: list[tuple[Any, str, str, dict[str, Any], int]] = []
    for row in rows:
        token = secrets.token_urlsafe(32)
        row.status = NotificationStatus.DISPATCHING.value
        row.attempt_count += 1
        row.last_attempt_at = now
        row.lease_expires_at = now + timedelta(seconds=settings.alert_notification_lease_seconds)
        row.claim_token_hash = hashlib.sha256(token.encode()).hexdigest()
        claims.append((row.id, row.idempotency_key, token, dict(row.payload), row.attempt_count))
    session.commit()
    return claims


def _retry_delay(settings: Settings, attempt: int) -> int:
    multiplier = 1 << min(max(attempt - 1, 0), 10)
    return min(settings.alert_notification_retry_base_seconds * multiplier, 3600)


def _safe_result(
    status_code: int | None,
    error_code: str | None,
    *,
    settings: Settings,
    attempt: int,
) -> tuple[str, datetime | None, int | None, str | None]:
    if status_code is not None and 200 <= status_code < 300:
        return NotificationStatus.DELIVERED.value, None, status_code, None
    retryable = (
        (status_code is None and error_code != "DESTINATION_REJECTED")
        or status_code in {408, 425, 429}
        or (status_code is not None and status_code >= 500)
    )
    safe_code = error_code or (
        "REMOTE_RETRYABLE" if retryable else "REMOTE_REJECTED"
    )
    if status_code is not None and 300 <= status_code < 400:
        retryable = False
        safe_code = "REDIRECT_REJECTED"
    if retryable and attempt < settings.alert_notification_max_attempts:
        due = _now() + timedelta(seconds=_retry_delay(settings, attempt))
        return NotificationStatus.RETRY_WAIT.value, due, status_code, safe_code
    return NotificationStatus.FAILED.value, None, status_code, safe_code


def _post_once(
    settings: Settings,
    payload: dict[str, Any],
    idempotency_key: str,
    transport: httpx.BaseTransport | None,
) -> tuple[int | None, str | None]:
    webhook = settings.alert_webhook_url
    if not _route_ready(settings) or webhook is None:
        return None, "DESTINATION_REJECTED"
    url = webhook.get_secret_value()
    try:
        with httpx.Client(
            timeout=httpx.Timeout(settings.alert_notification_timeout_seconds),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        ) as client, client.stream(
                "POST",
                url,
                json=payload,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Idempotency-Key": idempotency_key,
                },
        ) as response:
            return response.status_code, None
    except httpx.TimeoutException:
        return None, "DELIVERY_TIMEOUT"
    except httpx.HTTPError:
        return None, "DELIVERY_TRANSPORT_ERROR"
    except (ValueError, OSError, RuntimeError):
        return None, "DELIVERY_TRANSPORT_ERROR"


def dispatch_pending(
    session: Session,
    settings: Settings,
    *,
    now: datetime | None = None,
    transport: httpx.BaseTransport | None = None,
) -> int:
    """Claim and deliver one bounded batch; network calls happen outside the claim transaction."""
    if not settings.alert_notifications_enabled:
        return 0
    claims = _claim(session, settings, now or _now())
    for row_id, idempotency_key, token, payload, attempt in claims:
        event_id = str(payload.get("event_id", ""))[:64]
        status_code, error_code = _post_once(
            settings, payload, idempotency_key, transport
        )
        status, next_attempt, status_code, safe_code = _safe_result(
            status_code, error_code, settings=settings, attempt=attempt
        )
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        values: dict[str, Any] = {
            "status": status,
            "next_attempt_at": next_attempt,
            "lease_expires_at": None,
            "claim_token_hash": None,
            "last_http_status": status_code,
            "last_error_code": safe_code,
        }
        if status == NotificationStatus.DELIVERED.value:
            values["delivered_at"] = _now()
        session.execute(
            update(AlertNotificationDelivery)
            .where(
                AlertNotificationDelivery.id == row_id,
                AlertNotificationDelivery.status == NotificationStatus.DISPATCHING.value,
                AlertNotificationDelivery.claim_token_hash == token_hash,
            )
            .values(**values)
        )
        session.commit()
        logger.info(
            "alert_notification_delivery_attempted",
            delivery_id=str(row_id),
            event_id=event_id,
            status=status,
            error_code=safe_code,
            http_status=status_code,
            attempt=attempt,
        )
    return len(claims)
