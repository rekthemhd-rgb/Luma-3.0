from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from libs.core import governance, learning, models, style
from libs.core.calendar_tools import CalendarTool
from libs.core.intent import IntentMatch
from libs.core.scheduling import propose_time_options
from libs.core.schemas import AssistantCard
from libs.core.workstyle import get_or_create_work_style

from .event_bus import event_bus
from .routers.calendar import get_calendar_client
from .routers.hud import create_hud_card


def handle_scheduling_intent(
    intent: IntentMatch,
    session,
    user: models.User,
    tool: CalendarTool | None = None,
) -> tuple[models.Task, list[AssistantCard]]:
    payload = intent.payload
    time_window = payload.get("time_window") or {}
    time_from = time_window.get("from")
    time_to = time_window.get("to")
    if not time_from or not time_to:
        raise ValueError("Missing time window")

    duration_minutes = int(payload.get("duration_minutes", 30))
    preference = payload.get("preference", "any")
    max_options = int(payload.get("options_requested", 3))
    title = payload.get("title", "Meeting")
    attendees = payload.get("participants", [])

    calendar = tool or get_calendar_client(session=session, user=user)
    work_style = get_or_create_work_style(session, user.id)
    if work_style.meeting_density_preference == "no_morning" and preference == "any":
        preference = "afternoon"
    if work_style.meeting_density_preference == "no_afternoon" and preference == "any":
        preference = "morning"

    target_event = None
    if intent.intent == "reschedule_meeting":
        target_event = _find_reschedule_target(calendar, payload)
        if not target_event:
            task = _create_task(session, user, intent, title, "Kein passender Termin gefunden.")
            return task, []
        duration_minutes = _duration_minutes(target_event.start, target_event.end) or duration_minutes

    events = calendar.list(time_from, time_to)
    if target_event:
        events = [event for event in events if event.id != target_event.id]

    options = propose_time_options(
        events,
        duration_minutes,
        time_from,
        time_to,
        preference,
        min(max_options, 4),
    )

    if not options:
        task = _create_task(session, user, intent, title, "Keine freien Zeiten gefunden.")
        return task, []

    invite_message = _build_invite_message(session, user, title, attendees, duration_minutes, preference)

    action_payload: dict[str, Any] = {
        "title": title,
        "attendees": attendees,
        "duration_minutes": duration_minutes,
        "options": [option.__dict__ for option in options],
        "preference": preference,
        "time_window": {"from": time_from, "to": time_to},
        "invite_message": invite_message,
    }
    action_type = "schedule_event"
    summary = f"Termin vorschlagen: {title}"

    if intent.intent == "reschedule_meeting":
        action_type = "update_event"
        summary = f"Termin verschieben: {title}"
        action_payload["event_id"] = target_event.id
        action_payload["event_title"] = target_event.title
        action_payload["original_start"] = target_event.start
        action_payload["original_end"] = target_event.end

    approval = governance.request_action_intent(
        session,
        user.id,
        action_type,
        action_payload,
        summary_md=summary,
        expires_at=datetime.utcnow() + timedelta(hours=2),
    )

    card_payload = {
        "title": title,
        "attendees": attendees,
        "options": [option.__dict__ for option in options],
        "preference": preference,
        "approval_id": approval.id,
        "invite_message": invite_message,
        "action": intent.intent,
    }
    create_hud_card(session, user.id, "meeting_proposals", card_payload, priority=85)
    event_bus.publish("meeting_proposals", {"approval_id": approval.id, "title": title})

    task = _create_task(session, user, intent, title, "Terminvorschläge bereit.")

    cards = [AssistantCard(card_type="meeting_proposals", payload=card_payload, priority=85)]
    return task, cards


def _create_task(
    session,
    user: models.User,
    intent: IntentMatch,
    title: str,
    summary_line: str,
) -> models.Task:
    task = models.Task(
        name=intent.intent,
        description=title,
        goal_type=intent.intent,
        goal_payload=intent.payload,
        report_md=(
            "# Summary\n"
            f"{summary_line}\n\n"
            "# Actions\n- schedule\n\n"
            "# Results\n- Approval requested\n\n"
            "# Recommendations\nReview and approve the options."
        ),
        confirmed=False,
    )
    session.add(task)
    session.flush()
    run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
    session.add(run)
    create_hud_card(
        session,
        user.id,
        "task_status",
        {"task_id": task.id, "status": models.TaskStatus.NEEDS_HUMAN.value},
        priority=60,
    )
    return task


def _find_reschedule_target(calendar: CalendarTool, payload: dict) -> Any | None:
    window = payload.get("time_window") or {}
    time_from = window.get("from")
    time_to = window.get("to")
    if not time_from or not time_to:
        return None
    events = calendar.list(time_from, time_to)
    target = payload.get("title", "").lower()
    for event in events:
        if target and target in event.title.lower():
            return event
    for event in events:
        if "meeting" in event.title.lower() or "termin" in event.title.lower():
            return event
    return events[0] if events else None


def _duration_minutes(start: str, end: str) -> int | None:
    try:
        start_dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))
    except ValueError:
        return None
    return max(15, int((end_dt - start_dt).total_seconds() / 60))


def _build_invite_message(
    session,
    user: models.User,
    title: str,
    attendees: list[str],
    duration_minutes: int,
    preference: str,
) -> str:
    tone = style.ensure_default_tone_profile(session, user.id)
    recipient = attendees[0] if attendees else "there"
    constraints = f"Dauer {duration_minutes} Minuten, Präferenz: {preference}."
    input_text = f"{title} {constraints}"
    context = style.ToneContext(situation=style.infer_situation(input_text))
    work_style = get_or_create_work_style(session, user.id)
    behavior = learning.ensure_behavior_model(session, user.id)
    enforcement = style.enforce_response_style(
        tone_profile=tone,
        recipient_name=recipient,
        stance=f"Kalendereinladung: {title}",
        constraints=constraints,
        input_text=input_text,
        context=context,
        work_style=work_style,
        behavior=behavior,
        explicit_variant="safe",
    )
    return enforcement.message
