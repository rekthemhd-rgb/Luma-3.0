from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable

from .calendar_tools import CalendarEvent


@dataclass
class TimeWindow:
    start: str
    end: str


@dataclass
class TimeOption:
    start: str
    end: str
    label: str


PREFERENCE_MORNING = "morning"
PREFERENCE_AFTERNOON = "afternoon"
PREFERENCE_ANY = "any"


def build_time_window(text: str) -> TimeWindow:
    normalized = text.lower()
    now = datetime.utcnow()

    if "nächste woche" in normalized or "next week" in normalized:
        start = _next_week_start(now)
        end = start + timedelta(days=5, hours=8)
        return TimeWindow(start=start.isoformat() + "Z", end=end.isoformat() + "Z")

    if "morgen" in normalized or "tomorrow" in normalized:
        start = _next_day_start(now)
        end = start + timedelta(hours=8)
        return TimeWindow(start=start.isoformat() + "Z", end=end.isoformat() + "Z")

    if "heute" in normalized or "today" in normalized:
        start = _day_start(now)
        end = start + timedelta(hours=8)
        if now > end:
            start = _next_day_start(now)
            end = start + timedelta(hours=8)
        return TimeWindow(start=start.isoformat() + "Z", end=end.isoformat() + "Z")

    start = _day_start(now)
    end = start + timedelta(days=7, hours=8)
    return TimeWindow(start=start.isoformat() + "Z", end=end.isoformat() + "Z")


def preference_from_text(text: str) -> str:
    normalized = text.lower()
    if "vormittag" in normalized or "morning" in normalized:
        return PREFERENCE_MORNING
    if "nachmittag" in normalized or "afternoon" in normalized:
        return PREFERENCE_AFTERNOON
    return PREFERENCE_ANY


def calculate_free_slots(
    events: Iterable[CalendarEvent],
    duration_minutes: int,
    window_start: str,
    window_end: str,
) -> list[dict[str, str]]:
    start_dt = _parse_datetime(window_start)
    end_dt = _parse_datetime(window_end)
    busy = []
    for event in events:
        try:
            start = _parse_datetime(event.start)
            end = _parse_datetime(event.end)
        except ValueError:
            continue
        busy.append((start, end))
    busy.sort(key=lambda x: x[0])

    slots = []
    cursor = start_dt
    delta = duration_minutes * 60
    for start, end in busy:
        if (start - cursor).total_seconds() >= delta:
            slots.append({"start": cursor.isoformat(), "end": start.isoformat()})
        if end > cursor:
            cursor = end
    if (end_dt - cursor).total_seconds() >= delta:
        slots.append({"start": cursor.isoformat(), "end": end_dt.isoformat()})
    return slots


def propose_time_options(
    events: Iterable[CalendarEvent],
    duration_minutes: int,
    window_start: str,
    window_end: str,
    preference: str = PREFERENCE_ANY,
    limit: int = 4,
) -> list[TimeOption]:
    slots = calculate_free_slots(events, duration_minutes, window_start, window_end)
    options: list[TimeOption] = []
    for slot in slots:
        if len(options) >= limit:
            break
        cursor = _parse_datetime(slot["start"])
        slot_end = _parse_datetime(slot["end"])
        step = max(30, duration_minutes)
        while cursor + timedelta(minutes=duration_minutes) <= slot_end and len(options) < limit:
            start = cursor.isoformat()
            end = (cursor + timedelta(minutes=duration_minutes)).isoformat()
            if preference == PREFERENCE_ANY or _slot_matches_preference({"start": start}, preference):
                options.append(
                    TimeOption(
                        start=_to_z(start),
                        end=_to_z(end),
                        label=_format_label(start, end),
                    )
                )
            cursor += timedelta(minutes=step)
    return options


def _slot_matches_preference(slot: dict[str, str], preference: str) -> bool:
    start_dt = _parse_datetime(slot["start"])
    if preference == PREFERENCE_MORNING:
        return 8 <= start_dt.hour < 12
    if preference == PREFERENCE_AFTERNOON:
        return 12 <= start_dt.hour < 17
    return True


def _format_label(start: str, end: str) -> str:
    start_dt = _parse_datetime(start)
    end_dt = _parse_datetime(end)
    return f"{start_dt.strftime('%a %d.%m %H:%M')} - {end_dt.strftime('%H:%M')}"


def _parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _to_z(value: str) -> str:
    return value.replace("+00:00", "Z")


def _next_week_start(now: datetime) -> datetime:
    days_ahead = (7 - now.weekday()) % 7
    days_ahead = 7 if days_ahead == 0 else days_ahead
    start = (now + timedelta(days=days_ahead)).replace(hour=9, minute=0, second=0, microsecond=0)
    return start


def _next_day_start(now: datetime) -> datetime:
    start = (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    return start


def _day_start(now: datetime) -> datetime:
    return now.replace(hour=9, minute=0, second=0, microsecond=0)
