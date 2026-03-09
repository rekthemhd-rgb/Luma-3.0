from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

import redis


@dataclass
class EventMessage:
    id: str
    event_type: str
    payload: dict[str, Any]
    created_at: datetime


class RedisEventBus:
    def __init__(
        self,
        *,
        redis_url: str | None = None,
        stream_key: str | None = None,
        maxlen: int | None = None,
        approximate_trim: bool = True,
        redis_client: redis.Redis | None = None,
    ) -> None:
        self._redis = redis_client
        self._redis_url = redis_url
        self._stream_key = stream_key or os.getenv("EVENTS_STREAM_KEY", "jarvis:events")
        maxlen_env = os.getenv("EVENTS_STREAM_MAXLEN")
        self._maxlen = maxlen if maxlen is not None else (int(maxlen_env) if maxlen_env else 1000)
        approx_env = os.getenv("EVENTS_STREAM_TRIM_APPROX", "true").lower()
        self._approximate_trim = approximate_trim if maxlen is not None else approx_env != "false"
        self._backend = os.getenv("EVENTS_STREAM_BACKEND", "redis").lower()

    def _get_client(self) -> redis.Redis | "InMemoryRedisStream":
        if self._redis is None:
            if self._backend == "memory":
                self._redis = InMemoryRedisStream()
                return self._redis
            url = self._redis_url or os.getenv("REDIS_URL") or os.getenv("CELERY_BROKER_URL")
            if not url:
                url = "redis://redis:6379/0"
            self._redis = redis.Redis.from_url(url, decode_responses=True)
        return self._redis

    def publish(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        event_id: str | None = None,
        created_at: datetime | None = None,
    ) -> EventMessage:
        created_at = created_at or datetime.utcnow()
        fields = {
            "event_type": event_type,
            "payload": json.dumps(payload),
            "created_at": created_at.isoformat(),
        }
        client = self._get_client()
        stream_id = client.xadd(
            self._stream_key,
            fields,
            id=event_id or "*",
            maxlen=self._maxlen,
            approximate=self._approximate_trim,
        )
        return EventMessage(id=stream_id, event_type=event_type, payload=payload, created_at=created_at)

    def since(self, last_id: str, count: int = 100) -> list[EventMessage]:
        client = self._get_client()
        start = last_id if last_id == "0-0" else f"({last_id}"
        entries = client.xrange(self._stream_key, min=start, max="+", count=count)
        return self._deserialize_entries(entries)

    def read_blocking(self, last_id: str, block_ms: int = 1000, count: int = 100) -> list[EventMessage]:
        client = self._get_client()
        response = client.xread({self._stream_key: last_id}, block=block_ms, count=count)
        if not response:
            return []
        _, entries = response[0]
        return self._deserialize_entries(entries)

    def _deserialize_entries(self, entries: Iterable[tuple[str, dict[str, str]]]) -> list[EventMessage]:
        events: list[EventMessage] = []
        for entry_id, fields in entries:
            event_type = fields.get("event_type", "")
            payload_raw = fields.get("payload", "{}")
            created_at_raw = fields.get("created_at")
            try:
                payload = json.loads(payload_raw)
            except json.JSONDecodeError:
                payload = {"raw": payload_raw}
            created_at = datetime.fromisoformat(created_at_raw) if created_at_raw else datetime.utcnow()
            events.append(
                EventMessage(
                    id=entry_id,
                    event_type=event_type,
                    payload=payload,
                    created_at=created_at,
                )
            )
        return events


event_bus = RedisEventBus()


def format_sse(event: EventMessage) -> str:
    data = {
        "id": event.id,
        "type": event.event_type,
        "payload": event.payload,
        "created_at": event.created_at.isoformat(),
    }
    return f"id: {event.id}\nevent: {event.event_type}\ndata: {json.dumps(data)}\n\n"


class InMemoryRedisStream:
    def __init__(self) -> None:
        self._streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self._next_id = 1

    def xadd(
        self,
        key: str,
        fields: dict[str, str],
        *,
        id: str,
        maxlen: int | None = None,
        approximate: bool | None = None,
    ) -> str:
        if id == "*":
            entry_id = f"{self._next_id}-0"
            self._next_id += 1
        else:
            entry_id = id
            try:
                ms_part = int(entry_id.split("-", 1)[0])
                self._next_id = max(self._next_id, ms_part + 1)
            except (ValueError, IndexError):
                pass
        stream = self._streams.setdefault(key, [])
        stream.append((entry_id, fields))
        if maxlen is not None and len(stream) > maxlen:
            self._streams[key] = stream[-maxlen:]
        return entry_id

    def xrange(
        self,
        key: str,
        *,
        min: str,
        max: str,
        count: int | None = None,
    ) -> list[tuple[str, dict[str, str]]]:
        stream = self._streams.get(key, [])
        entries = [entry for entry in stream if _stream_id_gt(entry[0], min)]
        if count is not None:
            entries = entries[:count]
        return entries

    def xread(
        self,
        streams: dict[str, str],
        *,
        block: int | None = None,
        count: int | None = None,
    ) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
        key, last_id = next(iter(streams.items()))
        stream = self._streams.get(key, [])
        entries = [entry for entry in stream if _stream_id_gt(entry[0], last_id)]
        if count is not None:
            entries = entries[:count]
        if not entries:
            return []
        return [(key, entries)]


def _stream_id_gt(left: str, right: str) -> bool:
    if right.startswith("("):
        right = right[1:]
    left_ms, left_seq = (int(part) for part in left.split("-"))
    right_ms, right_seq = (int(part) for part in right.split("-"))
    return (left_ms, left_seq) > (right_ms, right_seq)

