from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from . import guardrails, models


@dataclass
class MirrorMetric:
    label: str
    value: int


@dataclass
class CognitiveMirrorReport:
    summary_md: str
    metrics: list[MirrorMetric]
    examples: list[str]


def generate_weekly_report(session: Session, user_id: int, days: int = 7) -> CognitiveMirrorReport:
    now = datetime.utcnow()
    start = now - timedelta(days=days)
    examples: list[str] = []
    metrics: list[MirrorMetric] = []

    overdue_followups = (
        session.query(models.FollowUp)
        .filter(
            models.FollowUp.user_id == user_id,
            models.FollowUp.due_at.isnot(None),
            models.FollowUp.due_at <= now,
            models.FollowUp.due_at >= start,
            models.FollowUp.status.in_(
                [models.FollowUpStatus.OPEN, models.FollowUpStatus.REMINDED],
            ),
        )
        .order_by(models.FollowUp.due_at.asc())
        .all()
    )
    if overdue_followups:
        metrics.append(MirrorMetric("missed_deadlines", len(overdue_followups)))
        for item in overdue_followups[:3]:
            examples.append(f"Follow-up overdue: {item.suggested_action} (due {item.due_at.date()})")

    rejected_drafts = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user_id,
            models.ApprovalRequest.action_type == "send_email",
            models.ApprovalRequest.status == models.ApprovalStatus.REJECTED,
            models.ApprovalRequest.created_at >= start,
        )
        .order_by(models.ApprovalRequest.created_at.desc())
        .all()
    )
    if rejected_drafts:
        metrics.append(MirrorMetric("rejected_drafts", len(rejected_drafts)))
        for item in rejected_drafts[:3]:
            examples.append(f"Rejected draft on {item.created_at.date()}.")

    rushed_subjects = (
        session.query(models.EmailDraft)
        .filter(
            models.EmailDraft.user_id == user_id,
            models.EmailDraft.created_at >= start,
        )
        .order_by(models.EmailDraft.created_at.desc())
        .all()
    )
    rushed_hits = []
    for draft in rushed_subjects:
        subject = draft.subject or ""
        if any(marker in subject.lower() for marker in ("asap", "urgent", "!!!")):
            rushed_hits.append(subject)
    if rushed_hits:
        metrics.append(MirrorMetric("rushed_messages", len(rushed_hits)))
        for subject in rushed_hits[:3]:
            examples.append(f"Rushed subject detected: {subject}")

    emotional_flags = []
    emotional_sources = [item.suggested_action or "" for item in overdue_followups[:10]]
    emotional_sources.extend(subject for subject in rushed_hits[:5] if subject)
    for text in emotional_sources:
        analysis = guardrails.analyze_message(text)
        if analysis.risk_level in {"medium", "high"}:
            emotional_flags.append(text)
    if emotional_flags:
        metrics.append(MirrorMetric("emotional_language_flags", len(emotional_flags)))
        for text in emotional_flags[:3]:
            examples.append(f"Emotional language flag: {text}")

    trade_config = (
        session.query(models.TradeConfig)
        .filter(models.TradeConfig.user_id == user_id)
        .first()
    )
    if trade_config:
        executions = (
            session.query(models.TradeExecution)
            .join(models.TradeProposal, models.TradeExecution.proposal_id == models.TradeProposal.id)
            .filter(
                models.TradeProposal.user_id == user_id,
                models.TradeExecution.placed_at.isnot(None),
                models.TradeExecution.placed_at >= start,
            )
            .all()
        )
        counts = defaultdict(int)
        for execution in executions:
            day = execution.placed_at.date()
            counts[day] += 1
        overtrade_days = [
            day for day, count in counts.items() if count >= max(1, int(trade_config.max_trades_per_day * 0.8))
        ]
        if overtrade_days:
            metrics.append(MirrorMetric("overtrading_tendencies", len(overtrade_days)))
            for day in sorted(overtrade_days)[:3]:
                examples.append(f"High trading day: {day} (paper)")

    metrics_map = {metric.label: metric.value for metric in metrics}
    summary_lines = [
        "# Weekly Reflection",
        "Here’s a neutral mirror of recent patterns. This is for awareness, not judgment.",
        "",
        "## Highlights",
        f"- Missed deadlines: {metrics_map.get('missed_deadlines', 0)}",
        f"- Rushed messages: {metrics_map.get('rushed_messages', 0)}",
        f"- Rejected drafts: {metrics_map.get('rejected_drafts', 0)}",
        f"- Emotional language flags: {metrics_map.get('emotional_language_flags', 0)}",
        f"- Overtrading tendencies (paper): {metrics_map.get('overtrading_tendencies', 0)}",
        "",
        "## Suggestions",
        "- If deadlines slipped, consider adding smaller checkpoints earlier in the week.",
        "- If messages felt rushed, try a short pause before sending or use a draft review step.",
        "- If drafts were rejected, clarify the desired tone before approving.",
        "- If trading was frequent, consider tighter rules or a cooldown window.",
    ]
    if examples:
        summary_lines.append("")
        summary_lines.append("## Examples")
        summary_lines.extend([f"- {example}" for example in examples[:5]])

    summary_md = "\n".join(summary_lines)
    return CognitiveMirrorReport(summary_md=summary_md, metrics=metrics, examples=examples[:5])
