from __future__ import annotations

from typing import Any

SENSITIVE_KEYS = {
    "body",
    "password",
    "token",
    "secret",
    "content",
    "transcript",
    "message",
    "text",
}

EXTERNAL_ACTION_TYPES = {
    "send_email",
    "schedule_event",
    "update_event",
    "initiate_call",
    "message",
    "delete_data",
    "device_control",
    "execute_trade",
}


def classify_action(action: str) -> str:
    normalized = action.lower()
    if "email" in normalized:
        return "send_email"
    if "calendar" in normalized or "event" in normalized or "schedule" in normalized:
        return "schedule_event"
    if "call" in normalized:
        return "initiate_call"
    if "message" in normalized or "notify" in normalized:
        return "message"
    if "delete" in normalized or "forget" in normalized or "purge" in normalized:
        return "delete_data"
    if "unlock" in normalized or "arm" in normalized or "disarm" in normalized:
        return "device_control"
    if "trade" in normalized or "order" in normalized:
        return "execute_trade"
    return "internal_action"


def is_external_action(action: str, requires_confirmation: bool = False) -> bool:
    if requires_confirmation:
        return True
    return classify_action(action) in EXTERNAL_ACTION_TYPES


def redact_payload(payload: Any) -> Any:
    if isinstance(payload, dict):
        redacted: dict[str, Any] = {}
        for key, value in payload.items():
            if any(marker in key.lower() for marker in SENSITIVE_KEYS):
                redacted[key] = "[redacted]"
            else:
                redacted[key] = redact_payload(value)
        return redacted
    if isinstance(payload, list):
        return [redact_payload(item) for item in payload]
    return payload
