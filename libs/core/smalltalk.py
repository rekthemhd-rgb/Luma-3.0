from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from . import models

Decision = Literal["ALLOW", "DAMPEN", "DENY"]

COOLDOWN_MINUTES = 10


@dataclass
class SocialContext:
    mode: str
    open_critical_tasks: int
    open_incidents: int
    last_smalltalk_at: datetime | None
    user_preference: bool
    interruption_tolerance: str = "medium"


@dataclass
class SmalltalkResponse:
    text: str
    style: str
    confidence: float
    reason: str


def evaluate_social_context(context: SocialContext) -> Decision:
    if context.mode in {"focus", "emergency"}:
        return "DENY"
    if context.interruption_tolerance == "none":
        return "DENY"
    if not context.user_preference:
        return "DENY"
    if context.interruption_tolerance == "low":
        return "DAMPEN"
    if context.open_critical_tasks > 0 or context.open_incidents > 0:
        return "DAMPEN"
    if context.last_smalltalk_at:
        if datetime.utcnow() - context.last_smalltalk_at < timedelta(minutes=COOLDOWN_MINUTES):
            return "DENY"
    return "ALLOW"


def generate_smalltalk(decision: Decision, mode: str, language_code: str | None = None) -> SmalltalkResponse | None:
    if decision == "DENY":
        return None
    language = (language_code or "de").split("-", 1)[0].lower()

    night_limit = mode == "night"

    if decision == "DAMPEN":
        if language == "de":
            text = "Ich halte es kurz und fokussiert. Sag Bescheid, wenn du etwas brauchst."
            if night_limit:
                text = "Ich halte es ruhig. Sag Bescheid, wenn du etwas brauchst."
        else:
            text = "I can keep things brief and focused. Let me know if you need anything."
            if night_limit:
                text = "Keeping things quiet. Let me know if you need anything."
        return SmalltalkResponse(text=text, style="supportive", confidence=0.55, reason="dampen_context")

    if language == "de":
        text = "Alles erledigt. Soll ich weiter im Blick behalten oder sonst noch helfen?"
        if night_limit:
            text = "Alles erledigt. Brauchst du noch etwas?"
    else:
        text = "All set. Want me to keep monitoring or help with something else?"
        if night_limit:
            text = "All set. Need anything else?"
    return SmalltalkResponse(text=text, style="neutral", confidence=0.6, reason="allow_context")


def build_context(
    mode: str,
    user_preference: bool,
    open_critical_tasks: int,
    open_incidents: int,
    last_smalltalk_at: datetime | None,
    interruption_tolerance: str = "medium",
) -> SocialContext:
    return SocialContext(
        mode=mode,
        open_critical_tasks=open_critical_tasks,
        open_incidents=open_incidents,
        last_smalltalk_at=last_smalltalk_at,
        user_preference=user_preference,
        interruption_tolerance=interruption_tolerance,
    )


def count_critical_tasks(session) -> int:
    return (
        session.query(models.TaskRun)
        .filter(models.TaskRun.status == models.TaskStatus.NEEDS_HUMAN)
        .count()
    )
