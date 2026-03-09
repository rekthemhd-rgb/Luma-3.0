from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from libs.core import autonomy, models
from libs.core.attention_engine import AttentionEngine
from libs.core.world import WorldStateAggregator


def _check_kill_switch(session) -> None:
    setting = session.query(models.Setting).filter(models.Setting.key == "kill_switch").first()
    if setting and setting.value.lower() == "true":
        raise RuntimeError("Kill switch is enabled")


@dataclass
class JarvisLoopResult:
    run_id: int
    user_count: int
    decisions_created: int


def run_once(
    session,
    users: list[models.User] | None = None,
    aggregator: WorldStateAggregator | None = None,
    engine: AttentionEngine | None = None,
) -> JarvisLoopResult:
    _check_kill_switch(session)
    aggregator = aggregator or WorldStateAggregator()
    engine = engine or AttentionEngine()
    users = users or session.query(models.User).all()

    run = models.JarvisLoopRun(
        started_at=datetime.utcnow(),
        status="running",
    )
    session.add(run)
    session.flush()

    decisions_created = 0
    for user in users:
        snapshot = aggregator.create_snapshot(session, user)
        work_style = (
            session.query(models.WorkStyleProfile)
            .filter(models.WorkStyleProfile.user_id == user.id)
            .first()
        )
        policy = _get_or_create_notification_policy(session, user.id)
        truth_pref = _get_or_create_truth_preference(session, user.id, "attention")
        decisions = engine.evaluate(snapshot, work_style, truth_pref, policy)
        autonomy_settings = autonomy.get_autonomy_settings(session)
        if autonomy.should_reduce_interrupts(autonomy_settings, datetime.utcnow()):
            decisions = [
                decision
                for decision in decisions
                if decision.urgency_score >= 80
                or decision.decision_type == models.AttentionDecisionType.ESCALATE
            ]
            if not decisions:
                decisions = [engine._silent("quiet_hours")]  # noqa: SLF001
        for decision in decisions:
            if decision.decision_type == models.AttentionDecisionType.SILENT:
                continue
            record = models.AttentionDecision(
                user_id=user.id,
                snapshot_id=snapshot.id,
                decision_type=decision.decision_type,
                channel=decision.channel,
                message=decision.message,
                reason=decision.reason,
                urgency_score=decision.urgency_score,
                requires_ack=decision.requires_ack,
                status=models.AttentionDecisionStatus.PENDING,
            )
            session.add(record)
            session.flush()
            _create_attention_hud_card(session, user.id, record)
            decisions_created += 1
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action="jarvis_loop_run",
                path="worker.jarvis_loop",
                method="LOOP",
            )
        )

    run.finished_at = datetime.utcnow()
    run.status = "completed"
    run.summary_json = {
        "users": len(users),
        "decisions": decisions_created,
    }
    session.add(run)
    return JarvisLoopResult(run_id=run.id, user_count=len(users), decisions_created=decisions_created)


def _get_or_create_notification_policy(session, user_id: int) -> models.NotificationPolicy:
    policy = (
        session.query(models.NotificationPolicy)
        .filter(models.NotificationPolicy.user_id == user_id)
        .first()
    )
    if policy:
        return policy
    policy = models.NotificationPolicy(user_id=user_id)
    session.add(policy)
    session.flush()
    return policy


def _get_or_create_truth_preference(
    session,
    user_id: int,
    category: str,
) -> models.TruthConsentPreference:
    preference = (
        session.query(models.TruthConsentPreference)
        .filter(
            models.TruthConsentPreference.user_id == user_id,
            models.TruthConsentPreference.category == category,
        )
        .first()
    )
    if preference:
        return preference
    preference = models.TruthConsentPreference(
        user_id=user_id,
        category=category,
        mode=models.TruthConsentMode.ALWAYS_ASK,
        updated_at=datetime.utcnow(),
    )
    session.add(preference)
    session.flush()
    return preference


def _create_attention_hud_card(
    session,
    user_id: int,
    decision: models.AttentionDecision,
) -> None:
    payload = {
        "decision_id": decision.id,
        "message": decision.message,
        "reason": decision.reason,
        "urgency_score": decision.urgency_score,
        "requires_ack": decision.requires_ack,
        "channel": decision.channel.value,
        "type": decision.decision_type.value,
    }
    session.add(
        models.HudCard(
            user_id=user_id,
            card_type="attention",
            payload_json=payload,
            priority=min(100, 40 + decision.urgency_score),
            status=models.HudCardStatus.ACTIVE,
        )
    )
