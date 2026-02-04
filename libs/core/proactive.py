from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .calendar_tools import CalendarEvent
from .maps import MapsProvider, RouteDetails


@dataclass
class LeaveAlert:
    event: CalendarEvent
    leave_time: datetime
    eta_minutes: int
    buffer_minutes: int
    mode: str
    checkpoints: list[dict]
    route: RouteDetails | None = None
    late_risk: bool = False


@dataclass
class ProactiveQuestion:
    event_id: str
    text: str
    remind_at: datetime | None


@dataclass
class PlanAdjustment:
    event_id: str
    reason: str
    suggestion: str


@dataclass
class ProactiveEventPlan:
    event: CalendarEvent
    leave_alert: LeaveAlert | None
    leave_in_minutes: int | None
    remind_at: datetime | None
    question: ProactiveQuestion | None


@dataclass
class ProactivePlan:
    events: list[ProactiveEventPlan] = field(default_factory=list)
    questions: list[ProactiveQuestion] = field(default_factory=list)
    adjustments: list[PlanAdjustment] = field(default_factory=list)


def compute_leave_alert(
    event: CalendarEvent,
    provider: MapsProvider,
    origin: str,
    mode: str,
    buffer_minutes: int,
    now: datetime,
    checkpoints: list[int],
) -> LeaveAlert:
    event_start = _parse_datetime(event.start)
    eta_samples = []
    for minutes in checkpoints:
        depart_at = event_start - timedelta(minutes=minutes)
        if depart_at <= now:
            continue
        eta = provider.eta(origin, event.location or "", mode, depart_at)
        eta_samples.append({"minutes_before": minutes, "eta_minutes": eta.duration_minutes})

    if not eta_samples:
        eta_samples.append({"minutes_before": 0, "eta_minutes": provider.eta(origin, event.location or "", mode, now).duration_minutes})

    max_eta = max(sample["eta_minutes"] for sample in eta_samples)
    leave_time = event_start - timedelta(minutes=max_eta + buffer_minutes)
    route = _safe_route(provider, origin, event.location or "", mode)
    late_risk = leave_time <= now

    return LeaveAlert(
        event=event,
        leave_time=leave_time,
        eta_minutes=max_eta,
        buffer_minutes=buffer_minutes,
        mode=mode,
        checkpoints=eta_samples,
        route=route,
        late_risk=late_risk,
    )


def orchestrate_plan(
    events: list[CalendarEvent],
    provider: MapsProvider | None,
    origin: str | None,
    mode: str,
    buffer_minutes: int,
    now: datetime,
    checkpoints: list[int],
    late_threshold: int = 5,
    reminder_offset_minutes: int = 5,
) -> ProactivePlan:
    plan = ProactivePlan()
    if not events:
        return plan
    sorted_events = sorted(events, key=lambda event: _parse_datetime(event.start))
    previous_end: datetime | None = None
    for event in sorted_events:
        event_start = _parse_datetime(event.start)
        if event_start <= now:
            continue
        leave_alert = None
        leave_in_minutes = None
        remind_at = None
        question = None
        if provider and origin and event.location:
            leave_alert = compute_leave_alert(
                event=event,
                provider=provider,
                origin=origin,
                mode=mode,
                buffer_minutes=buffer_minutes,
                now=now,
                checkpoints=checkpoints,
            )
            leave_in_minutes = int((leave_alert.leave_time - now).total_seconds() / 60)
            leave_alert.late_risk = leave_in_minutes <= late_threshold
            remind_at = leave_alert.leave_time - timedelta(minutes=reminder_offset_minutes)
            question_text = _build_question(event, leave_alert, remind_at)
            question = ProactiveQuestion(event_id=event.id, text=question_text, remind_at=remind_at)
            plan.questions.append(question)
            if leave_alert.leave_time <= now:
                plan.adjustments.append(
                    PlanAdjustment(
                        event_id=event.id,
                        reason="leave_time_passed",
                        suggestion="Leave now or reschedule the event.",
                    )
                )
        if previous_end and leave_alert and leave_alert.leave_time < previous_end:
            plan.adjustments.append(
                PlanAdjustment(
                    event_id=event.id,
                    reason="schedule_conflict",
                    suggestion="Adjust the prior meeting or change travel buffer to make time.",
                )
            )
        plan.events.append(
            ProactiveEventPlan(
                event=event,
                leave_alert=leave_alert,
                leave_in_minutes=leave_in_minutes,
                remind_at=remind_at,
                question=question,
            )
        )
        previous_end = _parse_datetime(event.end)
    return plan


def _parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _safe_route(provider: MapsProvider, origin: str, destination: str, mode: str) -> RouteDetails | None:
    try:
        return provider.route(origin, destination, mode)
    except Exception:
        return None


def _build_question(event: CalendarEvent, alert: LeaveAlert, remind_at: datetime | None) -> str:
    start_time = _format_time(_parse_datetime(event.start))
    leave_time = _format_time(alert.leave_time)
    reminder = _format_time(remind_at) if remind_at else "shortly before"
    return (
        f"You have {event.title} at {start_time}. "
        f"If you leave at {leave_time}, you'll be on time. "
        f"Should I remind you at {reminder}?"
    )


def _format_time(value: datetime | None) -> str:
    if not value:
        return ""
    return value.strftime("%H:%M")
