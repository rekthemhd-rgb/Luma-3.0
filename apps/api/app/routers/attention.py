from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import autonomy, governance, models
from libs.core.proactive_attention import ensure_policy_defaults
from libs.core.schemas import (
    AttentionAckRequest,
    AttentionApprovalRequest,
    AttentionDecisionRead,
    AttentionSnoozeRequest,
    NotificationPolicyRead,
    NotificationPolicyUpdate,
)

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/attention", tags=["attention"])


def _get_or_create_policy(session: Session, user_id: int) -> models.NotificationPolicy:
    policy = (
        session.query(models.NotificationPolicy)
        .filter(models.NotificationPolicy.user_id == user_id)
        .first()
    )
    if policy:
        ensure_policy_defaults(policy)
        return policy
    policy = models.NotificationPolicy(user_id=user_id)
    ensure_policy_defaults(policy)
    session.add(policy)
    session.flush()
    return policy


def _policy_read(policy: models.NotificationPolicy) -> NotificationPolicyRead:
    return NotificationPolicyRead(
        id=policy.id,
        user_id=policy.user_id,
        enabled=bool(policy.enabled),
        quiet_hours=policy.quiet_hours_json or {},
        max_notifications_per_hour=int(policy.max_notifications_per_hour),
        max_notifications_per_day=int(policy.max_notifications_per_day),
        per_channel=policy.per_channel_json or {},
        cooldowns=policy.cooldowns_json or {},
        categories_enabled=policy.categories_enabled_json or {},
        minimum_priority_to_notify=int(policy.minimum_priority_to_notify),
        focus_mode=policy.focus_mode,
        meeting_silence=policy.meeting_silence,
        night_silence=policy.night_silence,
        night_start_hour=policy.night_start_hour,
        night_end_hour=policy.night_end_hour,
        late_risk_threshold_minutes=policy.late_risk_threshold_minutes,
        overload_cooldown_minutes=policy.overload_cooldown_minutes,
        created_at=policy.created_at,
        updated_at=policy.updated_at,
    )


@router.get("/policy", response_model=NotificationPolicyRead)
def get_policy(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    policy = _get_or_create_policy(session, user.id)
    return _policy_read(policy)


def _build_actions(session: Session, user: models.User, decision: models.AttentionDecision) -> list[dict]:
    payload = decision.payload_json or {}
    actions: list[dict] = []
    for suggested in payload.get("suggested_actions") or []:
        action_type = str(suggested.get("action_type") or "").strip().lower() or _suggested_action_type(suggested)
        execution_mode = "ask"
        autonomy_reason = None
        needs_clarification = False
        if action_type:
            confidence = _suggested_confidence(payload, suggested)
            action_decision = autonomy.evaluate_action(
                session,
                action_type=action_type,
                payload=suggested.get("args") or {},
                confidence=confidence,
                user_id=user.id,
            )
            execution_mode = "auto" if action_decision.allowed and not action_decision.requires_approval else "ask"
            autonomy_reason = action_decision.reason
            needs_clarification = bool(action_decision.needs_clarification)
        actions.append(
            {
                "type": "actionspec",
                "label": f"{suggested.get('domain')}.{suggested.get('action')}",
                "payload": suggested,
                "action_type": action_type or None,
                "execution_mode": execution_mode,
                "autonomy_reason": autonomy_reason,
                "needs_clarification": needs_clarification,
                "why_now": suggested.get("why_now"),
            }
        )
    screen = payload.get("screen")
    if screen:
        actions.append({"type": "open_screen", "target": screen, "label": "Open"})
    if payload.get("approval_request"):
        actions.append({"type": "request_approval", "label": "Request Approval"})
    actions.append({"type": "ack", "label": "Acknowledge"})
    actions.append({"type": "snooze", "label": "Snooze"})
    return actions


def _decision_read(
    session: Session,
    user: models.User,
    decision: models.AttentionDecision,
    snoozed_until: datetime | None = None,
) -> AttentionDecisionRead:
    return AttentionDecisionRead(
        id=decision.id,
        snapshot_id=decision.snapshot_id,
        decision_type=decision.decision_type.value,
        channel=decision.channel.value,
        message=decision.message,
        reason=decision.reason,
        urgency_score=decision.urgency_score,
        requires_ack=decision.requires_ack,
        status=decision.status.value,
        created_at=decision.created_at,
        acknowledged_at=decision.acknowledged_at,
        payload=decision.payload_json,
        actions=_build_actions(session, user, decision),
        snoozed_until=snoozed_until,
    )


@router.get("/queue", response_model=list[AttentionDecisionRead])
def attention_queue(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    now = datetime.utcnow()
    snoozed = (
        session.query(models.AttentionSnooze)
        .filter(
            models.AttentionSnooze.user_id == user.id,
            models.AttentionSnooze.snoozed_until > now,
        )
        .all()
    )
    snoozed_ids = {record.decision_id for record in snoozed}

    decisions = (
        session.query(models.AttentionDecision)
        .filter(
            models.AttentionDecision.user_id == user.id,
            models.AttentionDecision.status == models.AttentionDecisionStatus.PENDING,
            ~models.AttentionDecision.id.in_(snoozed_ids),
        )
        .order_by(models.AttentionDecision.created_at.desc())
        .limit(100)
        .all()
    )
    snooze_map = {record.decision_id: record.snoozed_until for record in snoozed}
    return [_decision_read(session, user, decision, snooze_map.get(decision.id)) for decision in decisions]


@router.post("/ack", response_model=AttentionDecisionRead)
def ack_attention(
    payload: AttentionAckRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    decision = session.get(models.AttentionDecision, payload.decision_id)
    if not decision or decision.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Decision not found")
    decision.status = models.AttentionDecisionStatus.ACKED
    decision.acknowledged_at = datetime.utcnow()
    session.add(decision)
    session.query(models.AttentionSnooze).filter(
        models.AttentionSnooze.decision_id == decision.id
    ).delete()
    return _decision_read(session, user, decision)


@router.post("/snooze", response_model=AttentionDecisionRead)
def snooze_attention(
    payload: AttentionSnoozeRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    decision = session.get(models.AttentionDecision, payload.decision_id)
    if not decision or decision.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Decision not found")
    minutes = max(5, min(payload.minutes, 1440))
    until = datetime.utcnow() + timedelta(minutes=minutes)
    record = (
        session.query(models.AttentionSnooze)
        .filter(models.AttentionSnooze.decision_id == decision.id)
        .first()
    )
    if record:
        record.snoozed_until = until
    else:
        record = models.AttentionSnooze(
            user_id=user.id,
            decision_id=decision.id,
            snoozed_until=until,
            created_at=datetime.utcnow(),
        )
    session.add(record)
    return _decision_read(session, user, decision, record.snoozed_until)


@router.post("/request_approval")
def request_approval(
    payload: AttentionApprovalRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    decision = session.get(models.AttentionDecision, payload.decision_id)
    if not decision or decision.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Decision not found")
    details = (decision.payload_json or {}).get("approval_request")
    if not details:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No approval request configured")
    action_type = details.get("action_type")
    action_payload = details.get("payload") or {}
    summary_md = details.get("summary_md") or details.get("summary") or "Requested approval"
    if not action_type:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing action_type")
    approval = governance.request_action_intent(
        session,
        user.id,
        action_type,
        action_payload,
        summary_md,
    )
    decision.status = models.AttentionDecisionStatus.ACKED
    decision.acknowledged_at = datetime.utcnow()
    session.add(decision)
    return {"approval_id": approval.id}


def _suggested_action_type(suggested: dict) -> str:
    domain = str(suggested.get("domain") or "").strip().lower()
    action = str(suggested.get("action") or "").strip().lower()
    mapping = {
        ("calendar", "open_event"): "open_calendar_event",
        ("email", "review_batch"): "review_email_batch",
        ("trading", "review_risk"): "review_trading_risk",
        ("tasks", "review_overdue"): "review_task_queue",
        ("tasks", "review_due_soon"): "review_task_queue",
        ("world", "open_risk_brief"): "review_world_risk",
        ("system", "diagnostics"): "check_system_health",
    }
    return mapping.get((domain, action), "")


def _suggested_confidence(payload: dict, suggested: dict) -> float:
    priority = int(payload.get("priority") or 0)
    risk_tier = int(suggested.get("risk_tier") or 0)
    base = 0.6 + (0.1 * max(0, min(priority, 3)))
    if risk_tier >= 2:
        base -= 0.15
    return max(0.2, min(0.95, base))


@router.patch("/policy", response_model=NotificationPolicyRead)
def update_policy(
    payload: NotificationPolicyUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    policy = _get_or_create_policy(session, user.id)
    now = datetime.utcnow()
    data = payload.model_dump(exclude_unset=True)
    mapped = {
        "quiet_hours": "quiet_hours_json",
        "per_channel": "per_channel_json",
        "cooldowns": "cooldowns_json",
        "categories_enabled": "categories_enabled_json",
    }
    for key, value in data.items():
        target = mapped.get(key, key)
        setattr(policy, target, value)
    ensure_policy_defaults(policy)
    policy.updated_at = now
    session.add(policy)
    return _policy_read(policy)
