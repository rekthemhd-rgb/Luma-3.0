from __future__ import annotations

from datetime import datetime, timedelta
import os
import re
from typing import Iterable

from sqlalchemy.orm import Session

from . import autonomy, models

HISTORY_TTL_DAYS = 14
HISTORY_LIMIT = 10
MEMORY_CONTEXT_LIMIT = 5
STALE_LOW_IMPORTANCE_DAYS = 365
BANNED_KEYWORDS = {"password", "secret", "api_key", "token", "private_key"}

FACT_PATTERNS: list[tuple[str, str]] = [
    (r"\bich hei[sß]e\s+(.+)", "name"),
    (r"\bmein name ist\s+(.+)", "name"),
    (r"\bi am\s+(.+)", "role"),
    (r"\bmy name is\s+(.+)", "name"),
    (r"\bmeine email ist\s+(.+)", "email"),
    (r"\bmeine e-mail ist\s+(.+)", "email"),
    (r"\bmy email is\s+(.+)", "email"),
    (r"\bmein geburtstag ist\s+(.+)", "birthday"),
    (r"\bmy birthday is\s+(.+)", "birthday"),
    (r"\bmeine adresse ist\s+(.+)", "address"),
    (r"\bmy address is\s+(.+)", "address"),
    (r"\bich wohne in\s+(.+)", "location"),
    (r"\bi live in\s+(.+)", "location"),
    (r"\bich arbeite als\s+(.+)", "role"),
    (r"\bich arbeite bei\s+(.+)", "company"),
    (r"\bi work as\s+(.+)", "role"),
    (r"\bi work at\s+(.+)", "company"),
    (r"\bmein projekt ist\s+(.+)", "project"),
    (r"\bmeine projekte sind\s+(.+)", "project"),
    (r"\bmy project is\s+(.+)", "project"),
    (r"\bmy projects are\s+(.+)", "project"),
    (r"\bmeine firma ist\s+(.+)", "company"),
    (r"\bmy company is\s+(.+)", "company"),
    (r"\bmein ziel ist\s+(.+)", "goal"),
    (r"\bmeine ziele sind\s+(.+)", "goal"),
    (r"\bmy goal is\s+(.+)", "goal"),
    (r"\bmy goals are\s+(.+)", "goal"),
    (r"\bmeine telefonnummer ist\s+(.+)", "phone"),
    (r"\bmy phone number is\s+(.+)", "phone"),
]


def _now() -> datetime:
    return datetime.utcnow()


def store_turn(
    session: Session,
    user_id: int,
    role: str,
    text: str,
    source: str,
) -> models.MemoryItem | None:
    content = (text or "").strip()
    if not content:
        return None
    ttl = None
    if not _keep_all_turns():
        ttl = _now() + timedelta(days=HISTORY_TTL_DAYS)
    tags = ["conversation_turn", f"role:{role}"]
    item = models.MemoryItem(
        user_id=user_id,
        type=models.MemoryType.EPISODIC,
        content=content,
        source=source,
        tags=tags,
        ttl_expires_at=ttl,
        importance=models.MemoryImportance.LOW,
    )
    session.add(item)
    return item


def maybe_store_personal_fact(session: Session, user_id: int, text: str) -> models.MemoryItem | None:
    content = (text or "").strip()
    if not content:
        return None
    lowered = content.lower()
    if any(keyword in lowered for keyword in BANNED_KEYWORDS):
        return None
    for pattern, label in FACT_PATTERNS:
        match = re.search(pattern, content, re.IGNORECASE)
        if not match:
            continue
        value = match.group(1).strip().strip(".")
        if len(value) > 120:
            value = value[:120].rstrip()
        normalized = f"{label}: {value}"
        existing = (
            session.query(models.MemoryItem)
            .filter(models.MemoryItem.user_id == user_id)
            .filter(models.MemoryItem.content.ilike(f"%{normalized}%"))
            .first()
        )
        if existing:
            return None
        memory = models.MemoryItem(
            user_id=user_id,
            type=models.MemoryType.SEMANTIC,
            content=normalized,
            source="auto_fact",
            tags=["auto", "personal", label],
            importance=models.MemoryImportance.HIGH,
            last_accessed_at=_now(),
            access_count=1,
        )
        session.add(memory)
        return memory
    return None


def retrieve_personal_fact(session: Session, user_id: int, label: str) -> models.MemoryItem | None:
    if not label:
        return None
    return (
        session.query(models.MemoryItem)
        .filter(models.MemoryItem.user_id == user_id)
        .filter(models.MemoryItem.type == models.MemoryType.SEMANTIC)
        .filter(models.MemoryItem.tags.contains([label]))
        .order_by(models.MemoryItem.created_at.desc())
        .first()
    )


def get_recent_history(
    session: Session,
    user_id: int,
    limit: int = HISTORY_LIMIT,
    exclude_text: str | None = None,
) -> list[dict[str, str]]:
    rows = (
        session.query(models.MemoryItem)
        .filter(models.MemoryItem.user_id == user_id)
        .order_by(models.MemoryItem.created_at.desc())
        .limit(limit * 3)
        .all()
    )
    history: list[dict[str, str]] = []
    skipped = False
    for row in rows:
        if not _has_tag(row, "conversation_turn"):
            continue
        if _expired(row):
            continue
        role = _role_from_tags(row.tags)
        if role:
            if (
                not skipped
                and exclude_text
                and role == "user"
                and row.content.strip() == exclude_text.strip()
            ):
                skipped = True
                continue
            history.append({"role": role, "content": row.content})
        if len(history) >= limit:
            break
    history.reverse()
    return history


def retrieve_relevant_memories(
    session: Session,
    user_id: int,
    query: str,
    limit: int = MEMORY_CONTEXT_LIMIT,
) -> tuple[list[models.MemoryItem], str]:
    query_text = (query or "").strip()
    if not query_text:
        return [], ""
    memories = (
        session.query(models.MemoryItem)
        .filter(models.MemoryItem.user_id == user_id)
        .filter(models.MemoryItem.type == models.MemoryType.SEMANTIC)
        .filter(models.MemoryItem.content.ilike(f"%{query_text}%"))
        .order_by(models.MemoryItem.created_at.desc())
        .limit(limit * 2)
        .all()
    )
    filtered: list[models.MemoryItem] = []
    for memory in memories:
        if _has_tag(memory, "pending_correction"):
            continue
        if _expired(memory):
            continue
        filtered.append(memory)
        if len(filtered) >= limit:
            break
    if not filtered:
        return [], ""
    _mark_accessed(filtered)
    context_lines = ["Relevant memory:"]
    for memory in filtered:
        context_lines.append(f"- {memory.content}")
    return filtered, "\n".join(context_lines)


def create_pending_correction(session: Session, user_id: int) -> models.MemoryItem:
    ttl = _now() + timedelta(hours=6)
    pending = models.MemoryItem(
        user_id=user_id,
        type=models.MemoryType.EPISODIC,
        content="pending_correction",
        source="correction_prompt",
        tags=["pending_correction"],
        ttl_expires_at=ttl,
        importance=models.MemoryImportance.LOW,
    )
    session.add(pending)
    return pending


def consume_pending_correction(
    session: Session,
    user_id: int,
    correction_text: str,
) -> models.MemoryItem | None:
    pending = (
        session.query(models.MemoryItem)
        .filter(models.MemoryItem.user_id == user_id)
        .order_by(models.MemoryItem.created_at.desc())
        .limit(5)
        .all()
    )
    pending_item = None
    for item in pending:
        if _has_tag(item, "pending_correction") and not _expired(item):
            pending_item = item
            break
    if not pending_item:
        return None
    session.delete(pending_item)
    content = (correction_text or "").strip()
    if not content:
        return None
    memory = models.MemoryItem(
        user_id=user_id,
        type=models.MemoryType.SEMANTIC,
        content=content,
        source="correction",
        tags=["learned", "correction"],
        importance=models.MemoryImportance.NORMAL,
        last_accessed_at=_now(),
        access_count=1,
    )
    session.add(memory)
    return memory


def maybe_prompt_stale_memory(session: Session, user_id: int) -> models.ApprovalRequest | None:
    if _keep_all_turns():
        return None
    cutoff = _now() - timedelta(days=STALE_LOW_IMPORTANCE_DAYS)
    candidates = (
        session.query(models.MemoryItem)
        .filter(models.MemoryItem.user_id == user_id)
        .filter(models.MemoryItem.type == models.MemoryType.SEMANTIC)
        .filter(models.MemoryItem.importance == models.MemoryImportance.LOW)
        .order_by(models.MemoryItem.created_at.asc())
        .limit(10)
        .all()
    )
    target = None
    for item in candidates:
        if _has_tag(item, "conversation_turn"):
            continue
        last_touch = item.last_accessed_at or item.created_at
        if last_touch <= cutoff and item.review_prompted_at is None:
            target = item
            break
    if not target:
        return None
    summary = f"Stale memory review: {target.content[:120]}"
    decision, approval = autonomy.check_or_request_approval(
        session,
        user_id,
        "delete_data",
        {"kind": "memory_item", "memory_id": target.id},
        summary_md=summary,
        requires_confirmation=True,
    )
    if approval:
        target.review_prompted_at = _now()
        session.add(target)
    return approval


def _has_tag(item: models.MemoryItem, tag: str) -> bool:
    return bool(item.tags) and tag in item.tags


def _role_from_tags(tags: list[str] | None) -> str | None:
    if not tags:
        return None
    for tag in tags:
        if tag.startswith("role:"):
            return tag.split(":", 1)[1]
    return None


def _expired(item: models.MemoryItem) -> bool:
    if item.ttl_expires_at is None:
        return False
    return item.ttl_expires_at <= _now()


def _mark_accessed(memories: Iterable[models.MemoryItem]) -> None:
    now = _now()
    for memory in memories:
        memory.access_count = (memory.access_count or 0) + 1
        memory.last_accessed_at = now
        if memory.access_count >= 8:
            memory.importance = models.MemoryImportance.HIGH
        elif memory.access_count >= 3:
            memory.importance = models.MemoryImportance.NORMAL


def _keep_all_turns() -> bool:
    return os.getenv("JARVIS_KEEP_ALL_TURNS", "false").strip().lower() in {"1", "true", "yes", "on"}
