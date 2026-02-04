from __future__ import annotations

from datetime import datetime, timedelta

from libs.core import models


def get_or_create_user_model(session, user_id: int) -> models.UserModel:
    model = (
        session.query(models.UserModel)
        .filter(models.UserModel.user_id == user_id)
        .first()
    )
    if model:
        return model
    model = models.UserModel(
        user_id=user_id,
        decision_style="cautious",
        risk_tolerance="med",
        interruption_tolerance="med",
        procrastination_patterns_json=[],
        communication_style_defaults_json={"tone": "neutral", "brevity": "balanced"},
        reliability_metrics_json={"missed_deadlines_pct": 0, "response_latency_minutes": 0},
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(model)
    session.flush()
    return model


def record_signal(
    session,
    user_id: int,
    event_type: str,
    payload: dict | None = None,
) -> models.UserSignal:
    signal = models.UserSignal(
        user_id=user_id,
        event_type=event_type,
        payload_json=payload or {},
        created_at=datetime.utcnow(),
    )
    session.add(signal)
    session.flush()
    _propose_updates(session, user_id, event_type)
    return signal


def _propose_updates(session, user_id: int, event_type: str) -> None:
    now = datetime.utcnow()
    week_ago = now - timedelta(days=7)
    signals = (
        session.query(models.UserSignal)
        .filter(
            models.UserSignal.user_id == user_id,
            models.UserSignal.created_at >= week_ago,
            models.UserSignal.event_type == event_type,
        )
        .count()
    )
    if event_type in {"edited_draft", "rejected_draft"} and signals >= 3:
        _create_proposal(
            session,
            user_id,
            "communication_style_defaults",
            {
                "communication_style_defaults": {
                    "tone": "more_formal",
                    "brevity": "shorter",
                }
            },
            reason="draft_edits_pattern",
        )
    if event_type in {"postponed_event", "missed_event"} and signals >= 2:
        _create_proposal(
            session,
            user_id,
            "procrastination_patterns",
            {"procrastination_patterns": ["calendar_slippage"]},
            reason="calendar_slippage",
        )
    if event_type == "overtrade" and signals >= 1:
        _create_proposal(
            session,
            user_id,
            "risk_tolerance",
            {"risk_tolerance": "low"},
            reason="overtrade_detected",
        )


def _create_proposal(
    session,
    user_id: int,
    proposal_key: str,
    changes: dict,
    reason: str,
) -> models.UserModelProposal:
    existing = (
        session.query(models.UserModelProposal)
        .filter(
            models.UserModelProposal.user_id == user_id,
            models.UserModelProposal.proposal_key == proposal_key,
            models.UserModelProposal.status == models.UserModelProposalStatus.PENDING,
        )
        .first()
    )
    if existing:
        return existing
    proposal = models.UserModelProposal(
        user_id=user_id,
        proposal_key=proposal_key,
        proposed_changes_json=changes,
        reason=reason,
        status=models.UserModelProposalStatus.PENDING,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(proposal)
    session.flush()
    return proposal


def apply_proposal(session, proposal: models.UserModelProposal) -> models.UserModel:
    model = get_or_create_user_model(session, proposal.user_id)
    changes = proposal.proposed_changes_json or {}
    if "decision_style" in changes:
        model.decision_style = changes["decision_style"]
    if "risk_tolerance" in changes:
        model.risk_tolerance = changes["risk_tolerance"]
    if "interruption_tolerance" in changes:
        model.interruption_tolerance = changes["interruption_tolerance"]
    if "procrastination_patterns" in changes:
        model.procrastination_patterns_json = changes["procrastination_patterns"]
    if "communication_style_defaults" in changes:
        defaults = model.communication_style_defaults_json or {}
        defaults.update(changes["communication_style_defaults"])
        model.communication_style_defaults_json = defaults
    if "reliability_metrics" in changes:
        model.reliability_metrics_json = changes["reliability_metrics"]
    model.updated_at = datetime.utcnow()
    session.add(model)
    proposal.status = models.UserModelProposalStatus.APPROVED
    proposal.applied_at = datetime.utcnow()
    proposal.updated_at = datetime.utcnow()
    session.add(proposal)
    return model


def build_weekly_report(session, user_id: int) -> dict:
    model = get_or_create_user_model(session, user_id)
    week_ago = datetime.utcnow() - timedelta(days=7)
    signals = (
        session.query(models.UserSignal)
        .filter(models.UserSignal.user_id == user_id, models.UserSignal.created_at >= week_ago)
        .all()
    )
    counts: dict[str, int] = {}
    for signal in signals:
        counts[signal.event_type] = counts.get(signal.event_type, 0) + 1
    return {
        "decision_style": model.decision_style,
        "risk_tolerance": model.risk_tolerance,
        "interruption_tolerance": model.interruption_tolerance,
        "procrastination_patterns": model.procrastination_patterns_json or [],
        "communication_style_defaults": model.communication_style_defaults_json or {},
        "reliability_metrics": model.reliability_metrics_json or {},
        "signal_counts": counts,
    }
