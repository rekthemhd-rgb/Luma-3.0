from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import hashlib
import re

from sqlalchemy.orm import Session

from . import models
from . import transcript_buffer

MAX_QUOTE_WORDS = 25


@dataclass
class BufferEntry:
    ts: datetime
    text: str
    segment_id: int | None = None


class RingBufferTranscript:
    def __init__(self, max_minutes: int, max_chars: int) -> None:
        self.max_minutes = max_minutes
        self.max_chars = max_chars
        self._entries: deque[BufferEntry] = deque()
        self._char_count = 0

    def append(self, entry: BufferEntry) -> list[BufferEntry]:
        self._entries.append(entry)
        self._char_count += len(entry.text)
        return self._trim(entry.ts)

    def drain(self) -> list[BufferEntry]:
        entries = list(self._entries)
        self._entries.clear()
        self._char_count = 0
        return entries

    def clear(self) -> None:
        self._entries.clear()
        self._char_count = 0

    def __len__(self) -> int:
        return len(self._entries)

    @property
    def char_count(self) -> int:
        return self._char_count

    def _trim(self, now: datetime) -> list[BufferEntry]:
        removed_entries: list[BufferEntry] = []
        cutoff = now - timedelta(minutes=self.max_minutes)
        while self._entries and self._entries[0].ts < cutoff:
            removed = self._entries.popleft()
            self._char_count -= len(removed.text)
            removed_entries.append(removed)
        while self._entries and self._char_count > self.max_chars:
            removed = self._entries.popleft()
            self._char_count -= len(removed.text)
            removed_entries.append(removed)
        return removed_entries


class SpeakerPresenceDetector:
    _speaker_pattern = re.compile(r"^\s*(speaker|spk|s|p)\s*([0-9]+|[A-Za-z])\s*[:\-]", re.IGNORECASE)
    _explicit_multi = re.compile(r"speaker\s*2|speaker\s*b|\bs2\b", re.IGNORECASE)

    def __init__(self) -> None:
        self._speakers: set[str] = set()

    def update(self, text: str) -> bool:
        speaker = self._detect_speaker(text)
        if speaker:
            self._speakers.add(speaker)
        elif not self._speakers:
            self._speakers.add("speaker-1")
        if self._explicit_multi.search(text):
            self._speakers.add("speaker-2")
        return len(self._speakers) > 1

    def reset(self) -> None:
        self._speakers.clear()

    @property
    def multi_speaker(self) -> bool:
        return len(self._speakers) > 1

    def _detect_speaker(self, text: str) -> str | None:
        match = self._speaker_pattern.match(text)
        if not match:
            return None
        label = match.group(2).strip().lower()
        return f"speaker-{label}"


@dataclass
class PersistenceLock:
    locked: bool = False
    unlocked: bool = False
    unlock_pending: bool = False
    pending_mode: str | None = None


@dataclass
class CaptureState:
    buffer: RingBufferTranscript
    detector: SpeakerPresenceDetector = field(default_factory=SpeakerPresenceDetector)
    lock: PersistenceLock = field(default_factory=PersistenceLock)
    listening: bool = False
    last_persisted_at: datetime | None = None
    session_id: int | None = None


_CAPTURE_STATE: dict[int, CaptureState] = {}


def get_state(session: Session, user_id: int) -> CaptureState:
    state = _CAPTURE_STATE.get(user_id)
    if state:
        return state
    config = transcript_buffer.get_or_create_config(session, user_id)
    state = CaptureState(buffer=RingBufferTranscript(config.max_minutes, config.max_chars))
    _CAPTURE_STATE[user_id] = state
    return state


def add_segment(session: Session, user_id: int, text: str, ts: datetime | None = None) -> CaptureState:
    state = get_state(session, user_id)
    timestamp = ts or datetime.utcnow()
    session_record = _get_or_create_session(session, user_id, state, timestamp)
    segment = models.TranscriptSegment(
        session_id=session_record.id,
        t_start=timestamp.timestamp(),
        t_end=timestamp.timestamp(),
        text=text,
    )
    session.add(segment)
    session.flush()
    entry = BufferEntry(ts=timestamp, text=text, segment_id=segment.id)
    removed = state.buffer.append(entry)
    if removed:
        _delete_segments(session, removed)
    state.listening = True
    multi = state.detector.update(text)
    if multi and not state.lock.unlocked:
        state.lock.locked = True
    if multi and not session_record.multi_speaker_detected:
        session_record.multi_speaker_detected = True
    if state.lock.locked and not session_record.persistence_locked:
        session_record.persistence_locked = True
    return state


def request_unlock(state: CaptureState, mode: str) -> bool:
    if state.lock.locked and not state.lock.unlocked:
        state.lock.unlock_pending = True
        state.lock.pending_mode = mode
        return False
    return True


def confirm_unlock(state: CaptureState) -> str | None:
    if not state.lock.unlock_pending:
        return None
    mode = state.lock.pending_mode
    state.lock.unlock_pending = False
    state.lock.locked = False
    state.lock.unlocked = True
    state.lock.pending_mode = None
    return mode


def wipe(session: Session, user_id: int, state: CaptureState | None = None) -> list[BufferEntry]:
    state = state or get_state(session, user_id)
    entries = state.buffer.drain()
    if entries:
        _delete_segments(session, entries)
    if state.session_id is not None:
        record = session.get(models.ConversationSession, state.session_id)
        if record:
            record.status = models.ConversationStatus.DISCARD
            record.ended_at = datetime.utcnow()
    state.buffer.clear()
    state.detector.reset()
    state.lock = PersistenceLock()
    state.listening = False
    state.session_id = None
    return entries


def summarize(entries: list[BufferEntry], mode: str) -> tuple[str, list[dict], list[dict], list[str]]:
    decisions = _extract_items(entries, ("decision", "entschieden", "beschluss"))
    actions = _extract_items(entries, ("todo", "to-do", "task", "action", "aufgabe"))
    quotes = _extract_quotes(entries)
    summary_md = _summary_text(len(entries), decisions, actions, mode)
    if mode == "todos":
        return summary_md, [], actions, quotes
    if mode == "summary":
        return summary_md, decisions, actions, quotes
    return summary_md, decisions, actions, quotes


def buffer_hash(entries: list[BufferEntry]) -> str:
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(entry.text.encode("utf-8"))
    return digest.hexdigest()


def persist(
    session: Session,
    user_id: int,
    mode: str,
) -> tuple[models.ConversationSession, models.ConversationSummary, list[BufferEntry]]:
    state = get_state(session, user_id)
    entries = state.buffer.drain()
    segment_ids = [entry.segment_id for entry in entries if entry.segment_id is not None]
    summary_md, decisions, actions, quotes = summarize(entries, mode)
    now = datetime.utcnow()
    session_record = _get_or_create_session(session, user_id, state, now)
    session_record.status = models.ConversationStatus.SAVE
    session_record.ended_at = now
    session_record.multi_speaker_detected = state.detector.multi_speaker
    session_record.persistence_locked = state.lock.locked
    session_record.persistence_unlocked_at = now if state.lock.unlocked else None
    summary = models.ConversationSummary(
        session_id=session_record.id,
        summary_md=summary_md,
        decisions_json=decisions,
        actions_json=actions,
        follow_ups_json=[],
        entities_json=[],
        quotes_json=quotes,
        segment_ids_json=segment_ids,
    )
    session.add(summary)
    state.last_persisted_at = now
    state.session_id = None
    state.detector.reset()
    state.lock = PersistenceLock()
    return session_record, summary, entries


def _get_or_create_session(
    session: Session,
    user_id: int,
    state: CaptureState,
    started_at: datetime,
) -> models.ConversationSession:
    if state.session_id is not None:
        record = session.get(models.ConversationSession, state.session_id)
        if record:
            return record
    record = models.ConversationSession(
        user_id=user_id,
        channel="always_on_capture",
        status=models.ConversationStatus.CAPTURING,
        started_at=started_at,
        ended_at=None,
        audio_enabled=False,
        multi_speaker_detected=False,
        persistence_locked=False,
        persistence_unlocked_at=None,
    )
    session.add(record)
    session.flush()
    state.session_id = record.id
    return record


def _delete_segments(session: Session, entries: list[BufferEntry]) -> None:
    segment_ids = [entry.segment_id for entry in entries if entry.segment_id is not None]
    if not segment_ids:
        return
    session.query(models.TranscriptSegment).filter(models.TranscriptSegment.id.in_(segment_ids)).delete(
        synchronize_session=False
    )


def _extract_items(entries: list[BufferEntry], keywords: tuple[str, ...]) -> list[dict]:
    items: list[dict] = []
    for entry in entries:
        lower = entry.text.lower()
        if any(keyword in lower for keyword in keywords):
            items.append({"text": entry.text.strip()[:200]})
    return items


def _extract_quotes(entries: list[BufferEntry]) -> list[str]:
    quotes: list[str] = []
    for entry in entries:
        for quote in re.findall(r"“([^”]+)”|\"([^\"]+)\"", entry.text):
            candidate = (quote[0] or quote[1]).strip()
            if not candidate:
                continue
            words = candidate.split()
            if len(words) > MAX_QUOTE_WORDS:
                candidate = " ".join(words[:MAX_QUOTE_WORDS])
            quotes.append(candidate)
    return quotes


def _summary_text(entry_count: int, decisions: list[dict], actions: list[dict], mode: str) -> str:
    summary_lines = [
        f"Captured {entry_count} segments in always-on mode.",
        f"{len(decisions)} decisions and {len(actions)} action items detected.",
    ]
    if mode == "todos":
        summary_lines.insert(0, "Saved to-dos from always-on capture.")
    elif mode == "summary":
        summary_lines.insert(0, "Saved summary from always-on capture.")
    else:
        summary_lines.insert(0, "Saved full summary from always-on capture.")
    return "\n".join(summary_lines)
