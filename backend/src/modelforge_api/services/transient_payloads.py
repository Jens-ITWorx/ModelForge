from __future__ import annotations

import json
import secrets
from typing import Any, Protocol, cast

import redis


class PayloadStore(Protocol):
    def put(self, payload: dict[str, Any], ttl_seconds: int) -> str: ...
    def get(self, reference: str) -> dict[str, Any] | None: ...
    def delete(self, reference: str) -> None: ...


class RedisPayloadStore:
    """Short-lived request/result exchange; payloads never enter PostgreSQL or audit logs."""

    def __init__(self, redis_url: str) -> None:
        self.client = redis.Redis.from_url(redis_url, decode_responses=True)

    @staticmethod
    def _key(reference: str) -> str:
        return f"modelforge:serving-payload:{reference}"

    def put(self, payload: dict[str, Any], ttl_seconds: int) -> str:
        reference = secrets.token_urlsafe(32)
        self.client.setex(
            self._key(reference),
            ttl_seconds,
            json.dumps(payload, separators=(",", ":"), allow_nan=False),
        )
        return reference

    def get(self, reference: str) -> dict[str, Any] | None:
        value = self.client.get(self._key(reference))
        if value is None:
            return None
        decoded = json.loads(cast(str, value))
        return dict(decoded) if isinstance(decoded, dict) else None

    def delete(self, reference: str) -> None:
        self.client.delete(self._key(reference))


class MemoryPayloadStore:
    def __init__(self) -> None:
        self.values: dict[str, dict[str, Any]] = {}

    def put(self, payload: dict[str, Any], ttl_seconds: int) -> str:
        del ttl_seconds
        reference = secrets.token_urlsafe(24)
        self.values[reference] = payload
        return reference

    def get(self, reference: str) -> dict[str, Any] | None:
        return self.values.get(reference)

    def delete(self, reference: str) -> None:
        self.values.pop(reference, None)
