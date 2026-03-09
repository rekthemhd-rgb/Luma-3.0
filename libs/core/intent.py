from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import quote_plus


@dataclass
class IntentMatch:
    intent: str
    payload: dict
    requires_confirmation: bool = False
    confidence: float = 0.9
    implicit_pattern: str | None = None


def match_intent(text: str) -> IntentMatch | None:
    normalized = text.lower()

    if _is_smalltalk_intent(normalized):
        return IntentMatch(
            intent="smalltalk",
            payload={"text": text},
            confidence=_confidence_for_text(text, 0.7),
        )

    if _is_undo_intent(normalized):
        return IntentMatch(
            intent="undo_last_action",
            payload={},
            confidence=_confidence_for_text(text, 0.85),
        )

    if _is_weather_intent(normalized):
        day_offset = 0
        if "morgen" in normalized or "tomorrow" in normalized:
            day_offset = 1
        elif "Ã¼bermorgen" in normalized or "day after tomorrow" in normalized:
            day_offset = 2
        elif "heute" in normalized or "today" in normalized:
            day_offset = 0
        return IntentMatch(
            intent="weather_current",
            payload={"query": text, "day_offset": day_offset},
            confidence=_confidence_for_text(text, 0.85),
        )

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
    personal_fact = _personal_fact_query(normalized)
    if personal_fact:
        return IntentMatch(
            intent="personal_fact_query",
            payload={"label": personal_fact},
            confidence=_confidence_for_text(text, 0.9),
        )
    if _is_correction_intent(normalized):
        return IntentMatch(
            intent="request_correction",
            payload={},
            confidence=_confidence_for_text(text, 0.8),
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
    pc_control_match = _parse_pc_control_intent(text, normalized)
    if pc_control_match:
        return pc_control_match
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

    if _is_cancel_intent(normalized):
        return IntentMatch(
            intent="cancel_scheduled_item",
            payload={"query": text},
            requires_confirmation=True,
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

    implicit_match = _infer_implicit_intent(text, normalized)
    if implicit_match:
        return implicit_match

    return None


def _is_undo_intent(normalized: str) -> bool:
    triggers = [
        "undo",
        "rÃƒÂ¼ckgÃƒÂ¤ngig",
        "rueckgaengig",
        "mach das rÃƒÂ¼ckgÃƒÂ¤ngig",
        "letzte aktion rÃƒÂ¼ckgÃƒÂ¤ngig",
        "letzte aktion",
        "undo last action",
        "rollback",
    ]
    return any(trigger in normalized for trigger in triggers)


def _extract_name(text: str) -> str:
    match = re.search(r"(fÃ¼r|for)\s+([A-Za-zÃ„Ã–ÃœÃ¤Ã¶Ã¼ÃŸ\-]+)", text, re.IGNORECASE)
    if match:
        return match.group(2)
    match = re.search(r"kunde\s+([A-Za-zÃ„Ã–ÃœÃ¤Ã¶Ã¼ÃŸ\-]+)", text, re.IGNORECASE)
    if match:
        return match.group(1)
    return "Kontakt"


def _is_cognitive_mirror_intent(normalized: str) -> bool:
    triggers = [
        "wo mache ich mir das leben schwer",
        "was sollte ich Ã¤ndern",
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


def _parse_pc_control_intent(text: str, normalized: str) -> IntentMatch | None:
    explicit_verbs = (
        "open",
        "go to",
        "start",
        "launch",
        "oeffne",
        "öffne",
        "starte",
        "geh zu",
    )
    implicit_markers = (
        "ich sollte",
        "ich muss",
        "ich muesste",
        "ich müsste",
        "waere gut",
        "wäre gut",
        "waere cool",
        "wäre cool",
        "waere praktisch",
        "wäre praktisch",
        "koenntest du",
        "kannst du bitte",
        "kannst du mal",
        "wenn du zeit hast",
        "wenn du kurz zeit hast",
        "spaeter",
        "später",
        "i should",
        "i need to",
        "i must",
        "would be good",
        "could you",
        "when you have time",
        "when you get a chance",
        "later",
    )
    browser_markers = (
        "seite",
        "website",
        "browser",
        "tab",
        "open",
        "oeffnen",
        "öffnen",
        "check",
        "anschauen",
        "aufrufen",
        "visit",
        "browse",
    )
    app_verbs = (
        "open",
        "start",
        "launch",
        "run",
        "oeffne",
        "öffne",
        "starte",
        "aufmachen",
        "aufmach",
        "mach",
    )
    app_markers = (
        "app",
        "programm",
        "application",
        "software",
        "tool",
    )
    close_verbs = (
        "close",
        "quit",
        "exit",
        "schliess",
        "schliess",
        "beende",
        "zumachen",
    )
    switch_window_markers = (
        "switch window",
        "next window",
        "wechsel fenster",
        "naechstes fenster",
        "alt tab",
    )
    search_markers = (
        "search",
        "google",
        "look up",
        "suche",
        "such nach",
        "finde",
        "recherche",
    )

    target = _extract_url_target(text)
    if target:
        payload = {
            "action": "open_url",
            "params": {"url": target},
            "summary_md": f"Open {target}",
        }
        has_explicit = any(marker in normalized for marker in explicit_verbs)
        has_implicit = any(marker in normalized for marker in implicit_markers) and any(
            marker in normalized for marker in browser_markers
        )
        if has_explicit:
            return IntentMatch(
                intent="pc_control_action",
                payload=payload,
                confidence=_confidence_for_text(text, 0.9),
            )
        if has_implicit:
            return IntentMatch(
                intent="pc_control_action",
                payload=payload,
                confidence=_confidence_for_text(text, 0.58),
                implicit_pattern="implicit_pc_control",
            )
        return None

    if any(marker in normalized for marker in switch_window_markers):
        payload = {
            "action": "hotkey",
            "params": {"keys": ["alt", "tab"]},
            "summary_md": "Switch to next window",
        }
        has_explicit = True
        has_implicit = any(marker in normalized for marker in implicit_markers)
        if has_explicit and not has_implicit:
            return IntentMatch(
                intent="pc_control_action",
                payload=payload,
                confidence=_confidence_for_text(text, 0.84),
            )
        return IntentMatch(
            intent="pc_control_action",
            payload=payload,
            confidence=_confidence_for_text(text, 0.56),
            implicit_pattern="implicit_pc_control",
        )

    search_query = _extract_search_query(text, normalized)
    if search_query and any(marker in normalized for marker in search_markers):
        payload = {
            "action": "open_url",
            "params": {"url": f"https://www.google.com/search?q={quote_plus(search_query)}"},
            "summary_md": f"Search web for {search_query}",
        }
        has_explicit = any(marker in normalized for marker in ("search", "google", "suche", "finde", "look up"))
        has_implicit = any(marker in normalized for marker in implicit_markers)
        if has_explicit and not has_implicit:
            return IntentMatch(
                intent="pc_control_action",
                payload=payload,
                confidence=_confidence_for_text(text, 0.82),
            )
        return IntentMatch(
            intent="pc_control_action",
            payload=payload,
            confidence=_confidence_for_text(text, 0.56),
            implicit_pattern="implicit_pc_control",
        )

    app_name = _extract_app_target(normalized)
    if not app_name:
        return None
    close_app = any(marker in normalized for marker in close_verbs)
    process_name = _app_process_name(app_name)
    launch_command = _app_launch_command(app_name)
    if close_app:
        payload = {
            "action": "terminate_process",
            "params": {"name": process_name, "force": True},
            "summary_md": f"Close {app_name}",
        }
        has_explicit = True
        has_implicit = any(marker in normalized for marker in implicit_markers)
        if has_explicit and not has_implicit:
            return IntentMatch(
                intent="pc_control_action",
                payload=payload,
                confidence=_confidence_for_text(text, 0.84),
            )
        return IntentMatch(
            intent="pc_control_action",
            payload=payload,
            confidence=_confidence_for_text(text, 0.56),
            implicit_pattern="implicit_pc_control",
        )
    payload = {
        "action": "launch_app",
        "params": {"command": launch_command},
        "summary_md": f"Launch {app_name}",
    }
    has_explicit = any(marker in normalized for marker in app_verbs) or any(
        marker in normalized for marker in app_markers
    )
    has_implicit = any(marker in normalized for marker in implicit_markers)
    if has_explicit:
        return IntentMatch(
            intent="pc_control_action",
            payload=payload,
            confidence=_confidence_for_text(text, 0.86),
        )
    if has_implicit:
        return IntentMatch(
            intent="pc_control_action",
            payload=payload,
            confidence=_confidence_for_text(text, 0.56),
            implicit_pattern="implicit_pc_control",
        )
    return None


def _extract_app_target(normalized: str) -> str | None:
    if not normalized:
        return None
    aliases: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("chrome", ("chrome", "google chrome", "browser")),
        ("firefox", ("firefox", "mozilla")),
        ("edge", ("edge", "microsoft edge")),
        ("spotify", ("spotify",)),
        ("vscode", ("vscode", "vs code", "visual studio code")),
        ("notepad", ("notepad", "editor", "notizblock")),
        ("terminal", ("terminal", "powershell", "cmd", "konsole")),
        ("explorer", ("explorer", "file explorer", "datei explorer", "dateimanager")),
        ("slack", ("slack",)),
        ("teams", ("teams", "microsoft teams")),
    )
    for canonical, words in aliases:
        if any(word in normalized for word in words):
            return canonical
    return None


def _app_launch_command(app_name: str) -> str:
    launch_map = {
        "chrome": "chrome.exe",
        "firefox": "firefox.exe",
        "edge": "msedge.exe",
        "spotify": "spotify.exe",
        "vscode": "Code.exe",
        "notepad": "notepad.exe",
        "terminal": "powershell.exe",
        "explorer": "explorer.exe",
        "slack": "slack.exe",
        "teams": "ms-teams.exe",
    }
    return launch_map.get(app_name, f"{app_name}.exe")


def _app_process_name(app_name: str) -> str:
    process_map = {
        "chrome": "chrome.exe",
        "firefox": "firefox.exe",
        "edge": "msedge.exe",
        "spotify": "spotify.exe",
        "vscode": "Code.exe",
        "notepad": "notepad.exe",
        "terminal": "powershell.exe",
        "explorer": "explorer.exe",
        "slack": "slack.exe",
        "teams": "ms-teams.exe",
    }
    return process_map.get(app_name, f"{app_name}.exe")


def _extract_search_query(text: str, normalized: str) -> str | None:
    patterns = (
        r"(?:search|google|look up)\s+(.+)",
        r"(?:suche|such nach|finde|recherche)\s+(.+)",
    )
    for pattern in patterns:
        match = re.search(pattern, normalized, re.IGNORECASE)
        if match:
            query = str(match.group(1) or "").strip(" .,!?:;")
            if query:
                return query
    direct = re.search(r"[\"']([^\"']+)[\"']", text)
    if direct:
        query = str(direct.group(1) or "").strip()
        if query:
            return query
    return None


def _extract_url_target(text: str) -> str | None:
    direct = re.search(r"(https?://[^\s]+)", text, re.IGNORECASE)
    if direct:
        return direct.group(1).strip().rstrip(".,;:!?")
    domain = re.search(
        r"\b((?:localhost(?::\d+)?)|(?:[a-z0-9][a-z0-9\-]{0,62}\.)+(?:com|de|org|net|io|ai|app|dev)(?:/[^\s]*)?)\b",
        text,
        re.IGNORECASE,
    )
    if not domain:
        return None
    value = domain.group(1).strip().rstrip(".,;:!?")
    if value.lower().startswith("localhost"):
        return f"http://{value}"
    return f"https://{value}"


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
    name_match = re.search(r"(?:an|bei|to)\s+([A-Za-z\-]+)", text, re.IGNORECASE)
    name = name_match.group(1).strip().title() if name_match else None
    if not name:
        leading_name = re.match(r"\s*([A-Z][A-Za-z\-]+)\b", text)
        if leading_name:
            name = leading_name.group(1).strip().title()
    return name, days


def _parse_work_style_update(text: str) -> dict | None:
    normalized = text.lower()
    updates: dict[str, object] = {}
    morning_cue = any(token in normalized for token in ("vormittag", "morgens", "morning"))
    afternoon_cue = any(token in normalized for token in ("nachmittag", "afternoon"))
    preference_markers = (
        "ich mag",
        "ich bevorzuge",
        "ich haette gern",
        "ich hÃ¤tte gern",
        "waere mir lieber",
        "wÃ¤re mir lieber",
        "i prefer",
        "i would like",
    )
    soft_preference = (
        ("waere" in normalized or "wÃ¤re" in normalized) and ("lieber" in normalized or "besser" in normalized)
    )

    if morning_cue and ("keine meetings" in normalized or "keine termine" in normalized):
        updates["meeting_density_preference"] = "no_morning"
    if (
        morning_cue
        and (any(marker in normalized for marker in preference_markers) or soft_preference)
        and any(token in normalized for token in ("meeting", "meetings", "termin", "termine"))
        and any(token in normalized for token in ("keine", "nicht", "weniger", "ohne"))
    ):
        updates["meeting_density_preference"] = "no_morning"
    if afternoon_cue and ("keine meetings" in normalized or "keine termine" in normalized):
        updates["meeting_density_preference"] = "no_afternoon"
    if (
        afternoon_cue
        and (any(marker in normalized for marker in preference_markers) or soft_preference)
        and any(token in normalized for token in ("meeting", "meetings", "termin", "termine"))
        and any(token in normalized for token in ("keine", "nicht", "weniger", "ohne"))
    ):
        updates["meeting_density_preference"] = "no_afternoon"

    if "zusammengefasst" in normalized or "summary" in normalized:
        updates["preferred_response_speed"] = "summary"
    if (any(marker in normalized for marker in preference_markers) or soft_preference) and any(
        token in normalized for token in ("kurz", "knapp", "short", "concise")
    ):
        updates["preferred_response_speed"] = "summary"

    if "vorsichtig" in normalized or "cautious" in normalized:
        updates["decision_style"] = "cautious"
    if "schnell" in normalized or "fast" in normalized:
        updates["decision_style"] = "fast"

    if not updates:
        return None
    return updates


def _infer_implicit_intent(text: str, normalized: str) -> IntentMatch | None:
    if _is_implicit_schedule_intent(normalized):
        payload = _build_schedule_payload(text)
        return IntentMatch(
            intent="schedule_meeting",
            payload=payload,
            requires_confirmation=True,
            confidence=_confidence_for_text(text, 0.63),
            implicit_pattern="implicit_schedule",
        )
    if _is_implicit_email_reply_intent(normalized):
        recipient = _extract_implicit_recipient(text)
        return IntentMatch(
            intent="prepare_email_reply",
            payload={
                "recipient": recipient,
                "query": text,
                "draft_only": True,
                "time_hint": _extract_implicit_time_hint(normalized),
            },
            requires_confirmation=True,
            confidence=_confidence_for_text(text, 0.86),
            implicit_pattern="implicit_email_reply",
        )
    if _is_implicit_delegation_intent(text, normalized):
        contact_name = _extract_implicit_delegation_contact_name(text)
        days = _extract_implicit_task_days(normalized)
        summary = _extract_implicit_task_summary(text)
        suggested = f"Bei {contact_name} nachfassen: {summary}" if contact_name else summary
        return IntentMatch(
            intent="create_followup",
            payload={
                "name": contact_name or "Kontakt",
                "contact_name": contact_name,
                "days": days,
                "text": text,
                "suggested_action": suggested,
                "task_like": True,
            },
            confidence=_confidence_for_text(text, 0.74),
            implicit_pattern="implicit_delegation",
        )
    if _is_implicit_followup_intent(normalized):
        name, days = _parse_followup_reminder(text)
        return IntentMatch(
            intent="create_followup",
            payload={"name": name, "days": days or 5, "text": text},
            confidence=_confidence_for_text(text, 0.62),
            implicit_pattern="implicit_followup",
        )
    if _is_implicit_task_intent(normalized):
        days = _extract_implicit_task_days(normalized)
        summary = _extract_implicit_task_summary(text)
        priority = _extract_implicit_task_priority(normalized)
        task_queue = _extract_implicit_task_queue(text)
        return IntentMatch(
            intent="create_followup",
            payload={
                "name": "Aufgabe",
                "days": days,
                "text": text,
                "suggested_action": summary,
                "priority": priority,
                "task_queue": task_queue,
                "task_like": True,
            },
            confidence=_confidence_for_text(text, 0.64),
            implicit_pattern="implicit_task",
        )
    return None


def _is_implicit_schedule_intent(normalized: str) -> bool:
    desire_markers = (
        "ich sollte",
        "ich muesste",
        "ich mÃ¼sste",
        "ich muss",
        "muss noch",
        "muesste noch",
        "mÃ¼sste noch",
        "waere gut",
        "wÃ¤re gut",
        "waere sinnvoll",
        "wÃ¤re sinnvoll",
        "i should",
        "i must",
        "need to",
        "would be good",
    )
    meeting_markers = (
        "abstimmen",
        "zusammenkommen",
        "zusammen kommen",
        "spreche mit",
        "sprechen mit",
        "call with",
        "sync with",
        "talk with",
        "treffen mit",
    )
    time_markers = (
        "naechste woche",
        "nÃ¤chste woche",
        "next week",
        "morgen",
        "tomorrow",
        "in ",
    )
    has_desire = any(marker in normalized for marker in desire_markers)
    has_meeting = any(marker in normalized for marker in meeting_markers)
    has_meeting_verb = has_meeting or bool(
        re.search(r"\b(?:mit|with)\s+[a-z][a-z\-]*\s+(?:spreche|sprechen|reden|call|talk|sync)\b", normalized)
    )
    has_time_hint = any(marker in normalized for marker in time_markers) and any(
        token in normalized for token in ("tag", "tagen", "tage", "days", "week", "woche", "morgen", "tomorrow")
    )
    has_participant = bool(re.search(r"\b(mit|with)\s+[a-z]", normalized))
    return has_desire and has_meeting_verb and (has_time_hint or has_participant)


def _is_implicit_followup_intent(normalized: str) -> bool:
    desire_markers = (
        "ich sollte",
        "ich sollte mal",
        "ich muesste",
        "ich mÃ¼sste",
        "ich muss",
        "muss noch",
        "muesste noch",
        "mÃ¼sste noch",
        "ich darf nicht vergessen",
        "waere gut",
        "waere gut wenn",
        "wÃ¤re gut",
        "wÃ¤re gut wenn",
        "i should",
        "i must",
        "i need to",
        "i need to remember",
        "dont let me forget",
        "don't let me forget",
    )
    reminder_markers = (
        "erinner",
        "remember",
        "nicht vergessen",
        "follow up",
        "nachfassen",
        "nochmal schreiben",
        "noch mal schreiben",
        "nachhaken",
        "ping",
    )
    has_desire = any(marker in normalized for marker in desire_markers)
    has_reminder = any(marker in normalized for marker in reminder_markers)
    return has_desire and has_reminder


def _is_implicit_delegation_intent(text: str, normalized: str) -> bool:
    if "soll" not in normalized and "should" not in normalized:
        return False
    if _extract_implicit_delegation_contact_name(text) is None:
        return False
    delegation_markers = (
        "soll",
        "should",
        "muss ihn erinnern",
        "muss sie erinnern",
        "need to remind",
    )
    return any(marker in normalized for marker in delegation_markers)


def _extract_implicit_delegation_contact_name(text: str) -> str | None:
    match = re.search(r"\b([A-Z][A-Za-z\-]+)\s+soll\b", text)
    if match:
        value = match.group(1).strip().title()
        if value.lower() in {"ich", "jarvis"}:
            return None
        return value
    return None


def _is_implicit_task_intent(normalized: str) -> bool:
    desire_markers = (
        "ich sollte noch",
        "ich sollte",
        "ich hab noch",
        "ich habe noch",
        "ich muesste",
        "ich mÃƒÂ¼sste",
        "ich muss",
        "muss noch",
        "muesste noch",
        "mÃƒÂ¼sste noch",
        "still need to",
        "i should",
        "i must",
        "i need to",
        "need to",
    )
    task_markers = (
        "erledigen",
        "abschliessen",
        "abschlieÃƒÅ¸en",
        "finalisieren",
        "finalize",
        "fertig machen",
        "fertigmachen",
        "aufgabe",
        "todo",
        "to do",
        "task",
        "machen",
        "schreiben",
        "vorbereiten",
        "pruefen",
        "prÃ¼fen",
        "checken",
        "review",
        "planen",
        "organisieren",
    )
    has_desire = any(marker in normalized for marker in desire_markers)
    has_task = any(marker in normalized for marker in task_markers)
    has_followup = _is_implicit_followup_intent(normalized)
    has_schedule = _is_implicit_schedule_intent(normalized)
    has_email = _is_implicit_email_reply_intent(normalized)
    return has_desire and has_task and not has_followup and not has_schedule and not has_email


def _is_implicit_email_reply_intent(normalized: str) -> bool:
    desire_markers = (
        "ich sollte",
        "ich muesste",
        "ich mÃ¼sste",
        "ich muss",
        "muss noch",
        "muesste noch",
        "mÃ¼sste noch",
        "schulde",
        "waere gut",
        "wÃ¤re gut",
        "i should",
        "i must",
        "need to",
        "would be good",
    )
    email_markers = (
        "antwort",
        "antworten",
        "reply",
        "zurueckschreiben",
        "zurÃ¼ckschreiben",
        "email",
        "e-mail",
        "mail",
    )
    has_desire = any(marker in normalized for marker in desire_markers)
    has_email = any(marker in normalized for marker in email_markers)
    return has_desire and has_email


def _extract_implicit_recipient(text: str) -> str | None:
    direct = re.search(r"(?:an|to)\s+([A-Za-z][A-Za-z\-]+)", text, re.IGNORECASE)
    if direct:
        return direct.group(1).strip().title()
    addressed = re.search(
        r"(?:ich|i)\s+(?:muss|muesste|mÃ¼sste|should|need to)\s+([A-Za-z][A-Za-z\-]+)\b",
        text,
        re.IGNORECASE,
    )
    if addressed:
        return addressed.group(1).strip().title()
    leading = re.match(r"\s*([A-Z][A-Za-z\-]+)\b", text)
    if leading:
        return leading.group(1).strip().title()
    return None

def _extract_implicit_time_hint(normalized: str) -> str | None:
    if "heute" in normalized or "today" in normalized:
        return "today"
    if "morgen" in normalized or "tomorrow" in normalized:
        return "tomorrow"
    if "diese woche" in normalized or "this week" in normalized:
        return "this_week"
    if "naechste woche" in normalized or "nÃ¤chste woche" in normalized or "next week" in normalized:
        return "next_week"
    return None


def _extract_implicit_task_days(normalized: str) -> int:
    match = re.search(r"in\s+(\d+)\s*(?:tag|tagen|tage|days)", normalized)
    if match:
        return max(0, int(match.group(1)))
    if "morgen" in normalized or "tomorrow" in normalized:
        return 1
    if "heute" in normalized or "today" in normalized:
        return 0
    return 2


def _extract_implicit_task_summary(text: str) -> str:
    cleaned = str(text or "").strip().rstrip(".!?")
    lowered = cleaned.lower()
    prefixes = (
        "ich hab noch ",
        "ich habe noch ",
        "ich sollte noch ",
        "ich muss ",
        "ich muss noch ",
        "ich sollte ",
        "ich muesste ",
        "ich mÃƒÂ¼sste ",
        "still need to ",
        "i must ",
        "i should ",
        "i need to ",
    )
    for prefix in prefixes:
        if lowered.startswith(prefix):
            cleaned = cleaned[len(prefix):].strip()
            break
    if not cleaned:
        return "Aufgabe bearbeiten"
    return cleaned[0].upper() + cleaned[1:]


def _extract_implicit_task_queue(text: str) -> list[str]:
    raw = str(text or "").strip()
    if not raw:
        return []
    lowered = raw.lower()
    if not any(marker in lowered for marker in (" dann ", " danach ", " then ", " after that ")):
        return []
    parts = re.split(r"\b(?:dann|danach|then|after that)\b", raw, flags=re.IGNORECASE)
    cleaned_parts: list[str] = []
    for part in parts:
        item = _extract_implicit_task_summary(part).strip()
        if item:
            cleaned_parts.append(item)
    if len(cleaned_parts) <= 1:
        return []
    # Queue contains only follow-up items after the primary step.
    return cleaned_parts[1:4]


def _extract_implicit_task_priority(normalized: str) -> int | None:
    high_markers = (
        "dringend",
        "prio",
        "prioritaet",
        "prioritÃ¤t",
        "zuerst",
        "als erstes",
        "urgent",
        "high priority",
        "first",
    )
    medium_markers = (
        "bald",
        "soon",
        "diese woche",
        "this week",
    )
    if any(marker in normalized for marker in high_markers):
        return 85
    if any(marker in normalized for marker in medium_markers):
        return 70
    return None


def _confidence_for_text(text: str, base: float) -> float:
    normalized = text.lower()
    confidence = base
    if re.search(r"\boder\b", normalized) or re.search(r"\bor\b", normalized):
        confidence -= 0.2
    if "vielleicht" in normalized or "maybe" in normalized:
        confidence -= 0.2
    if "?" in text:
        confidence -= 0.1
    return max(0.0, min(confidence, 1.0))


def _extract_statement_name(text: str) -> str | None:
    match = re.match(r"\\s*jarvis,?\\s*([^,]+?)\\s+ist\\s", text, re.IGNORECASE)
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


def _is_weather_intent(normalized: str) -> bool:
    triggers = [
        "wetter",
        "weather",
        "temperatur",
        "temperature",
        "regen",
        "rain",
        "wind",
        "forecast",
        "vorhersage",
    ]
    return any(
        re.search(rf"\b{re.escape(trigger)}\b", normalized)
        for trigger in triggers
    )


def _is_smalltalk_intent(normalized: str) -> bool:
    triggers = [
        "wie geht es dir",
        "wie geht's",
        "wie gehts",
        "wie laeuft",
        "wie lÃ¤uft",
        "was geht",
        "was machst du",
        "bist du da",
        "hello",
        "hi",
        "hey",
        "how are you",
    ]
    return any(re.search(rf"\b{re.escape(trigger)}\b", normalized) for trigger in triggers)


def _is_correction_intent(normalized: str) -> bool:
    triggers = [
        "hÃƒÂ¤ttest du wissen mÃƒÂ¼ssen",
        "hÃƒÂ¤ttest du wissen sollen",
        "das solltest du wissen",
        "das musst du wissen",
        "merk dir das",
        "du solltest dir das merken",
        "das musst du dir merken",
        "remember this next time",
        "you should have known",
        "you were supposed to know",
    ]
    return any(trigger in normalized for trigger in triggers)


def _personal_fact_query(normalized: str) -> str | None:
    if "wie heiÃƒÂŸe ich" in normalized or "wie heisse ich" in normalized or "mein name" in normalized:
        return "name"
    if "was ist mein beruf" in normalized or "was mache ich beruflich" in normalized or "was arbeite ich" in normalized:
        return "role"
    if "wo arbeite ich" in normalized or "bei welcher firma" in normalized or "bei welchem unternehmen" in normalized:
        return "company"
    if "wo wohne ich" in normalized or "meine adresse" in normalized:
        return "address"
    if "meine e-mail" in normalized or "meine email" in normalized:
        return "email"
    if "mein geburtstag" in normalized:
        return "birthday"
    return None


def _is_cancel_intent(normalized: str) -> bool:
    action = re.search(r"\b(lÃ¶sch|loesch|lÃ¶sche|entfern|streich|cancel|delete)\b", normalized)
    target = re.search(r"\b(termin|meeting|training|plan)\b", normalized)
    return bool(action and target)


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
    matches = re.findall(r"(?:mit|with|fÃ¼r|an)\s+([A-Za-zÃ„Ã–ÃœÃ¤Ã¶Ã¼ÃŸ\\-]+)", text, re.IGNORECASE)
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
        "nÃ¤chste woche" in normalized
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



