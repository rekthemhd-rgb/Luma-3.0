from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from . import models


@dataclass
class BufferEntry:
    t_start: float
    t_end: float
    text: str
    ts: datetime


class InMemoryTranscriptBuffer:
    def __init__(self, max_minutes: int, max_chars: int) -> None:
        self.max_minutes = max_minutes
        self.max_chars = max_chars
        self._entries: deque[BufferEntry] = deque()
        self._chars = 0

    def append(self, entry: BufferEntry) -> None:
        self._entries.append(entry)
        self._chars += len(entry.text)
        self._trim(entry.ts)

    def drain(self) -> list[BufferEntry]:
        entries = list(self._entries)
        self._entries.clear()
        self._chars = 0
        return entries

    def _trim(self, now: datetime) -> None:
        cutoff = now - timedelta(minutes=self.max_minutes)
        while self._entries and self._entries[0].ts < cutoff:
            removed = self._entries.popleft()
            self._chars -= len(removed.text)
        while self._entries and self._chars > self.max_chars:
            removed = self._entries.popleft()
            self._chars -= len(removed.text)


_BUFFER_BY_SESSION: dict[int, InMemoryTranscriptBuffer] = {}
_PERSIST_SESSIONS: set[int] = set()


def get_or_create_config(session: Session, user_id: int) -> models.BufferConfig:
    config = (
        session.query(models.BufferConfig)
        .filter(models.BufferConfig.user_id == user_id)
        .first()
    )
    if config:
        return config
    config = models.BufferConfig(
        user_id=user_id,
        max_minutes=5,
        max_chars=8000,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(config)
    session.flush()
    return config


def buffer_segment(
    session: Session,
    session_id: int,
    user_id: int,
    t_start: float,
    t_end: float,
    text: str,
    ts: datetime | None = None,
) -> None:
    if session_id in _PERSIST_SESSIONS:
        session.add(
            models.TranscriptSegment(
                session_id=session_id,
                t_start=t_start,
                t_end=t_end,
                text=text,
            )
        )
        return
    config = get_or_create_config(session, user_id)
    buffer = _BUFFER_BY_SESSION.get(session_id)
    if not buffer:
        buffer = InMemoryTranscriptBuffer(config.max_minutes, config.max_chars)
        _BUFFER_BY_SESSION[session_id] = buffer
    buffer.append(BufferEntry(t_start=t_start, t_end=t_end, text=text, ts=ts or datetime.utcnow()))


def persist_buffer(session: Session, session_id: int, user_id: int) -> int:
    config = get_or_create_config(session, user_id)
    buffer = _BUFFER_BY_SESSION.get(session_id)
    if not buffer:
        buffer = InMemoryTranscriptBuffer(config.max_minutes, config.max_chars)
        _BUFFER_BY_SESSION[session_id] = buffer
    entries = buffer.drain()
    for entry in entries:
        session.add(
            models.TranscriptSegment(
                session_id=session_id,
                t_start=entry.t_start,
                t_end=entry.t_end,
                text=entry.text,
            )
        )
    _PERSIST_SESSIONS.add(session_id)
    return len(entries)


def purge_buffer(session_id: int) -> None:
    _BUFFER_BY_SESSION.pop(session_id, None)
    _PERSIST_SESSIONS.discard(session_id)


def is_persistent(session_id: int) -> bool:
    return session_id in _PERSIST_SESSIONS
