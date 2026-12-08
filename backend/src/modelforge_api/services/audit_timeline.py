"""Read-only, bounded queries over append-only audit events."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from modelforge_api.domain.audit_timeline import (
    AuditTimelineEvent,
    AuditTimelineRequest,
    AuditTimelineResponse,
)
from modelforge_api.persistence.models import AuditEvent

_CURSOR_VERSION = 1
_CURSOR_MAX_LENGTH = 256


class AuditTimelineCursorError(ValueError):
    """A cursor is malformed or was created for a different filter set."""


@dataclass(frozen=True, slots=True)
class _AuditCursor:
    sequence: int
    event_id: uuid.UUID


def _filters_digest(request: AuditTimelineRequest) -> str:
    values: dict[str, object] = {
        "principal": request.principal,
        "action": request.action,
        "resource": request.resource,
        "outcome": request.outcome,
        "occurred_after": (
            request.occurred_after.astimezone(UTC).isoformat()
            if request.occurred_after is not None
            else None
        ),
        "occurred_before": (
            request.occurred_before.astimezone(UTC).isoformat()
            if request.occurred_before is not None
            else None
        ),
        "correlation_id": request.correlation_id,
    }
    encoded = json.dumps(values, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _encode_cursor(sequence: int, event_id: uuid.UUID, filters_digest: str) -> str:
    payload = json.dumps(
        {
            "v": _CURSOR_VERSION,
            "sequence": sequence,
            "event_id": str(event_id),
            "filters": filters_digest,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")


def _decode_cursor(value: str, filters_digest: str) -> _AuditCursor:
    if len(value) > _CURSOR_MAX_LENGTH or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise AuditTimelineCursorError("invalid audit timeline cursor")
    padded = value + "=" * (-len(value) % 4)
    try:
        decoded = base64.b64decode(padded, altchars=b"-_", validate=True)
        payload = json.loads(decoded)
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise AuditTimelineCursorError("invalid audit timeline cursor") from None
    if not isinstance(payload, dict) or set(payload) != {"v", "sequence", "event_id", "filters"}:
        raise AuditTimelineCursorError("invalid audit timeline cursor")
    sequence = payload["sequence"]
    event_id_value = payload["event_id"]
    cursor_version = payload["v"]
    cursor_filters = payload["filters"]
    if (
        type(cursor_version) is not int
        or cursor_version != _CURSOR_VERSION
        or type(sequence) is not int
        or sequence < 1
        or not isinstance(event_id_value, str)
        or not isinstance(cursor_filters, str)
        or not re.fullmatch(r"[0-9a-f]{64}", cursor_filters)
    ):
        raise AuditTimelineCursorError("invalid audit timeline cursor")
    try:
        event_id = uuid.UUID(event_id_value)
    except (AttributeError, TypeError, ValueError):
        raise AuditTimelineCursorError("invalid audit timeline cursor") from None
    if str(event_id) != event_id_value or cursor_filters != filters_digest:
        raise AuditTimelineCursorError("audit timeline cursor does not match the supplied filters")
    return _AuditCursor(sequence=sequence, event_id=event_id)


class AuditTimelineService:
    """Read a bounded page without returning arbitrary event details or changing the chain."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list_events(self, request: AuditTimelineRequest) -> AuditTimelineResponse:
        filters_digest = _filters_digest(request)
        cursor = _decode_cursor(request.cursor, filters_digest) if request.cursor else None
        predicates = []
        if request.principal:
            predicates.append(
                or_(
                    AuditEvent.actor_id.icontains(request.principal, autoescape=True),
                    AuditEvent.actor_type.icontains(request.principal, autoescape=True),
                )
            )
        if request.action:
            predicates.append(AuditEvent.action.icontains(request.action, autoescape=True))
        if request.resource:
            predicates.append(
                or_(
                    AuditEvent.resource_type.icontains(request.resource, autoescape=True),
                    AuditEvent.resource_id.icontains(request.resource, autoescape=True),
                )
            )
        if request.outcome:
            predicates.append(AuditEvent.outcome.icontains(request.outcome, autoescape=True))
        if request.occurred_after is not None:
            predicates.append(AuditEvent.occurred_at >= request.occurred_after)
        if request.occurred_before is not None:
            predicates.append(AuditEvent.occurred_at <= request.occurred_before)
        if request.correlation_id:
            predicates.append(
                AuditEvent.correlation_id.icontains(request.correlation_id, autoescape=True)
            )
        if cursor is not None:
            predicates.append(
                or_(
                    AuditEvent.sequence < cursor.sequence,
                    and_(
                        AuditEvent.sequence == cursor.sequence,
                        AuditEvent.id < cursor.event_id,
                    ),
                )
            )

        statement = (
            select(
                AuditEvent.id,
                AuditEvent.sequence,
                AuditEvent.occurred_at,
                AuditEvent.correlation_id,
                AuditEvent.actor_type,
                AuditEvent.actor_id,
                AuditEvent.action,
                AuditEvent.resource_type,
                AuditEvent.resource_id,
                AuditEvent.outcome,
            )
            .where(*predicates)
            .order_by(AuditEvent.sequence.desc(), AuditEvent.id.desc())
            .limit(request.limit + 1)
        )
        rows = self.session.execute(statement).all()
        has_more = len(rows) > request.limit
        page = rows[: request.limit]
        events = [
            AuditTimelineEvent(
                id=event_id,
                sequence=sequence,
                occurred_at=(
                    occurred_at.replace(tzinfo=UTC)
                    if occurred_at.tzinfo is None
                    else occurred_at.astimezone(UTC)
                ),
                correlation_id=correlation_id,
                actor_type=actor_type,
                actor_id=actor_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                outcome=outcome,
            )
            for (
                event_id,
                sequence,
                occurred_at,
                correlation_id,
                actor_type,
                actor_id,
                action,
                resource_type,
                resource_id,
                outcome,
            ) in page
        ]
        next_cursor = None
        if has_more and page:
            last_event_id = uuid.UUID(str(page[-1][0]))
            next_cursor = _encode_cursor(page[-1][1], last_event_id, filters_digest)
        return AuditTimelineResponse(events=events, next_cursor=next_cursor, limit=request.limit)
