from __future__ import annotations

import re
from datetime import datetime, timedelta

from libs.core import models


FOLLOWUP_PHRASES = [
    "melde mich",
    "follow up",
    "melden",
]


def create_follow_up(
    session,
    user: models.User,
    source: str,
    due_at: datetime,
    suggested_action: str,
    contact: models.Contact | None = None,
    priority: int | None = None,
) -> models.FollowUp:
    resolved_priority = priority if priority is not None else _priority_from_suggested_action(suggested_action)
    if resolved_priority is None:
        resolved_priority = _priority_from_due(due_at)
    follow_up = models.FollowUp(
        user_id=user.id,
        contact_id=contact.id if contact else None,
        source=source,
        due_at=due_at,
        suggested_action=suggested_action,
        status=models.FollowUpStatus.OPEN,
        priority=resolved_priority,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(follow_up)
    session.flush()

    task = models.Task(
        name="follow_up",
        description=suggested_action,
        goal_type="assistant_command",
        goal_payload={"follow_up_id": follow_up.id},
        report_md=(
            "# Summary\nFollow-up created\n\n"
            "# Actions\n- follow_up\n\n"
            "# Results\n- Task recorded\n\n"
            "# Recommendations\nReview and act when ready."
        ),
        confirmed=False,
    )
    session.add(task)
    session.flush()
    session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN))

    return follow_up


def detect_follow_up_from_email(snippet: str, received_at: datetime) -> datetime | None:
    lower = snippet.lower()
    if any(phrase in lower for phrase in FOLLOWUP_PHRASES):
        return received_at + timedelta(days=7)
    return None


def detect_follow_up_from_no_response(received_at: datetime) -> datetime | None:
    if datetime.utcnow() - received_at >= timedelta(days=5):
        return datetime.utcnow() + timedelta(days=1)
    return None


def detect_follow_up_from_call(transcript: str) -> datetime | None:
    lower = transcript.lower()
    if any(phrase in lower for phrase in FOLLOWUP_PHRASES):
        return datetime.utcnow() + timedelta(days=7)
    return None


def parse_follow_up_voice(text: str) -> tuple[str | None, int | None]:
    match = re.search(r"in\s+(\d+)\s*(?:tag|tagen|tage|days)", text, re.IGNORECASE)
    days = int(match.group(1)) if match else None
    name = None
    name_match = re.search(r"an\s+([A-Za-zÄÖÜäöüß\-]+)", text, re.IGNORECASE)
    if name_match:
        name = name_match.group(1).strip().title()
    return name, days


def ensure_follow_up(
    session,
    user: models.User,
    source: str,
    due_at: datetime,
    suggested_action: str,
    contact: models.Contact | None,
) -> models.FollowUp | None:
    existing = (
        session.query(models.FollowUp)
        .filter(
            models.FollowUp.user_id == user.id,
            models.FollowUp.contact_id == (contact.id if contact else None),
            models.FollowUp.status == models.FollowUpStatus.OPEN,
        )
        .order_by(models.FollowUp.created_at.desc())
        .first()
    )
    if existing and existing.due_at.date() == due_at.date():
        return None
    return create_follow_up(session, user, source, due_at, suggested_action, contact)


def _priority_from_due(due_at: datetime) -> int:
    days = max(0, (due_at.date() - datetime.utcnow().date()).days)
    if days <= 1:
        return 90
    if days <= 3:
        return 70
    if days <= 7:
        return 60
    return 50


def _priority_from_suggested_action(text: str | None) -> int | None:
    normalized = str(text or "").lower()
    high_markers = ("dringend", "urgent", "zuerst", "als erstes", "high priority", "first")
    medium_markers = ("diese woche", "this week", "bald", "soon")
    if any(marker in normalized for marker in high_markers):
        return 85
    if any(marker in normalized for marker in medium_markers):
        return 70
    return None
