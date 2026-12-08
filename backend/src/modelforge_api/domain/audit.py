"""Stable audit-chain format identifiers shared by persistence and services."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

AUDIT_CHAIN_SINGLETON_ID = 1
AUDIT_HASH_FORMAT_V1 = "v1"
AUDIT_HASH_FORMAT_V2 = "v2"
AUDIT_CURRENT_HASH_FORMAT = AUDIT_HASH_FORMAT_V2
AUDIT_LEGACY_PREFIX_DOMAIN = b"modelforge:audit:legacy-prefix:v1\n"
AUDIT_EMPTY_LEGACY_PREFIX_SEAL = hashlib.sha256(AUDIT_LEGACY_PREFIX_DOMAIN).hexdigest()


def normalise_audit_timestamp(value: datetime | str) -> str:
    """Return the stable UTC/microsecond representation used by v2 audit hashes."""

    moment: datetime
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        candidate = value.strip()
        if candidate.endswith("Z"):
            candidate = candidate[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(candidate)
        except ValueError as error:
            raise ValueError("audit occurred_at is not an ISO-8601 timestamp") from error
    else:
        raise TypeError("audit occurred_at must be a datetime or ISO-8601 string")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def normalise_audit_event_id(value: Any) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (AttributeError, TypeError, ValueError) as error:
        raise ValueError("audit event id is not a UUID") from error


def canonical_audit_payload_and_hash(
    *,
    correlation_id: str,
    actor_type: str,
    actor_id: str,
    action: str,
    resource_type: str,
    resource_id: str | None,
    outcome: str,
    details: dict[str, Any],
    previous_event_hash: str | None,
    hash_format: str = AUDIT_HASH_FORMAT_V1,
    event_id: Any | None = None,
    occurred_at: datetime | str | None = None,
) -> tuple[dict[str, Any], str]:
    """Return detached stored fields and their versioned SHA-256 identity."""

    stored_payload, _encoded_hash, event_hash = canonical_audit_payload_text_and_hash(
        correlation_id=correlation_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        details=details,
        previous_event_hash=previous_event_hash,
        hash_format=hash_format,
        event_id=event_id,
        occurred_at=occurred_at,
    )
    return stored_payload, event_hash


def canonical_audit_payload_text_and_hash(
    *,
    correlation_id: str,
    actor_type: str,
    actor_id: str,
    action: str,
    resource_type: str,
    resource_id: str | None,
    outcome: str,
    details: dict[str, Any],
    previous_event_hash: str | None,
    hash_format: str = AUDIT_HASH_FORMAT_V1,
    event_id: Any | None = None,
    occurred_at: datetime | str | None = None,
) -> tuple[dict[str, Any], str, str]:
    """Return stored fields, the exact hashed text, and its SHA-256 digest.

    The exact text is persisted for v2 events. That makes PostgreSQL's SECURITY DEFINER writer
    authoritative for its own canonical encoding without asking Python and PostgreSQL to reproduce
    each other's JSON lexical representation. Strict verification hashes the stored bytes and then
    independently checks that the decoded object is exactly the event's semantic payload.
    """

    if not isinstance(details, dict):
        raise TypeError("audit details must be an object")
    stored_payload: dict[str, Any] = {
        "correlation_id": correlation_id,
        "actor_type": actor_type,
        "actor_id": actor_id,
        "action": action,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "outcome": outcome,
        "details": details,
        "previous_event_hash": previous_event_hash,
    }
    encoded_stored = json.dumps(stored_payload, sort_keys=True, separators=(",", ":"))
    canonical_stored = json.loads(encoded_stored)
    if not isinstance(canonical_stored, dict):  # pragma: no cover - constructed above
        raise TypeError("canonical audit payload must be an object")

    if hash_format == AUDIT_HASH_FORMAT_V1:
        hash_payload = canonical_stored
    elif hash_format == AUDIT_HASH_FORMAT_V2:
        if event_id is None or occurred_at is None:
            raise ValueError("v2 audit hashes require an event id and occurred_at")
        hash_payload = {
            "hash_format": AUDIT_HASH_FORMAT_V2,
            "id": normalise_audit_event_id(event_id),
            "occurred_at": normalise_audit_timestamp(occurred_at),
            **canonical_stored,
        }
    else:
        raise ValueError(f"unsupported audit hash format {hash_format!r}")
    encoded_hash = json.dumps(hash_payload, sort_keys=True, separators=(",", ":"))
    return (
        canonical_stored,
        encoded_hash,
        hashlib.sha256(encoded_hash.encode("utf-8")).hexdigest(),
    )
