from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from libs.core import models


@dataclass
class AttentionDecisionPayload:
    decision_type: models.AttentionDecisionType
    channel: models.AttentionChannel
    message: str
    reason: str
    urgency_score: int
    requires_ack: bool


class AttentionEngine:
    def evaluate(
        self,
        snapshot: models.WorldStateSnapshot,
        work_style: models.WorkStyleProfile | None,
        truth_pref: models.TruthConsentPreference | None,
        policy: models.NotificationPolicy,
    ) -> list[AttentionDecisionPayload]:
        now = datetime.utcnow()
        decisions: list[AttentionDecisionPayload] = []
        derived_risks = set(snapshot.derived_risks_json or [])

        if _is_night(now, policy) and not _has_emergency_signal(derived_risks):
            return [self._silent("night_silence")]

        meeting_active = policy.meeting_silence and _meeting_in_progress(now, snapshot.next_events_json or [])
        late_risk = "late_risk" in derived_risks
        if meeting_active and not late_risk:
            return [self._silent("meeting_in_progress")]

        late_risk_minutes = _minutes_until_start(snapshot.next_events_json or [])
        if late_risk and late_risk_minutes <= policy.late_risk_threshold_minutes:
            decision = self._late_risk_decision(snapshot, policy, truth_pref)
            decisions.append(decision)

        if "overload_risk" in derived_risks:
            decisions.append(self._overload_risk_decision(truth_pref))

        if not decisions:
            return [self._silent("no_actionable_risks")]

        if policy.focus_mode:
            critical = [d for d in decisions if d.urgency_score >= 80 or d.decision_type == models.AttentionDecisionType.ESCALATE]
            return critical or [self._silent("focus_mode")]

        return decisions

    def _silent(self, reason: str) -> AttentionDecisionPayload:
        return AttentionDecisionPayload(
            decision_type=models.AttentionDecisionType.SILENT,
            channel=models.AttentionChannel.HUD,
            message="",
            reason=reason,
            urgency_score=0,
            requires_ack=False,
        )

    def _late_risk_decision(
        self,
        snapshot: models.WorldStateSnapshot,
        policy: models.NotificationPolicy,
        truth_pref: models.TruthConsentPreference | None,
    ) -> AttentionDecisionPayload:
        event = _next_event(snapshot.next_events_json or [])
        title = event.get("title", "next event") if event else "next event"
        start = event.get("start") if event else None
        message = f"Leave soon for {title}." if not start else f"Leave soon for {title} at {start}."
        urgency = max(80, policy.late_risk_threshold_minutes)
        return AttentionDecisionPayload(
            decision_type=models.AttentionDecisionType.NOTIFY,
            channel=models.AttentionChannel.VOICE,
            message=message,
            reason="late_risk",
            urgency_score=urgency,
            requires_ack=_requires_ack(truth_pref, urgency),
        )

    def _overload_risk_decision(
        self,
        truth_pref: models.TruthConsentPreference | None,
    ) -> AttentionDecisionPayload:
        message = "You're overloaded. Want me to suggest schedule adjustments?"
        urgency = 55
        return AttentionDecisionPayload(
            decision_type=models.AttentionDecisionType.ASK,
            channel=models.AttentionChannel.HUD,
            message=message,
            reason="overload_risk",
            urgency_score=urgency,
            requires_ack=_requires_ack(truth_pref, urgency),
        )


def _requires_ack(
    preference: models.TruthConsentPreference | None,
    urgency: int,
) -> bool:
    if not preference:
        return urgency >= 70
    if preference.mode == models.TruthConsentMode.NEVER:
        return False
    if preference.mode == models.TruthConsentMode.ASK_IF_SEVERE:
        return urgency >= 70
    return True


def _has_emergency_signal(risks: set[str]) -> bool:
    return bool({"home_security", "emergency"} & risks)


def _is_night(now: datetime, policy: models.NotificationPolicy) -> bool:
    if not policy.night_silence:
        return False
    start = policy.night_start_hour
    end = policy.night_end_hour
    if start == end:
        return True
    if start < end:
        return start <= now.hour < end
    return now.hour >= start or now.hour < end


def _meeting_in_progress(now: datetime, events: list[dict]) -> bool:
    for event in events:
        start = _parse_datetime(event.get("start"))
        end = _parse_datetime(event.get("end"))
        if start and end:
            now_norm, start_norm = _normalize_dt_pair(now, start)
            now_norm, end_norm = _normalize_dt_pair(now_norm, end)
            if start_norm <= now_norm <= end_norm:
                return True
    return False


def _next_event(events: list[dict]) -> dict | None:
    parsed = []
    for event in events:
        start = _parse_datetime(event.get("start"))
        if start:
            parsed.append((start, event))
    if not parsed:
        return None
    parsed.sort(key=lambda item: item[0])
    return parsed[0][1]


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _minutes_until_start(events: list[dict]) -> int:
    now = datetime.utcnow()
    event = _next_event(events)
    if not event:
        return 999
    start = _parse_datetime(event.get("start"))
    if not start:
        return 999
    now, start = _normalize_dt_pair(now, start)
    return int((start - now).total_seconds() / 60)


def _normalize_dt_pair(now: datetime, other: datetime) -> tuple[datetime, datetime]:
    if other.tzinfo and now.tzinfo is None:
        now = now.replace(tzinfo=other.tzinfo)
    elif now.tzinfo and other.tzinfo is None:
        other = other.replace(tzinfo=now.tzinfo)
    return now, other
