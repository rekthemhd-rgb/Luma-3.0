from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass
class IntentMatch:
    intent: str
    payload: dict
    requires_confirmation: bool = False
    confidence: float = 0.9


def match_intent(text: str) -> IntentMatch | None:
    normalized = text.lower()

    if "briefing" in normalized:
        return IntentMatch(intent="daily_briefing", payload={}, confidence=_confidence_for_text(text, 0.9))
    if "nachtmodus" in normalized or "night mode" in normalized or "night_mode" in normalized:
        return IntentMatch(
            intent="activate_scene",
            payload={"scene": "night_mode"},
            requires_confirmation=True,
            confidence=_confidence_for_text(text, 0.9),
        )
    if "fokus" in normalized or "focus" in normalized:
        return IntentMatch(
            intent="activate_scene",
            payload={"scene": "focus_mode"},
            confidence=_confidence_for_text(text, 0.9),
        )
    if _is_cognitive_mirror_intent(normalized):
        return IntentMatch(
            intent="cognitive_mirror",
            payload={},
            confidence=_confidence_for_text(text, 0.85),
        )
    if _is_second_brain_query(normalized):
        return IntentMatch(
            intent="memory_retrieve",
            payload={"query": text},
            confidence=_confidence_for_text(text, 0.8),
        )
    firetv_payload = _parse_firetv_intent(text, normalized)
    if firetv_payload:
        return IntentMatch(
            intent="firetv_command",
            payload=firetv_payload,
            confidence=_confidence_for_text(text, 0.85),
        )
    if "status" in normalized:
        return IntentMatch(intent="system_health_check", payload={}, confidence=_confidence_for_text(text, 0.85))
    if "merke" in normalized or "remember" in normalized:
        return IntentMatch(intent="write_memory", payload={"content": text}, confidence=_confidence_for_text(text, 0.8))
    if "vergiss" in normalized or "forget" in normalized:
        return IntentMatch(intent="forget_memory", payload={"query": text}, confidence=_confidence_for_text(text, 0.8))
    if "offene follow-ups" in normalized or "open follow-ups" in normalized:
        return IntentMatch(intent="query_followups", payload={}, confidence=_confidence_for_text(text, 0.8))
    if "erinnere mich" in normalized or "remind me" in normalized:
        name, days = _parse_followup_reminder(text)
        return IntentMatch(
            intent="create_followup",
            payload={"name": name, "days": days or 5, "text": text},
            confidence=_confidence_for_text(text, 0.8),
        )
    work_style_update = _parse_work_style_update(text)
    if work_style_update:
        return IntentMatch(
            intent="update_work_style",
            payload=work_style_update,
            confidence=_confidence_for_text(text, 0.75),
        )
    contact_update = _parse_contact_profile_update(text)
    if contact_update:
        return IntentMatch(
            intent="update_contact_profile",
            payload=contact_update,
            confidence=_confidence_for_text(text, 0.75),
        )

    if "kurz und direkt" in normalized or "short and direct" in normalized:
        name = _extract_name(text)
        return IntentMatch(
            intent="update_contact_tone",
            payload={"tone": "direct_brief", "name": name},
            confidence=_confidence_for_text(text, 0.75),
        )
    if "sehr formell" in normalized or "very formal" in normalized:
        name = _extract_name(text)
        return IntentMatch(
            intent="update_contact_tone",
            payload={"tone": "formal_client", "name": name},
            confidence=_confidence_for_text(text, 0.75),
        )

    if _is_reschedule_intent(normalized):
        payload = _build_schedule_payload(text)
        payload["action"] = "reschedule"
        return IntentMatch(
            intent="reschedule_meeting",
            payload=payload,
            requires_confirmation=True,
            confidence=_confidence_for_text(text, 0.85),
        )

    if _is_propose_intent(normalized):
        payload = _build_schedule_payload(text)
        return IntentMatch(
            intent="propose_times",
            payload=payload,
            requires_confirmation=True,
            confidence=_confidence_for_text(text, 0.85),
        )

    if _is_schedule_intent(normalized):
        payload = _build_schedule_payload(text)
        return IntentMatch(
            intent="schedule_meeting",
            payload=payload,
            requires_confirmation=True,
            confidence=_confidence_for_text(text, 0.85),
        )

    return None


def _extract_name(text: str) -> str:
    match = re.search(r"(für|for)\s+([A-Za-zÄÖÜäöüß\-]+)", text, re.IGNORECASE)
    if match:
        return match.group(2)
    match = re.search(r"kunde\s+([A-Za-zÄÖÜäöüß\-]+)", text, re.IGNORECASE)
    if match:
        return match.group(1)
    return "Kontakt"


def _is_cognitive_mirror_intent(normalized: str) -> bool:
    triggers = [
        "wo mache ich mir das leben schwer",
        "was sollte ich ändern",
        "what should i change",
        "where am i making this harder",
        "reflection",
        "weekly reflection",
    ]
    return any(trigger in normalized for trigger in triggers)


def _is_second_brain_query(normalized: str) -> bool:
    triggers = [
        "letztes mal",
        "entschieden",
        "fehler beim letzten trade",
        "was haben wir",
        "what did we decide",
        "last time",
    ]
    return any(trigger in normalized for trigger in triggers)


def _parse_firetv_intent(text: str, normalized: str) -> dict | None:
    if not any(keyword in normalized for keyword in ("fernseher", "fire tv", "tv", "filmabend")):
        return None
    delay_match = re.search(r"in\s+(\d+)\s+min", normalized)
    delay_minutes = int(delay_match.group(1)) if delay_match else None
    payload: dict[str, object] = {"delay_minutes": delay_minutes}

    if "filmabend" in normalized or "movie night" in normalized:
        payload.update({"command": "movie_night", "activity": "movie"})
        return payload
    if "fernseher aus" in normalized or "tv off" in normalized:
        payload.update({"command": "power_off"})
        return payload
    if "fernseher an" in normalized or "tv on" in normalized:
        payload.update({"command": "power_on"})
        return payload
    if "pause" in normalized:
        payload.update({"command": "pause"})
        return payload
    if "play" in normalized or "weiter" in normalized:
        payload.update({"command": "play"})
        return payload
    if "netflix" in normalized:
        payload.update({"command": "launch_app", "parameters": {"app": "netflix"}})
        return payload
    if "prime" in normalized:
        payload.update({"command": "launch_app", "parameters": {"app": "prime"}})
        return payload
    if "lauter" in normalized or "volume up" in normalized:
        payload.update({"command": "volume_up"})
        return payload
    if "leiser" in normalized or "volume down" in normalized:
        payload.update({"command": "volume_down"})
        return payload
    return None


def _parse_contact_profile_update(text: str) -> dict | None:
    normalized = text.lower()
    if " ist " not in normalized:
        return None

    relationship = _extract_relationship_type(normalized)
    tone_key = _extract_tone_key(normalized)
    if not relationship and not tone_key:
        return None

    name = _extract_statement_name(text)
    if not name:
        return None
    payload = {"name": name}
    if relationship:
        payload["relationship_type"] = relationship
    if tone_key:
        payload["tone"] = tone_key
    payload["communication_style"] = _communication_style_from_tone(tone_key)
    return payload


def _parse_followup_reminder(text: str) -> tuple[str | None, int | None]:
    match = re.search(r"in\s+(\d+)\s*(?:tag|tagen|tage|days)", text, re.IGNORECASE)
    days = int(match.group(1)) if match else None
    name_match = re.search(r"an\s+([A-Za-zÄÖÜäöüß\\-]+)", text, re.IGNORECASE)
    name = name_match.group(1).strip().title() if name_match else None
    return name, days


def _parse_work_style_update(text: str) -> dict | None:
    normalized = text.lower()
    updates: dict[str, object] = {}

    if "vormittag" in normalized and ("keine meetings" in normalized or "keine termine" in normalized):
        updates["meeting_density_preference"] = "no_morning"
    if "nachmittag" in normalized and ("keine meetings" in normalized or "keine termine" in normalized):
        updates["meeting_density_preference"] = "no_afternoon"

    if "zusammengefasst" in normalized or "summary" in normalized:
        updates["preferred_response_speed"] = "summary"

    if "vorsichtig" in normalized or "cautious" in normalized:
        updates["decision_style"] = "cautious"
    if "schnell" in normalized or "fast" in normalized:
        updates["decision_style"] = "fast"

    if not updates:
        return None
    return updates


def _confidence_for_text(text: str, base: float) -> float:
    normalized = text.lower()
    confidence = base
    if "oder" in normalized or "or" in normalized:
        confidence -= 0.2
    if "vielleicht" in normalized or "maybe" in normalized:
        confidence -= 0.2
    if "?" in text:
        confidence -= 0.1
    return max(0.0, min(confidence, 1.0))


def _extract_statement_name(text: str) -> str | None:
    match = re.match(r"\\s*atlas,?\\s*([^,]+?)\\s+ist\\s", text, re.IGNORECASE)
    if match:
        return match.group(1).strip().title()
    match = re.match(r"\\s*([^,]+?)\\s+ist\\s", text, re.IGNORECASE)
    if match:
        return match.group(1).strip().title()
    return None


def _extract_relationship_type(normalized: str) -> str | None:
    if "kunde" in normalized or "client" in normalized:
        return "client"
    if "intern" in normalized or "internal" in normalized:
        return "colleague"
    if "vendor" in normalized or "lieferant" in normalized:
        return "vendor"
    if "freund" in normalized or "friend" in normalized:
        return "friend"
    if "boss" in normalized or "chef" in normalized:
        return "boss"
    return None


def _extract_tone_key(normalized: str) -> str | None:
    if "sehr formell" in normalized or "very formal" in normalized:
        return "formal_client"
    if "kurz und direkt" in normalized or "short and direct" in normalized:
        return "direct_brief"
    if "locker" in normalized or "loose" in normalized:
        return "direct_brief"
    return None


def _communication_style_from_tone(tone_key: str | None) -> str:
    if tone_key == "formal_client":
        return "formal"
    if tone_key == "direct_brief":
        return "neutral"
    return "neutral"


def _is_schedule_intent(normalized: str) -> bool:
    return "termin" in normalized or "meeting" in normalized or "schedule" in normalized


def _is_propose_intent(normalized: str) -> bool:
    return "option" in normalized or "schlage" in normalized or "vorschlag" in normalized


def _is_reschedule_intent(normalized: str) -> bool:
    return "verschiebe" in normalized or "reschedule" in normalized or "verschoben" in normalized


def _build_schedule_payload(text: str) -> dict:
    return {
        "participants": _extract_participants(text),
        "duration_minutes": _extract_duration(text),
        "preference": _extract_preference(text),
        "options_requested": _extract_option_count(text),
        "time_window": _extract_time_window(text),
        "title": _build_title(text),
    }


def _extract_participants(text: str) -> list[str]:
    matches = re.findall(r"(?:mit|with|für|an)\s+([A-Za-zÄÖÜäöüß\\-]+)", text, re.IGNORECASE)
    return matches or []


def _extract_duration(text: str) -> int:
    match = re.search(r"(\\d+)\\s*(?:min|minute|minutes|minuten)", text, re.IGNORECASE)
    if match:
        return max(15, int(match.group(1)))
    return 30


def _extract_preference(text: str) -> str:
    normalized = text.lower()
    if "vormittag" in normalized or "morning" in normalized:
        return "morning"
    if "nachmittag" in normalized or "afternoon" in normalized:
        return "afternoon"
    return "any"


def _extract_option_count(text: str) -> int:
    match = re.search(r"(\\d+)\\s*(?:option|optionen|options)", text, re.IGNORECASE)
    if match:
        return min(4, max(2, int(match.group(1))))
    for word, count in {"zwei": 2, "drei": 3, "vier": 4}.items():
        if word in text.lower():
            return count
    return 3


def _extract_time_window(text: str) -> dict:
    normalized = text.lower()
    now = datetime.utcnow()

    if (
        "nächste woche" in normalized
        or "next week" in normalized
        or "eine woche" in normalized
        or "1 woche" in normalized
    ):
        start = _next_week_start(now)
        end = start + timedelta(days=5, hours=8)
        return {"from": start.isoformat() + "Z", "to": end.isoformat() + "Z"}

    if "morgen" in normalized or "tomorrow" in normalized:
        start = _next_day_start(now)
        end = start + timedelta(hours=8)
        return {"from": start.isoformat() + "Z", "to": end.isoformat() + "Z"}

    if "heute" in normalized or "today" in normalized:
        start = _day_start(now)
        end = start + timedelta(hours=8)
        if now > end:
            start = _next_day_start(now)
            end = start + timedelta(hours=8)
        return {"from": start.isoformat() + "Z", "to": end.isoformat() + "Z"}

    start = _day_start(now)
    end = start + timedelta(days=7, hours=8)
    return {"from": start.isoformat() + "Z", "to": end.isoformat() + "Z"}


def _build_title(text: str) -> str:
    participants = _extract_participants(text)
    if participants:
        return f"Meeting mit {', '.join(participants)}"
    if "termin" in text.lower():
        return "Termin"
    return "Meeting"


def _next_week_start(now: datetime) -> datetime:
    days_ahead = (7 - now.weekday()) % 7
    days_ahead = 7 if days_ahead == 0 else days_ahead
    return (now + timedelta(days=days_ahead)).replace(hour=9, minute=0, second=0, microsecond=0)


def _next_day_start(now: datetime) -> datetime:
    return (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)


def _day_start(now: datetime) -> datetime:
    return now.replace(hour=9, minute=0, second=0, microsecond=0)
