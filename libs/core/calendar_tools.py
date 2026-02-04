from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class CalendarEvent:
    id: str
    title: str
    start: str
    end: str
    location: str | None
    attendees: list[str]


@dataclass
class CalendarSlot:
    start: str
    end: str


class CalendarTool(Protocol):
    def list(self, time_min: str, time_max: str) -> list[CalendarEvent]:
        ...

    def create_event(
        self,
        title: str,
        start: str,
        end: str,
        location: str | None,
        attendees: list[str],
    ) -> CalendarEvent:
        ...

    def update_event(self, event_id: str, changes: dict) -> CalendarEvent:
        ...
