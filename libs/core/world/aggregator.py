from __future__ import annotations

from dataclasses import dataclass
import os
from datetime import datetime, timedelta
from typing import Callable

from sqlalchemy.orm import Session

from libs.core import models, email_triage
from libs.core.crypto import decrypt
from libs.core.gmail_client import GmailClient
from libs.core.google_calendar_client import GoogleCalendarClient


DEFAULT_REFRESH_INTERVALS: dict[str, int] = {
    "calendar": 300,
    "location": 120,
    "tasks": 300,
    "smarthome": 300,
    "email": 300,
    "market": 900,
}


Gatherer = Callable[[Session, models.User], object]


@dataclass
class WorldStateSnapshotData:
    location: dict | None
    mobility_mode: str | None
    next_events: list[dict]
    active_tasks: list[dict]
    open_incidents: list[dict]
    home_state_summary: dict | None
    comms_summary: dict | None
    market_summary: dict | None
    derived_risks: list[str]


class WorldStateAggregator:
    def __init__(
        self,
        calendar_gatherer: Gatherer | None = None,
        location_gatherer: Gatherer | None = None,
        tasks_gatherer: Gatherer | None = None,
        smarthome_gatherer: Gatherer | None = None,
        comms_gatherer: Gatherer | None = None,
        market_gatherer: Gatherer | None = None,
    ) -> None:
        self.calendar_gatherer = calendar_gatherer or _calendar_gatherer
        self.location_gatherer = location_gatherer or _location_gatherer
        self.tasks_gatherer = tasks_gatherer or _tasks_gatherer
        self.smarthome_gatherer = smarthome_gatherer or _smarthome_gatherer
        self.comms_gatherer = comms_gatherer or _comms_gatherer
        self.market_gatherer = market_gatherer or _market_gatherer

    def create_snapshot(
        self,
        session,
        user: models.User,
        now: datetime | None = None,
    ) -> models.WorldStateSnapshot:
        now = now or datetime.utcnow()
        config = _get_or_create_config(session, user.id)
        latest = _get_latest_snapshot(session, user.id)
        intervals = {**DEFAULT_REFRESH_INTERVALS, **(config.refresh_intervals_json or {})}

        snapshot_data = self._build_snapshot_data(session, user, now, latest, intervals)
        record = models.WorldStateSnapshot(
            user_id=user.id,
            ts=now,
            location_json=snapshot_data.location,
            mobility_mode=snapshot_data.mobility_mode,
            next_events_json=snapshot_data.next_events,
            active_tasks_json=snapshot_data.active_tasks,
            open_incidents_json=snapshot_data.open_incidents,
            home_state_summary_json=snapshot_data.home_state_summary,
            comms_summary_json=snapshot_data.comms_summary,
            market_summary_json=snapshot_data.market_summary,
            derived_risks_json=snapshot_data.derived_risks,
        )
        session.add(record)
        session.flush()
        return record

    def _build_snapshot_data(
        self,
        session,
        user: models.User,
        now: datetime,
        latest: models.WorldStateSnapshot | None,
        intervals: dict[str, int],
    ) -> WorldStateSnapshotData:
        location = _maybe_refresh(
            "location",
            now,
            latest,
            intervals,
            lambda: self.location_gatherer(session, user),
            lambda: latest.location_json if latest else None,
        )
        mobility_mode = _mobility_mode(session, user)
        next_events = _maybe_refresh(
            "calendar",
            now,
            latest,
            intervals,
            lambda: self.calendar_gatherer(session, user),
            lambda: latest.next_events_json if latest else [],
        )
        active_tasks = _maybe_refresh(
            "tasks",
            now,
            latest,
            intervals,
            lambda: self.tasks_gatherer(session, user),
            lambda: latest.active_tasks_json if latest else [],
        )
        open_incidents = _maybe_refresh(
            "incidents",
            now,
            latest,
            intervals,
            lambda: _incidents_gatherer(session, user),
            lambda: latest.open_incidents_json if latest else [],
        )
        home_state_summary = _maybe_refresh(
            "smarthome",
            now,
            latest,
            intervals,
            lambda: self.smarthome_gatherer(session, user),
            lambda: latest.home_state_summary_json if latest else None,
        )
        comms_summary = _maybe_refresh(
            "email",
            now,
            latest,
            intervals,
            lambda: self.comms_gatherer(session, user),
            lambda: latest.comms_summary_json if latest else None,
        )
        market_summary = _maybe_refresh(
            "market",
            now,
            latest,
            intervals,
            lambda: self.market_gatherer(session, user),
            lambda: latest.market_summary_json if latest else None,
        )
        derived_risks = _derive_risks(now, location, next_events, active_tasks)
        return WorldStateSnapshotData(
            location=location,
            mobility_mode=mobility_mode,
            next_events=next_events,
            active_tasks=active_tasks,
            open_incidents=open_incidents,
            home_state_summary=home_state_summary,
            comms_summary=comms_summary,
            market_summary=market_summary,
            derived_risks=derived_risks,
        )


def _get_latest_snapshot(session, user_id: int) -> models.WorldStateSnapshot | None:
    return (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user_id)
        .order_by(models.WorldStateSnapshot.ts.desc())
        .first()
    )


def _get_or_create_config(session, user_id: int) -> models.WorldStateConfig:
    config = (
        session.query(models.WorldStateConfig)
        .filter(models.WorldStateConfig.user_id == user_id)
        .first()
    )
    if config:
        return config
    config = models.WorldStateConfig(
        user_id=user_id,
        refresh_intervals_json=DEFAULT_REFRESH_INTERVALS,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(config)
    session.flush()
    return config


def _should_refresh(
    domain: str,
    now: datetime,
    latest: models.WorldStateSnapshot | None,
    intervals: dict[str, int],
) -> bool:
    if not latest:
        return True
    interval = intervals.get(domain)
    if interval is None:
        return True
    if interval <= 0:
        return True
    age = (now - latest.ts).total_seconds()
    return age >= interval


def _maybe_refresh(
    domain: str,
    now: datetime,
    latest: models.WorldStateSnapshot | None,
    intervals: dict[str, int],
    gatherer: Callable[[], object],
    fallback: Callable[[], object],
):
    if _should_refresh(domain, now, latest, intervals):
        try:
            return gatherer()
        except Exception:
            return fallback()
    return fallback()


def _mobility_mode(session, user: models.User) -> str | None:
    profile = (
        session.query(models.MobilityProfile)
        .filter(models.MobilityProfile.user_id == user.id)
        .first()
    )
    return profile.default_mode if profile else None


def _calendar_gatherer(session, user: models.User) -> list[dict]:
    account = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .first()
    )
    if not account:
        return []
    client = GoogleCalendarClient(decrypt(account.access_token_enc))
    now = datetime.utcnow()
    window_end = now + timedelta(hours=8)
    events = client.list(now.isoformat() + "Z", window_end.isoformat() + "Z")
    return [event.__dict__ for event in events]


def _location_gatherer(session, user: models.User) -> dict | None:
    location = (
        session.query(models.UserLocation)
        .filter(models.UserLocation.user_id == user.id)
        .first()
    )
    if not location:
        return None
    return {
        "lat": location.latitude,
        "lon": location.longitude,
        "accuracy": location.accuracy_meters,
        "source": location.source,
        "updated_at": location.updated_at.isoformat(),
    }


def _tasks_gatherer(session, user: models.User) -> list[dict]:
    statuses = {
        models.TaskStatus.RUNNING,
        models.TaskStatus.PENDING,
        models.TaskStatus.NEEDS_HUMAN,
        models.TaskStatus.AWAITING_APPROVAL,
    }
    rows = (
        session.query(models.TaskRun, models.Task)
        .join(models.Task, models.Task.id == models.TaskRun.task_id)
        .filter(models.TaskRun.status.in_(statuses))
        .order_by(models.TaskRun.started_at.desc().nullslast(), models.TaskRun.id.desc())
        .all()
    )
    active: list[dict] = []
    seen: set[int] = set()
    for run, task in rows:
        if task.id in seen:
            continue
        seen.add(task.id)
        active.append(
            {
                "task_id": task.id,
                "name": task.name,
                "status": run.status.value,
                "started_at": run.started_at.isoformat() if run.started_at else None,
            }
        )
    return active


def _incidents_gatherer(session, user: models.User) -> list[dict]:
    incidents = (
        session.query(models.Incident)
        .order_by(models.Incident.created_at.desc())
        .limit(10)
        .all()
    )
    return [
        {
            "id": incident.id,
            "title": incident.title,
            "created_at": incident.created_at.isoformat(),
        }
        for incident in incidents
    ]


def _smarthome_gatherer(session, user: models.User) -> dict | None:
    devices = (
        session.query(models.Device)
        .order_by(models.Device.created_at.desc())
        .limit(8)
        .all()
    )
    if not devices:
        return None
    key_states = []
    active_count = 0
    for device in devices:
        state = None
        if isinstance(device.state, dict):
            state = device.state.get("state")
        elif device.state is not None:
            state = device.state
        if state in {"on", "playing", "active"}:
            active_count += 1
        key_states.append(
            {
                "name": device.name,
                "entity_id": device.entity_id,
                "state": state,
            }
        )
    return {
        "total_devices": len(devices),
        "active_devices": active_count,
        "key_states": key_states,
    }


def _comms_gatherer(session, user: models.User) -> dict:
    unread_total = 0
    unread_important = 0
    latest_unread: dict | None = None
    important_threads: list[dict] = []
    account = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .first()
    )
    if account:
        try:
            client = GmailClient(decrypt(account.access_token_enc))
            unread = client.search("in:inbox is:unread")
            unread_total = len(unread)
            limit = int(os.getenv("EMAIL_TRIAGE_LIMIT", "6"))
            triaged = email_triage.triage_inbox(session, user, unread[:limit], user.email)
            for message, decision in triaged:
                if decision.category == "important":
                    unread_important += 1
                    important_threads.append(
                        {
                            "id": message.thread_id,
                            "from": message.from_email,
                            "subject": message.subject,
                            "received_at": message.received_at,
                            "summary": decision.summary,
                        }
                    )
            if unread:
                message = unread[0]
                latest_unread = {
                    "id": message.id,
                    "from": message.from_email,
                    "subject": message.subject,
                    "received_at": message.received_at,
                }
        except Exception:
            unread_total = unread_total
    missed_statuses = {"missed", "blocked", "rejected"}
    missed_calls = (
        session.query(models.CallRecord)
        .filter(models.CallRecord.user_id == user.id)
        .filter(
            (models.CallRecord.status.in_(missed_statuses))
            | (models.CallRecord.routing_action.in_(missed_statuses))
        )
        .count()
    )
    last_call = (
        session.query(models.CallRecord)
        .filter(models.CallRecord.user_id == user.id)
        .order_by(models.CallRecord.created_at.desc())
        .first()
    )
    return {
        "unread_total": unread_total,
        "unread_important_emails": unread_important,
        "important_threads": important_threads,
        "latest_unread": latest_unread,
        "missed_calls": missed_calls,
        "last_call_at": last_call.created_at.isoformat() if last_call else None,
    }


def _market_gatherer(session, user: models.User) -> dict | None:
    profile = (
        session.query(models.StrategyProfile)
        .filter(models.StrategyProfile.user_id == user.id)
        .order_by(models.StrategyProfile.updated_at.desc())
        .first()
    )
    if not profile or not profile.watchlist:
        return None
    return {
        "watchlist": [
            {"symbol": symbol, "delta": None}
            for symbol in profile.watchlist
        ]
    }


def _derive_risks(
    now: datetime,
    location: dict | None,
    next_events: list[dict],
    active_tasks: list[dict],
) -> list[str]:
    risks: list[str] = []
    if active_tasks and len(active_tasks) >= 5:
        risks.append("overload_risk")
    upcoming = _next_upcoming_event(now, next_events)
    if upcoming and not location:
        if upcoming.get("start") and _minutes_until(now, upcoming.get("start")) <= 30:
            risks.append("late_risk")
    if _has_conflict(next_events):
        risks.append("conflict_risk")
    return risks


def _next_upcoming_event(now: datetime, events: list[dict]) -> dict | None:
    parsed = []
    for event in events:
        start = _parse_datetime(event.get("start"))
        if start:
            parsed.append((start, event))
    if not parsed:
        return None
    parsed.sort(key=lambda item: item[0])
    for start, event in parsed:
        now_norm, start_norm = _normalize_dt_pair(now, start)
        if start_norm >= now_norm:
            return event
    return parsed[0][1]


def _has_conflict(events: list[dict]) -> bool:
    parsed = []
    for event in events:
        start = _parse_datetime(event.get("start"))
        end = _parse_datetime(event.get("end"))
        if start and end:
            parsed.append((start, end))
    parsed.sort(key=lambda item: item[0])
    for idx in range(1, len(parsed)):
        prev_end = parsed[idx - 1][1]
        current_start = parsed[idx][0]
        if current_start < prev_end:
            return True
    return False


def _minutes_until(now: datetime, iso: str | None) -> int:
    target = _parse_datetime(iso)
    if not target:
        return 999
    now, target = _normalize_dt_pair(now, target)
    return int((target - now).total_seconds() / 60)


def _normalize_dt_pair(now: datetime, other: datetime) -> tuple[datetime, datetime]:
    if other.tzinfo and now.tzinfo is None:
        now = now.replace(tzinfo=other.tzinfo)
    elif now.tzinfo and other.tzinfo is None:
        other = other.replace(tzinfo=now.tzinfo)
    return now, other


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
