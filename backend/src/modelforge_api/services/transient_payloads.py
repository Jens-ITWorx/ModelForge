from __future__ import annotations

import json
import secrets
from typing import Any, Protocol, cast

import redis


class PayloadStore(Protocol):
    def put(self, payload: dict[str, Any], ttl_seconds: int) -> str: ...
    def get(self, reference: str) -> dict[str, Any] | None: ...
    def delete(self, reference: str) -> None: ...
    def append_chunk(self, stream_ref: str, chunk: dict[str, Any], ttl_seconds: int) -> int: ...
    def read_chunks(self, stream_ref: str, start: int) -> list[dict[str, Any]]: ...
    def chunk_count(self, stream_ref: str) -> int: ...
    def delete_stream(self, stream_ref: str) -> None: ...


def _encode(value: dict[str, Any]) -> str:
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def _decode(value: Any) -> dict[str, Any] | None:
    decoded = json.loads(cast(str, value))
    return dict(decoded) if isinstance(decoded, dict) else None


class RedisPayloadStore:
    """Short-lived request/result exchange; payloads never enter PostgreSQL or audit logs.

    A streamed chat answer is a Redis list of deltas under its own key; it gets the TTL of the
    chat payload it belongs to and is deleted with it.
    """

    def __init__(self, redis_url: str) -> None:
        self.client = redis.Redis.from_url(redis_url, decode_responses=True)

    @staticmethod
    def _key(reference: str) -> str:
        return f"modelforge:serving-payload:{reference}"

    @staticmethod
    def _stream_key(stream_ref: str) -> str:
        return f"modelforge:serving-stream:{stream_ref}"

    def put(self, payload: dict[str, Any], ttl_seconds: int) -> str:
        reference = secrets.token_urlsafe(32)
        self.client.setex(self._key(reference), ttl_seconds, _encode(payload))
        return reference

    def get(self, reference: str) -> dict[str, Any] | None:
        value = self.client.get(self._key(reference))
        if value is None:
            return None
        return _decode(value)

    def delete(self, reference: str) -> None:
        self.client.delete(self._key(reference))

    def append_chunk(self, stream_ref: str, chunk: dict[str, Any], ttl_seconds: int) -> int:
        key = self._stream_key(stream_ref)
        with self.client.pipeline() as pipeline:
            pipeline.rpush(key, _encode(chunk))
            pipeline.expire(key, ttl_seconds)
            length, _ = pipeline.execute()
        return int(length)

    def read_chunks(self, stream_ref: str, start: int) -> list[dict[str, Any]]:
        values = cast(list[Any], self.client.lrange(self._stream_key(stream_ref), start, -1))
        return [item for item in map(_decode, values) if item is not None]

    def chunk_count(self, stream_ref: str) -> int:
        return int(cast(int, self.client.llen(self._stream_key(stream_ref))))

    def delete_stream(self, stream_ref: str) -> None:
        self.client.delete(self._stream_key(stream_ref))


class MemoryPayloadStore:
    def __init__(self) -> None:
        self.values: dict[str, dict[str, Any]] = {}
        self.streams: dict[str, list[dict[str, Any]]] = {}

    def put(self, payload: dict[str, Any], ttl_seconds: int) -> str:
        del ttl_seconds
        reference = secrets.token_urlsafe(24)
        self.values[reference] = payload
        return reference

    def get(self, reference: str) -> dict[str, Any] | None:
        return self.values.get(reference)

    def delete(self, reference: str) -> None:
        self.values.pop(reference, None)

    def append_chunk(self, stream_ref: str, chunk: dict[str, Any], ttl_seconds: int) -> int:
        del ttl_seconds
        chunks = self.streams.setdefault(stream_ref, [])
        chunks.append(dict(chunk))
        return len(chunks)

    def read_chunks(self, stream_ref: str, start: int) -> list[dict[str, Any]]:
        return [dict(item) for item in self.streams.get(stream_ref, [])[start:]]

    def chunk_count(self, stream_ref: str) -> int:
        return len(self.streams.get(stream_ref, []))

    def delete_stream(self, stream_ref: str) -> None:
        self.streams.pop(stream_ref, None)
