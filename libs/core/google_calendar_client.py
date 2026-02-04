from __future__ import annotations

import httpx

from .calendar_tools import CalendarEvent


class GoogleCalendarClient:
    def __init__(self, access_token: str):
        self._token = access_token

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def list(self, time_min: str, time_max: str) -> list[CalendarEvent]:
        url = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
        params = {
            "timeMin": time_min,
            "timeMax": time_max,
            "singleEvents": True,
            "orderBy": "startTime",
            "maxResults": 50,
        }
        response = httpx.get(url, params=params, headers=self._headers(), timeout=10)
        response.raise_for_status()
        items = response.json().get("items", [])
        events = []
        for item in items:
            start = item.get("start", {}).get("dateTime") or item.get("start", {}).get("date")
            end = item.get("end", {}).get("dateTime") or item.get("end", {}).get("date")
            attendees = [att.get("email") for att in item.get("attendees", []) if att.get("email")]
            events.append(
                CalendarEvent(
                    id=item.get("id", ""),
                    title=item.get("summary", ""),
                    start=start,
                    end=end,
                    location=item.get("location"),
                    attendees=attendees,
                )
            )
        return events

    def create_event(
        self,
        title: str,
        start: str,
        end: str,
        location: str | None,
        attendees: list[str],
    ) -> CalendarEvent:
        url = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
        payload = {
            "summary": title,
            "start": {"dateTime": start},
            "end": {"dateTime": end},
            "location": location,
            "attendees": [{"email": email} for email in attendees],
        }
        response = httpx.post(url, json=payload, headers=self._headers(), timeout=10)
        response.raise_for_status()
        item = response.json()
        return CalendarEvent(
            id=item.get("id", ""),
            title=item.get("summary", ""),
            start=item.get("start", {}).get("dateTime", ""),
            end=item.get("end", {}).get("dateTime", ""),
            location=item.get("location"),
            attendees=attendees,
        )

    def update_event(self, event_id: str, changes: dict) -> CalendarEvent:
        url = f"https://www.googleapis.com/calendar/v3/calendars/primary/events/{event_id}"
        response = httpx.patch(url, json=changes, headers=self._headers(), timeout=10)
        response.raise_for_status()
        item = response.json()
        attendees = [att.get("email") for att in item.get("attendees", []) if att.get("email")]
        return CalendarEvent(
            id=item.get("id", event_id),
            title=item.get("summary", ""),
            start=item.get("start", {}).get("dateTime", ""),
            end=item.get("end", {}).get("dateTime", ""),
            location=item.get("location"),
            attendees=attendees,
        )
