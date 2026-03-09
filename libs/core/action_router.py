from __future__ import annotations

from datetime import datetime, timedelta
import os
import hashlib
import re
import secrets
from typing import Any

from . import models, vault, google_oauth
from .calendar_tools import CalendarTool
from .crypto import decrypt
from .email_tools import EmailTool
from .gmail_client import GmailClient
from .home_assistant import HomeAssistantClient
from .hue_client import HueClient


def parse_intent(text: str, context: dict | None = None) -> dict:
    context = context or {}
    normalized = _normalize(text)
    if not normalized:
        return _empty_intent()

    # Smart-home (lights)
    smarthome_match = _match_smarthome(normalized)
    if smarthome_match:
        return smarthome_match

    # Calendar scheduling
    calendar_match = _match_calendar(normalized, context)
    if calendar_match:
        return calendar_match

    # Email send reply
    email_match = _match_email(normalized, context)
    if email_match:
        return email_match

    # Trading
    enable_live = _match_enable_live(normalized)
    if enable_live:
        return enable_live

    trading_match = _match_trading(normalized)
    if trading_match:
        return trading_match

    # Vault
    vault_match = _match_vault(normalized)
    if vault_match:
        return vault_match

    return _empty_intent()


def build_plan(intent: dict) -> list[dict[str, Any]]:
    if not intent or not intent.get("domain"):
        return []
    domain = intent["domain"]
    action = intent["action"]
    entities = intent.get("entities") or {}

    if domain == "smarthome":
        return [
            {
                "name": "smarthome_action",
                "domain": "smarthome",
                "action_type": "smarthome_action",
                "side_effect": "security",
                "params": {
                    "domain": entities.get("domain", "light"),
                    "service": entities.get("service", "turn_on"),
                    "entity_id": entities.get("entity_id"),
                    "area": entities.get("area"),
                },
            }
        ]

    if domain == "calendar" and action == "schedule_event":
        return [
            {
                "name": "schedule_event",
                "domain": "calendar",
                "action_type": "schedule_event",
                "side_effect": "external",
                "params": {
                    "title": entities.get("title"),
                    "start": entities.get("start"),
                    "end": entities.get("end"),
                    "location": entities.get("location"),
                    "attendees": entities.get("attendees") or [],
                },
                "external_attendees": entities.get("external_attendees", False),
            }
        ]

    if domain == "email" and action == "send_reply":
        return [
            {
                "name": "create_email_draft",
                "domain": "email",
                "action_type": "email_draft",
                "side_effect": "external",
                "params": {
                    "to": entities.get("to") or [],
                    "subject": entities.get("subject"),
                    "body": entities.get("body"),
                },
            },
            {
                "name": "send_email",
                "domain": "email",
                "action_type": "send_email",
                "side_effect": "external",
                "params": {
                    "draft_id": None,
                    "provider": "google",
                },
            },
        ]

    if domain == "trading" and action == "enable_live":
        return [
            {
                "name": "enable_live_trading",
                "domain": "trading",
                "action_type": "enable_live_trading",
                "side_effect": "security",
                "params": entities,
            }
        ]

    if domain == "trading":
        return [
            {
                "name": "execute_trade",
                "domain": "trading",
                "action_type": "execute_trade",
                "side_effect": "money",
                "params": entities,
            }
        ]

    if domain == "vault":
        return [
            {
                "name": "vault_action",
                "domain": "vault",
                "action_type": "vault_action",
                "side_effect": "external",
                "params": entities,
            }
        ]

    return []


def approval_required(step: dict) -> bool:
    if not step:
        return False
    action_type = step.get("action_type", "")
    if action_type in {"send_email", "execute_trade", "smarthome_action"}:
        return True
    if action_type == "schedule_event":
        return bool(step.get("external_attendees"))
    return False


def execute_step(
    step: dict,
    session,
    user: models.User,
    calendar_tool: CalendarTool | None = None,
    email_tool: EmailTool | None = None,
) -> dict:
    action_type = step.get("action_type")
    params = step.get("params") or {}

    if action_type == "smarthome_action":
        return _execute_smarthome(session, user, params)

    if action_type == "schedule_event":
        return _execute_schedule_event(calendar_tool, params)

    if action_type == "email_draft":
        return _execute_email_draft(session, user, email_tool, params)

    if action_type == "send_email":
        # Sending handled via approval workflow.
        return {"status": "pending_approval"}

    if action_type == "enable_live_trading":
        return _execute_enable_live(session, user)

    if action_type == "execute_trade":
        return {"status": "pending_approval", "detail": "Trading requires approval"}

    if action_type == "vault_action":
        return {"status": "pending_approval", "detail": "Vault actions require approval"}

    raise ValueError(f"Unsupported action_type: {action_type}")


def _empty_intent() -> dict:
    return {"domain": None, "action": None, "entities": {}, "confidence": 0.0}


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _match_smarthome(normalized: str) -> dict | None:
    on_phrases = ("turn on", "switch on", "lights on", "licht an", "mach das licht an")
    off_phrases = ("turn off", "switch off", "lights off", "licht aus", "mach das licht aus")
    service = None
    if any(phrase in normalized for phrase in on_phrases):
        service = "turn_on"
    if any(phrase in normalized for phrase in off_phrases):
        service = "turn_off"
    if not service:
        return None

    area = _extract_area(normalized)
    return {
        "domain": "smarthome",
        "action": service,
        "entities": {
            "domain": "light",
            "service": service,
            "area": area,
            "entity_id": None,
        },
        "confidence": 0.85,
    }


def _extract_area(normalized: str) -> str | None:
    match = re.search(r"(?:im|in the)\s+([a-z\s]+)$", normalized)
    if match:
        return match.group(1).strip()
    return None


def _match_calendar(normalized: str, context: dict) -> dict | None:
    if not any(token in normalized for token in ("schedule", "termin", "appointment", "dentist", "meeting", "buch")):
        return None

    when = _parse_datetime(normalized, context)
    title = _extract_title(normalized)
    attendees = _extract_emails(normalized)
    if not when or not title:
        confidence = 0.4
    else:
        confidence = 0.8
    if not when and not title:
        return None

    start = when or (datetime.utcnow() + timedelta(hours=1))
    end = start + timedelta(minutes=45)
    return {
        "domain": "calendar",
        "action": "schedule_event",
        "entities": {
            "title": title or "Termin",
            "start": start.isoformat() + "Z",
            "end": end.isoformat() + "Z",
            "location": None,
            "attendees": attendees,
            "external_attendees": _has_external_attendees(attendees, context.get("user_email")),
        },
        "confidence": confidence,
    }


def _match_email(normalized: str, context: dict) -> dict | None:
    if "send this reply" not in normalized and "send this" not in normalized and "send reply" not in normalized:
        return None

    last_unread = context.get("latest_unread") or {}
    to = []
    subject = None
    if last_unread.get("from"):
        to = [last_unread["from"]]
    if last_unread.get("subject"):
        subject = f"Re: {last_unread['subject']}"

    body = context.get("last_assistant_text") or ""
    confidence = 0.7 if to and subject else 0.5
    return {
        "domain": "email",
        "action": "send_reply",
        "entities": {"to": to, "subject": subject or "Re:", "body": body},
        "confidence": confidence,
    }


def _match_trading(normalized: str) -> dict | None:
    if not any(token in normalized for token in ("buy", "sell", "trade")):
        return None
    symbol_match = re.search(r"\b([A-Z]{2,5})\b", normalized.upper())
    symbol = symbol_match.group(1) if symbol_match else None
    action = "buy" if "buy" in normalized else "sell" if "sell" in normalized else "trade"
    return {
        "domain": "trading",
        "action": action,
        "entities": {"symbol": symbol, "side": action},
        "confidence": 0.5,
    }


def _match_vault(normalized: str) -> dict | None:
    if "vault" not in normalized and "export" not in normalized:
        return None
    return {
        "domain": "vault",
        "action": "export",
        "entities": {"query": normalized},
        "confidence": 0.4,
    }


def _extract_title(normalized: str) -> str | None:
    match = re.search(r"(?:schedule|termin|appointment|meeting|buch|book)\s+(.*)", normalized)
    if not match:
        return None
    title = match.group(1)
    title = re.split(r"\b(tomorrow|today|morgen|heute|at|um)\b", title)[0]
    title = title.strip(" .,!?:;")
    return title or None


def _parse_datetime(normalized: str, context: dict) -> datetime | None:
    now = context.get("now") or datetime.utcnow()
    day = None
    if "tomorrow" in normalized or "morgen" in normalized:
        day = now.date() + timedelta(days=1)
    elif "today" in normalized or "heute" in normalized:
        day = now.date()

    time_match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\b", normalized)
    hour = None
    minute = 0
    if time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2) or 0)

    if day is None and hour is None:
        return None
    if day is None:
        day = now.date()
    if hour is None:
        hour = 9
    return datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute)


def _extract_emails(normalized: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", normalized)


def _has_external_attendees(attendees: list[str], user_email: str | None) -> bool:
    if not attendees:
        return False
    if not user_email or "@" not in user_email:
        return True
    domain = user_email.split("@", 1)[1].lower()
    for attendee in attendees:
        if "@" not in attendee:
            continue
        if attendee.split("@", 1)[1].lower() != domain:
            return True
    return False


def _execute_smarthome(session, user: models.User, params: dict) -> dict:
    config = (
        session.query(models.HomeAssistantConfig)
        .filter(models.HomeAssistantConfig.user_id == user.id)
        .first()
    )
    if config:
        token = vault.read_secret(config.token_enc)
        client = HomeAssistantClient(config.base_url, token)
        domain = params.get("domain") or "light"
        service = params.get("service") or "turn_on"
        payload: dict[str, Any] = {}
        if params.get("entity_id"):
            payload["entity_id"] = params["entity_id"]
        if params.get("area"):
            payload["area_id"] = params["area"]
        client.call_service(domain, service, payload)
        return {"status": "ok", "domain": domain, "service": service, "payload": payload}

    hue_config = (
        session.query(models.HueBridgeConfig)
        .filter(models.HueBridgeConfig.user_id == user.id)
        .first()
    )
    if not hue_config:
        raise ValueError("Smart-home not configured")
    token = vault.read_secret(hue_config.token_enc)
    client = HueClient(hue_config.bridge_ip, token)
    if params.get("entity_id"):
        client.set_light_state(params["entity_id"], params.get("service") != "turn_off")
        return {"status": "ok", "provider": "hue", "light_id": params["entity_id"]}
    raise ValueError("Hue entity_id required")


def _execute_schedule_event(calendar_tool: CalendarTool | None, params: dict) -> dict:
    if not calendar_tool:
        raise ValueError("Calendar not configured")
    event = calendar_tool.create_event(
        params.get("title") or "Termin",
        params.get("start"),
        params.get("end"),
        params.get("location"),
        params.get("attendees") or [],
    )
    return {"status": "ok", "event": event.__dict__}


def _execute_email_draft(
    session,
    user: models.User,
    tool: EmailTool | None,
    params: dict,
) -> dict:
    if not tool:
        account = (
            session.query(models.OAuthAccount)
            .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
            .first()
        )
        if not account:
            raise ValueError("Email not configured")
        client_id = os.getenv("GOOGLE_CLIENT_ID", "")
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
        access_token = google_oauth.ensure_google_access_token(session, account, client_id, client_secret)
        tool = GmailClient(access_token)
    draft = tool.create_draft(params.get("to") or [], params.get("subject") or "Re:", params.get("body") or "")
    token = secrets.token_urlsafe(16)
    confirmation_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    task = models.Task(
        name="email_draft",
        description="Email draft created",
        goal_type="assistant_command",
        goal_payload={"subject": draft.subject},
        report_md="# Summary\nDraft created\n\n# Actions\n- create_draft\n\n# Results\n- Draft stored\n\n# Recommendations\nReview before sending.",
        confirmed=False,
    )
    session.add(task)
    session.flush()
    session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
    email_draft = models.EmailDraft(
        user_id=user.id,
        provider="google",
        external_id=draft.id,
        to=draft.to,
        subject=draft.subject,
        task_id=task.id,
        status="draft",
        confirmation_hash=confirmation_hash,
        created_at=datetime.utcnow(),
    )
    session.add(email_draft)
    session.flush()
    return {
        "status": "draft_created",
        "draft_id": draft.id,
        "draft_record_id": email_draft.id,
        "to": draft.to,
        "subject": draft.subject,
        "confirmation_token": token,
    }




def _match_enable_live(normalized: str) -> dict | None:
    if normalized in {"enable live trading", "live trading aktivieren", "live trading best?tigen"}:
        return {
            "domain": "trading",
            "action": "enable_live",
            "entities": {},
            "confidence": 0.9,
        }
    return None


def _execute_enable_live(session, user: models.User) -> dict:
    config = (
        session.query(models.TradeConfig)
        .filter(models.TradeConfig.user_id == user.id)
        .first()
    )
    if not config:
        config = models.TradeConfig(user_id=user.id)
        session.add(config)
        session.flush()
    config.live_confirmed_at = datetime.utcnow()
    if config.live_toggle and (config.trading_mode or "PAPER").upper() == "LIVE":
        config.live_enabled = True
    session.add(config)
    return {"status": "confirmed", "live_enabled": bool(config.live_enabled)}
