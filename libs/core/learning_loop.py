from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from . import governance, models

_ACTION_MAP_PREFIX = "learning_action_map:"


def is_correction_phrase(text: str | None) -> bool:
    normalized = _normalize(text)
    if not normalized:
        return False
    triggers = ("nein", "falsch", "so nicht", "du meinst", "korrigier", "korrigiere")
    return any(token in normalized for token in triggers)


def create_learning_item(
    session: Session,
    user_id: int,
    item_type: str,
    context: dict[str, Any] | None,
    evidence: dict[str, Any] | None,
) -> models.LearningItem:
    item = models.LearningItem(
        user_id=user_id,
        type=models.LearningItemType(item_type),
        context_json=context or {},
        evidence_json=evidence or {},
        created_at=datetime.utcnow(),
    )
    session.add(item)
    session.flush()
    return item


def propose_adjustment_for_item(
    session: Session,
    user: models.User,
    item: models.LearningItem,
) -> models.LearningAdjustment:
    proposal = _build_proposal(item)
    adjustment = models.LearningAdjustment(
        user_id=user.id,
        learning_item_id=item.id,
        proposal_json=proposal,
        status=models.LearningAdjustmentStatus.PROPOSED,
        created_at=datetime.utcnow(),
    )
    session.add(adjustment)
    session.flush()
    return adjustment


def create_from_user_correction(
    session: Session,
    user: models.User,
    user_text: str,
    context: dict[str, Any] | None = None,
) -> models.LearningAdjustment | None:
    if not is_correction_phrase(user_text):
        return None
    item = create_learning_item(
        session,
        user.id,
        models.LearningItemType.USER_CORRECTION.value,
        context or {"message": user_text},
        {"message": user_text},
    )
    adjustment = propose_adjustment_for_item(session, user, item)
    _auto_apply_or_request_approval(session, user, adjustment)
    return adjustment


def create_from_failure(
    session: Session,
    user: models.User,
    action_spec: dict[str, Any],
    reason: str,
    evidence: dict[str, Any] | None = None,
    item_type: str = models.LearningItemType.EXECUTION_FAILURE.value,
) -> models.LearningAdjustment:
    item = create_learning_item(
        session,
        user.id,
        item_type,
        {"action_spec": action_spec, "reason": reason},
        evidence or {"reason": reason},
    )
    adjustment = propose_adjustment_for_item(session, user, item)
    _auto_apply_or_request_approval(session, user, adjustment)
    return adjustment


def apply_adjustment(
    session: Session,
    user: models.User,
    adjustment: models.LearningAdjustment,
    *,
    require_approval: bool = True,
) -> models.LearningAdjustment:
    proposal = adjustment.proposal_json or {}
    tier = int(proposal.get("tier", 2))
    if require_approval and tier >= 2:
        approved = _has_approved_adjustment(session, user.id, adjustment.id)
        if not approved:
            raise PermissionError("Adjustment requires approval")

    kind = str(proposal.get("kind") or "").strip().lower()
    rollback_ref: dict[str, Any] = {}

    if kind == "disambiguation_preference":
        query = str(proposal.get("query") or "").strip()
        chosen_ref = str(proposal.get("chosen_ref") or "").strip()
        signature = _query_signature(query)
        key = _resolve_pref_key(user.id, signature)
        row = session.query(models.Setting).filter(models.Setting.key == key).first()
        rollback_ref = {"kind": kind, "key": key, "before": row.value if row else None}
        value = json.dumps({"chosen_ref": chosen_ref}, separators=(",", ":"), ensure_ascii=True)
        if row:
            row.value = value
            session.add(row)
        else:
            session.add(models.Setting(key=key, value=value))

    elif kind == "policy_tweak":
        field = str(proposal.get("field") or "").strip()
        new_value = proposal.get("value")
        policy = session.query(models.NotificationPolicy).filter(models.NotificationPolicy.user_id == user.id).first()
        if not policy:
            policy = models.NotificationPolicy(user_id=user.id)
            session.add(policy)
            session.flush()
        before = getattr(policy, field, None)
        rollback_ref = {"kind": kind, "policy_id": policy.id, "field": field, "before": before}
        setattr(policy, field, new_value)
        session.add(policy)

    elif kind == "action_mapping_tweak":
        phrase = str(proposal.get("phrase") or "").strip()
        mapping = proposal.get("mapping") or {}
        key = _ACTION_MAP_PREFIX + _normalize(phrase)[:80]
        row = session.query(models.Setting).filter(models.Setting.key == key).first()
        rollback_ref = {"kind": kind, "key": key, "before": row.value if row else None}
        value = json.dumps(mapping, separators=(",", ":"), ensure_ascii=True)
        if row:
            row.value = value
            session.add(row)
        else:
            session.add(models.Setting(key=key, value=value))

    elif kind == "knowledge_correction":
        fact = str(proposal.get("fact") or "").strip()
        note = str(proposal.get("citation_note") or "user correction")
        mem = models.MemoryItem(
            user_id=user.id,
            type=models.MemoryType.SEMANTIC,
            content=f"Corrected fact: {fact}\nSource note: {note}",
            source="learning_correction",
            confidence=0.85,
            tags=["correction", "knowledge"],
        )
        session.add(mem)
        session.flush()
        rollback_ref = {"kind": kind, "memory_id": mem.id}

    else:
        raise ValueError("Unknown adjustment kind")

    adjustment.rollback_ref = rollback_ref
    adjustment.status = models.LearningAdjustmentStatus.APPLIED
    adjustment.applied_at = datetime.utcnow()
    session.add(adjustment)
    return adjustment


def rollback_adjustment(session: Session, adjustment: models.LearningAdjustment) -> models.LearningAdjustment:
    ref = adjustment.rollback_ref or {}
    kind = str(ref.get("kind") or "")

    if kind in {"disambiguation_preference", "action_mapping_tweak"}:
        key = str(ref.get("key") or "")
        row = session.query(models.Setting).filter(models.Setting.key == key).first()
        before = ref.get("before")
        if before is None:
            session.query(models.Setting).filter(models.Setting.key == key).delete()
        else:
            if row:
                row.value = str(before)
                session.add(row)
            else:
                session.add(models.Setting(key=key, value=str(before)))

    elif kind == "policy_tweak":
        policy_id = ref.get("policy_id")
        field = str(ref.get("field") or "")
        policy = session.get(models.NotificationPolicy, policy_id) if policy_id else None
        if policy and field:
            setattr(policy, field, ref.get("before"))
            session.add(policy)

    elif kind == "knowledge_correction":
        memory_id = ref.get("memory_id")
        if memory_id:
            session.query(models.MemoryItem).filter(models.MemoryItem.id == int(memory_id)).delete()

    adjustment.status = models.LearningAdjustmentStatus.ROLLED_BACK
    session.add(adjustment)
    return adjustment


def load_action_mapping_override(session: Session, text: str | None) -> dict[str, Any] | None:
    normalized = _normalize(text)
    if not normalized:
        return None
    key = _ACTION_MAP_PREFIX + normalized[:80]
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row or not row.value:
        return None
    try:
        payload = json.loads(row.value)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _auto_apply_or_request_approval(
    session: Session,
    user: models.User,
    adjustment: models.LearningAdjustment,
) -> None:
    tier = int((adjustment.proposal_json or {}).get("tier", 2))
    if tier <= 1:
        apply_adjustment(session, user, adjustment, require_approval=False)
        return
    approval = governance.request_action_intent(
        session,
        user.id,
        "learning_adjustment_apply",
        {"adjustment_id": adjustment.id, "tier": tier},
        summary_md=f"Learning adjustment approval: {adjustment.id}",
    )
    adjustment.status = models.LearningAdjustmentStatus.AWAITING_APPROVAL
    adjustment.rollback_ref = {"approval_id": approval.id}
    session.add(adjustment)


def _has_approved_adjustment(session: Session, user_id: int, adjustment_id: int) -> bool:
    request = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user_id,
            models.ApprovalRequest.action_type == "learning_adjustment_apply",
            models.ApprovalRequest.status == models.ApprovalStatus.APPROVED,
        )
        .order_by(models.ApprovalRequest.id.desc())
        .first()
    )
    if not request:
        return False
    payload = request.action_payload_json or {}
    try:
        return int(payload.get("adjustment_id")) == int(adjustment_id)
    except Exception:
        return False


def _build_proposal(item: models.LearningItem) -> dict[str, Any]:
    evidence = item.evidence_json or {}
    context = item.context_json or {}
    if item.type == models.LearningItemType.USER_CORRECTION:
        msg = str(evidence.get("message") or "")
        if "du meinst" in _normalize(msg):
            return {
                "kind": "knowledge_correction",
                "tier": 0,
                "fact": msg,
                "citation_note": "user_correction",
            }
        return {
            "kind": "action_mapping_tweak",
            "tier": 2,
            "phrase": msg,
            "mapping": {"domain": "profile", "action": "complete"},
        }

    reason = str(context.get("reason") or evidence.get("reason") or "")
    action_spec = context.get("action_spec") or {}
    if "needs_disambiguation" in reason or "verify_failed" in reason:
        query = str((action_spec.get("args") or {}).get("query") or context.get("query") or "")
        chosen = str((evidence.get("preferred_ref") or "file:1"))
        return {
            "kind": "disambiguation_preference",
            "tier": 1,
            "query": query,
            "chosen_ref": chosen,
        }
    return {
        "kind": "policy_tweak",
        "tier": 1,
        "field": "overload_cooldown_minutes",
        "value": 180,
    }


def _normalize(text: str | None) -> str:
    return " ".join(str(text or "").lower().split())


def _query_signature(query: str) -> str:
    normalized = re.sub(r"\s+", " ", (query or "").strip().lower())
    normalized = re.sub(r"[^a-z0-9._ \-:@/\\]", "", normalized)
    return normalized[:64]


def _resolve_pref_key(user_id: int, signature: str) -> str:
    safe_sig = signature[:40]
    return f"resolve_pref:{user_id}:{safe_sig}"
