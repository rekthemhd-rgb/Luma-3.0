from __future__ import annotations

from typing import Any

from libs.core import models
from libs.core.calendar_tools import CalendarTool

from .routers.calendar import get_calendar_client


def apply_calendar_action(
    session,
    user: models.User,
    request: models.ApprovalRequest,
    selected_option: int | None = None,
) -> Any | None:
    payload = request.action_payload_json or {}
    options = payload.get("options", [])
    if not options:
        return None

    selection = selected_option if selected_option is not None else payload.get("selected_option", 0)
    if selection is None or selection < 0 or selection >= len(options):
        selection = 0
    option = options[selection]

    tool: CalendarTool = get_calendar_client(session=session, user=user)

    if request.action_type == "schedule_event":
        return tool.create_event(
            payload.get("title", "Meeting"),
            option.get("start", ""),
            option.get("end", ""),
            payload.get("location"),
            payload.get("attendees", []),
        )

    if request.action_type == "update_event":
        event_id = payload.get("event_id")
        if not event_id:
            return None
        if payload.get("changes"):
            return tool.update_event(event_id, payload.get("changes") or {})
        changes = {
            "start": {"dateTime": option.get("start", "")},
            "end": {"dateTime": option.get("end", "")},
            "summary": payload.get("title"),
        }
        return tool.update_event(event_id, changes)

    return None
