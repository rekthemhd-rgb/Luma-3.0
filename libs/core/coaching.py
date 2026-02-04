from __future__ import annotations

from datetime import datetime, timedelta

from libs.core import models


COACHING_QUESTION = "Willst du die direkte Wahrheit hören?"


def detect_coaching_moment(session, user_id: int) -> dict | None:
    now = datetime.utcnow()
    week_ago = now - timedelta(days=7)
    signals = (
        session.query(models.UserSignal)
        .filter(models.UserSignal.user_id == user_id, models.UserSignal.created_at >= week_ago)
        .order_by(models.UserSignal.created_at.desc())
        .all()
    )
    if not signals:
        return None

    counts = _count_by_type(signals)
    if counts.get("rejected_draft", 0) + counts.get("edited_draft", 0) >= 3:
        return _build_moment("communication", signals)
    if counts.get("postponed_event", 0) + counts.get("missed_event", 0) >= 2:
        return _build_moment("productivity", signals)
    if counts.get("overtrade", 0) >= 1:
        return _build_moment("trading", signals)

    if _health_enabled(session, user_id) and counts.get("health_signal", 0) >= 2:
        return _build_moment("health", signals)

    return None


def _health_enabled(session, user_id: int) -> bool:
    setting = (
        session.query(models.Setting)
        .filter(models.Setting.key == f"health_coaching_enabled:{user_id}")
        .first()
    )
    if not setting:
        return False
    return setting.value.lower() in {"true", "1", "yes"}


def _count_by_type(signals: list[models.UserSignal]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for signal in signals:
        counts[signal.event_type] = counts.get(signal.event_type, 0) + 1
    return counts


def _build_moment(category: str, signals: list[models.UserSignal]) -> dict:
    evidence = [
        {
            "event_type": signal.event_type,
            "payload": signal.payload_json or {},
            "ts": signal.created_at.isoformat(),
        }
        for signal in signals[:5]
    ]
    return {
        "category": category,
        "evidence": evidence,
    }


def build_feedback(category: str, evidence: list[dict]) -> tuple[str, str]:
    examples = _format_examples(evidence)
    if category == "communication":
        message = (
            "In the last week you revised or rejected multiple drafts. "
            f"Examples: {examples}."
        )
        next_step = "Next step: Set a default tone profile for the contacts you edit most."
    elif category == "productivity":
        message = (
            "You had multiple schedule changes recently. "
            f"Examples: {examples}."
        )
        next_step = "Next step: Add a 15-minute buffer before meetings to reduce conflicts."
    elif category == "trading":
        message = (
            "You hit the trade limit at least once recently. "
            f"Examples: {examples}."
        )
        next_step = "Next step: Lower max trades per day for one week to stabilize cadence."
    else:
        message = f"We saw a few recent signals related to {category}. Examples: {examples}."
        next_step = "Next step: Choose one small adjustment to test for a week."
    return message, next_step


def build_neutral_summary(category: str, evidence: list[dict]) -> str:
    examples = _format_examples(evidence)
    return f"Noted recent {category} signals (examples: {examples}). Skipping direct feedback."


def _format_examples(evidence: list[dict]) -> str:
    snippets = []
    for entry in evidence[:2]:
        event_type = entry.get("event_type", "signal")
        payload = entry.get("payload") or {}
        detail = ", ".join(f"{key} {value}" for key, value in list(payload.items())[:2])
        if detail:
            snippets.append(f"{event_type} ({detail})")
        else:
            snippets.append(event_type)
    return "; ".join(snippets) if snippets else "n/a"
