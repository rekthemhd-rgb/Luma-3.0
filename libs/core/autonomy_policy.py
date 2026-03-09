from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from . import models

MIN_LEVEL = 0
MAX_LEVEL = 3

DEFAULT_POLICY: dict[str, Any] = {
    "enabled": True,
    "max_level": 2,
    "overrides": {
        "memory": 2,
        "vault": 2,
        "calendar": 2,
        "smarthome": 2,
        "email": 1,
        "trading": 1,
    },
}


def load_policy(session, device_id: int | None) -> dict[str, Any]:
    key = _policy_key(device_id)
    record = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not record:
        return deepcopy(DEFAULT_POLICY)
    try:
        data = json.loads(record.value)
    except json.JSONDecodeError:
        return deepcopy(DEFAULT_POLICY)
    return _merge_with_defaults(data)


def save_policy(session, device_id: int | None, policy: dict[str, Any]) -> dict[str, Any]:
    key = _policy_key(device_id)
    payload = json.dumps(policy)
    record = session.query(models.Setting).filter(models.Setting.key == key).first()
    if record:
        record.value = payload
        session.add(record)
        return policy
    session.add(models.Setting(key=key, value=payload))
    return policy


def apply_updates(policy: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    merged = _merge_with_defaults(policy)
    if "enabled" in updates and updates["enabled"] is not None:
        merged["enabled"] = bool(updates["enabled"])
    if "max_level" in updates and updates["max_level"] is not None:
        merged["max_level"] = _clamp_level(int(updates["max_level"]))
    if "overrides" in updates and updates["overrides"] is not None:
        overrides = dict(merged.get("overrides") or {})
        for key, value in updates["overrides"].items():
            overrides[str(key)] = _clamp_level(int(value))
        merged["overrides"] = overrides
    return merged


def evaluate_step(step: dict, policy: dict[str, Any]) -> dict[str, Any]:
    policy = _merge_with_defaults(policy)
    domain = _resolve_domain(step)
    level = policy.get("max_level", DEFAULT_POLICY["max_level"])
    overrides = policy.get("overrides") or {}
    if domain in overrides:
        level = overrides[domain]

    action_type = (step.get("action_type") or "").lower()
    if action_type == "send_email":
        level = 3
    if action_type == "execute_trade":
        level = 3
    if action_type == "email_draft":
        level = min(level, 1)

    side_effect = (step.get("side_effect") or "").lower()
    if not policy.get("enabled", True):
        return _decision(level, domain, True, "autonomy disabled")
    if level <= 0:
        return _decision(level, domain, True, "autonomy disabled")
    if side_effect in {"money", "external"}:
        return _decision(level, domain, True, "external or money side effect")
    if level == 1:
        return _decision(level, domain, True, "suggest only")
    if level == 3:
        return _decision(level, domain, True, "level 3 requires approval")
    return _decision(level, domain, False, None)


def _decision(level: int, domain: str, requires_approval: bool, reason: str | None) -> dict[str, Any]:
    return {
        "domain": domain,
        "level": level,
        "requires_approval": requires_approval,
        "allowed": not requires_approval,
        "reason": reason,
    }


def _resolve_domain(step: dict) -> str:
    if step.get("domain"):
        return str(step["domain"])
    action_type = (step.get("action_type") or "").lower()
    if action_type in {"smarthome_action"}:
        return "smarthome"
    if action_type in {"schedule_event", "update_event"}:
        return "calendar"
    if action_type in {"email_draft", "send_email"}:
        return "email"
    if action_type in {"execute_trade"}:
        return "trading"
    if action_type in {"vault_action"}:
        return "vault"
    return "general"


def _policy_key(device_id: int | None) -> str:
    if device_id is None:
        return "autonomy_policy:default"
    return f"autonomy_policy:{device_id}"


def _merge_with_defaults(data: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(DEFAULT_POLICY)
    if not isinstance(data, dict):
        return merged
    merged["enabled"] = bool(data.get("enabled", merged["enabled"]))
    merged["max_level"] = _clamp_level(int(data.get("max_level", merged["max_level"])))
    overrides = data.get("overrides") or {}
    if isinstance(overrides, dict):
        merged_overrides = dict(merged.get("overrides") or {})
        for key, value in overrides.items():
            merged_overrides[str(key)] = _clamp_level(int(value))
        merged["overrides"] = merged_overrides
    return merged


def _clamp_level(level: int) -> int:
    return max(MIN_LEVEL, min(MAX_LEVEL, int(level)))
