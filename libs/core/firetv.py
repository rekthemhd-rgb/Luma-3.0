from __future__ import annotations

from datetime import datetime
from typing import Any


APP_SOURCES = {
    "netflix": "Netflix",
    "prime": "Prime Video",
    "amazon": "Prime Video",
}


def resolve_time_of_day(now: datetime | None = None) -> str:
    current = now or datetime.utcnow()
    hour = current.hour
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 18:
        return "afternoon"
    if 18 <= hour < 23:
        return "evening"
    return "night"


def build_firetv_calls(
    command: str,
    parameters: dict[str, Any],
    entity_id: str,
    context: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if not entity_id:
        raise ValueError("Missing Fire TV entity_id")
    if not command:
        raise ValueError("Missing Fire TV command")
    context = context or {}
    normalized = command.lower()
    calls: list[dict[str, Any]] = []

    def add_call(domain: str, service: str, payload: dict[str, Any]) -> None:
        calls.append({"domain": domain, "service": service, "payload": payload})

    if normalized in {"power_on", "turn_on"}:
        add_call("media_player", "turn_on", {"entity_id": entity_id, "context": context})
        return calls
    if normalized in {"power_off", "turn_off"}:
        add_call("media_player", "turn_off", {"entity_id": entity_id, "context": context})
        return calls
    if normalized == "play":
        add_call("media_player", "media_play", {"entity_id": entity_id, "context": context})
        return calls
    if normalized == "pause":
        add_call("media_player", "media_pause", {"entity_id": entity_id, "context": context})
        return calls
    if normalized in {"play_pause", "toggle_play"}:
        add_call("media_player", "media_play_pause", {"entity_id": entity_id, "context": context})
        return calls
    if normalized == "volume_up":
        add_call("media_player", "volume_up", {"entity_id": entity_id, "context": context})
        return calls
    if normalized == "volume_down":
        add_call("media_player", "volume_down", {"entity_id": entity_id, "context": context})
        return calls
    if normalized == "volume_set":
        level = parameters.get("level")
        if level is None:
            raise ValueError("Missing volume level")
        volume_level = max(0.0, min(1.0, float(level) / 100.0))
        add_call(
            "media_player",
            "volume_set",
            {"entity_id": entity_id, "volume_level": volume_level, "context": context},
        )
        return calls
    if normalized == "launch_app":
        app = parameters.get("app")
        if not app:
            raise ValueError("Missing app to launch")
        source = APP_SOURCES.get(str(app).lower(), app)
        add_call(
            "media_player",
            "select_source",
            {"entity_id": entity_id, "source": source, "context": context},
        )
        return calls
    if normalized in {"movie_night", "filmabend"}:
        scene_id = parameters.get("scene_entity_id")
        if scene_id:
            add_call("scene", "turn_on", {"entity_id": scene_id, "context": context})
        add_call("media_player", "turn_on", {"entity_id": entity_id, "context": context})
        app = parameters.get("app")
        if app:
            source = APP_SOURCES.get(str(app).lower(), app)
            add_call(
                "media_player",
                "select_source",
                {"entity_id": entity_id, "source": source, "context": context},
            )
        return calls

    raise ValueError("Unsupported Fire TV command")
