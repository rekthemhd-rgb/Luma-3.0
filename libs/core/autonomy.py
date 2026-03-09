from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from . import approvals, governance, models


class AutonomyLevel(str, Enum):
    L0_OBSERVE = "L0"
    L1_PREPARE = "L1"
    L2_ACT_LOW_RISK = "L2"
    L3_COMMIT = "L3"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class SideEffect(str, Enum):
    LOCAL = "LOCAL"
    EXTERNAL = "EXTERNAL"
    MONEY = "MONEY"
    SECURITY = "SECURITY"


@dataclass(frozen=True)
class ActionContract:
    action_type: str
    side_effects: set[SideEffect]
    reversible: bool
    undo_strategy: str
    required_scopes: list[str]
    risk_score: float


@dataclass
class AutonomySettings:
    autonomy_level: AutonomyLevel
    allowed_low_risk_actions: list[str]
    quiet_hours: dict[str, Any]
    action_policies: dict[str, str]
    confidence_thresholds: dict[str, float]


@dataclass
class ActionDecision:
    allowed: bool
    requires_approval: bool
    risk: RiskLevel
    reason: str | None = None
    needs_clarification: bool = False
    clarification_question: str | None = None
    confidence_input: float | None = None
    confidence_effective: float | None = None
    confidence_bias: float = 0.0
    preference_bias: float = 0.0
    bias_breakdown: dict[str, float] | None = None


DEFAULT_AUTONOMY_LEVEL = AutonomyLevel.L1_PREPARE
DEFAULT_ALLOWED_LOW_RISK_ACTIONS: list[str] = []
DEFAULT_QUIET_HOURS = {"enabled": False, "start_hour": 22, "end_hour": 7}

SETTING_AUTONOMY_LEVEL = "autonomy_level"
SETTING_ALLOWED_LOW_RISK_ACTIONS = "allowed_low_risk_actions"
SETTING_QUIET_HOURS = "quiet_hours"
SETTING_ACTION_POLICIES = "autonomy_action_policies"
SETTING_CONFIDENCE_THRESHOLDS = "autonomy_confidence_thresholds"

ACTION_POLICY_INHERIT = "inherit"
ACTION_POLICY_AUTO_EXECUTE = "auto_execute"
ACTION_POLICY_ASK_FIRST = "ask_first"
ACTION_POLICY_DENY = "deny"
VALID_ACTION_POLICIES = {
    ACTION_POLICY_INHERIT,
    ACTION_POLICY_AUTO_EXECUTE,
    ACTION_POLICY_ASK_FIRST,
    ACTION_POLICY_DENY,
}
DEFAULT_ACTION_POLICIES = {"default": ACTION_POLICY_INHERIT}
DEFAULT_CONFIDENCE_THRESHOLDS = {"auto_execute_min": 0.8, "ask_first_min": 0.5}
MAX_LEARNED_CONFIDENCE_BIAS = 0.12
LEARNED_BIAS_HALF_LIFE_DAYS = 45.0


ACTION_CONTRACTS: dict[str, ActionContract] = {
    "check_system_health": ActionContract(
        action_type="check_system_health",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.1,
    ),
    "compile_briefing": ActionContract(
        action_type="compile_briefing",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.2,
    ),
    "open_calendar_event": ActionContract(
        action_type="open_calendar_event",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.1,
    ),
    "review_email_batch": ActionContract(
        action_type="review_email_batch",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.2,
    ),
    "review_trading_risk": ActionContract(
        action_type="review_trading_risk",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.3,
    ),
    "review_task_queue": ActionContract(
        action_type="review_task_queue",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.2,
    ),
    "review_world_risk": ActionContract(
        action_type="review_world_risk",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.3,
    ),
    "write_memory": ActionContract(
        action_type="write_memory",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="delete_memory_item",
        required_scopes=[],
        risk_score=0.2,
    ),
    "create_followup": ActionContract(
        action_type="create_followup",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="delete_followup",
        required_scopes=[],
        risk_score=0.2,
    ),
    "update_work_style": ActionContract(
        action_type="update_work_style",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="restore_work_style",
        required_scopes=[],
        risk_score=0.3,
    ),
    "update_contact_profile": ActionContract(
        action_type="update_contact_profile",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="restore_contact_profile",
        required_scopes=[],
        risk_score=0.3,
    ),
    "summarize_health": ActionContract(
        action_type="summarize_health",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.2,
    ),
    "vision_answer": ActionContract(
        action_type="vision_answer",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.2,
    ),
    "activate_scene": ActionContract(
        action_type="activate_scene",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["devices:write"],
        risk_score=0.8,
    ),
    "send_briefing": ActionContract(
        action_type="send_briefing",
        side_effects={SideEffect.EXTERNAL},
        reversible=False,
        undo_strategy="none",
        required_scopes=["notifications:write"],
        risk_score=0.9,
    ),
    "send_email": ActionContract(
        action_type="send_email",
        side_effects={SideEffect.EXTERNAL},
        reversible=False,
        undo_strategy="none",
        required_scopes=["email:write"],
        risk_score=0.9,
    ),
    "schedule_event": ActionContract(
        action_type="schedule_event",
        side_effects={SideEffect.EXTERNAL},
        reversible=False,
        undo_strategy="none",
        required_scopes=["calendar:write"],
        risk_score=0.8,
    ),
    "update_event": ActionContract(
        action_type="update_event",
        side_effects={SideEffect.EXTERNAL},
        reversible=False,
        undo_strategy="none",
        required_scopes=["calendar:write"],
        risk_score=0.8,
    ),
    "execute_trade": ActionContract(
        action_type="execute_trade",
        side_effects={SideEffect.MONEY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["trading:write"],
        risk_score=1.0,
    ),
    "forget_memory": ActionContract(
        action_type="forget_memory",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=[],
        risk_score=0.9,
    ),
    "firetv_command": ActionContract(
        action_type="firetv_command",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["devices:write"],
        risk_score=0.9,
    ),
    "smarthome_action": ActionContract(
        action_type="smarthome_action",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["devices:write"],
        risk_score=0.9,
    ),
    "pc_control_action": ActionContract(
        action_type="pc_control_action",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=["devices:write"],
        risk_score=0.35,
    ),
    "pc_control_plan": ActionContract(
        action_type="pc_control_plan",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=["devices:write"],
        risk_score=0.45,
    ),
    "vision_snapshot": ActionContract(
        action_type="vision_snapshot",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["vision:write"],
        risk_score=0.8,
    ),
    "backup_run": ActionContract(
        action_type="backup_run",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=["backup:write"],
        risk_score=0.3,
    ),
    "update_tone_profile": ActionContract(
        action_type="update_tone_profile",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=["profile:write"],
        risk_score=0.3,
    ),
    "apply_user_model": ActionContract(
        action_type="apply_user_model",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=["profile:write"],
        risk_score=0.3,
    ),
    "persist_person_label": ActionContract(
        action_type="persist_person_label",
        side_effects={SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=["vision:write"],
        risk_score=0.3,
    ),
    "devmode_apply_patch": ActionContract(
        action_type="devmode_apply_patch",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["dev:write"],
        risk_score=1.0,
    ),
    "devops_apply_patch_safe": ActionContract(
        action_type="devops_apply_patch_safe",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["dev:write"],
        risk_score=1.0,
    ),
    "self_update_deploy": ActionContract(
        action_type="self_update_deploy",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["deploy:write"],
        risk_score=1.0,
    ),
    "self_update_rollback": ActionContract(
        action_type="self_update_rollback",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["deploy:write"],
        risk_score=1.0,
    ),
    "deploy": ActionContract(
        action_type="deploy",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["deploy:write"],
        risk_score=1.0,
    ),
    "rollback": ActionContract(
        action_type="rollback",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["deploy:write"],
        risk_score=1.0,
    ),
    "delete_data": ActionContract(
        action_type="delete_data",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["data:write"],
        risk_score=0.9,
    ),
    "device_control": ActionContract(
        action_type="device_control",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["devices:write"],
        risk_score=0.9,
    ),
    "deployment": ActionContract(
        action_type="deployment",
        side_effects={SideEffect.SECURITY},
        reversible=False,
        undo_strategy="none",
        required_scopes=["deploy:write"],
        risk_score=1.0,
    ),
}


def get_action_contract(action_type: str) -> ActionContract:
    if not action_type:
        return _default_contract("unknown")
    normalized = action_type.strip().lower()
    return ACTION_CONTRACTS.get(normalized, _default_contract(normalized))


def _default_contract(action_type: str) -> ActionContract:
    return ActionContract(
        action_type=action_type,
        side_effects={SideEffect.EXTERNAL},
        reversible=False,
        undo_strategy="none",
        required_scopes=[],
        risk_score=1.0,
    )


def classify_risk(contract: ActionContract, requires_confirmation: bool = False) -> RiskLevel:
    if requires_confirmation:
        return RiskLevel.HIGH
    if not contract.reversible:
        return RiskLevel.HIGH
    if SideEffect.MONEY in contract.side_effects:
        return RiskLevel.HIGH
    if SideEffect.SECURITY in contract.side_effects:
        return RiskLevel.HIGH
    if SideEffect.EXTERNAL in contract.side_effects:
        return RiskLevel.HIGH
    if contract.risk_score >= 0.7:
        return RiskLevel.HIGH
    if contract.risk_score >= 0.4:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def decide_action(
    contract: ActionContract,
    autonomy_level: AutonomyLevel,
    allowlist: list[str],
    action_policy: str = ACTION_POLICY_INHERIT,
    requires_confirmation: bool = False,
) -> ActionDecision:
    risk = classify_risk(contract, requires_confirmation=requires_confirmation)
    if action_policy == ACTION_POLICY_DENY:
        return ActionDecision(allowed=False, requires_approval=False, risk=risk, reason="Action denied by policy")
    if action_policy == ACTION_POLICY_ASK_FIRST:
        return ActionDecision(allowed=False, requires_approval=True, risk=risk, reason="Policy requires approval")
    if risk == RiskLevel.HIGH:
        return ActionDecision(allowed=False, requires_approval=True, risk=risk, reason="High risk action")

    if autonomy_level in {AutonomyLevel.L0_OBSERVE, AutonomyLevel.L1_PREPARE}:
        return ActionDecision(
            allowed=False,
            requires_approval=True,
            risk=risk,
            reason="Autonomy level does not permit execution",
        )

    if action_policy == ACTION_POLICY_AUTO_EXECUTE:
        if contract.undo_strategy == "none":
            return ActionDecision(
                allowed=False,
                requires_approval=True,
                risk=risk,
                reason="Policy requests auto execution but action has no undo",
            )
        return ActionDecision(allowed=True, requires_approval=False, risk=risk)

    if risk == RiskLevel.LOW and contract.action_type in allowlist:
        if contract.undo_strategy == "none":
            return ActionDecision(
                allowed=False,
                requires_approval=True,
                risk=risk,
                reason="Low-risk action missing undo strategy",
            )
        return ActionDecision(allowed=True, requires_approval=False, risk=risk)

    return ActionDecision(
        allowed=False,
        requires_approval=True,
        risk=risk,
        reason="Action not allowlisted for low-risk execution",
    )


def get_autonomy_settings(session) -> AutonomySettings:
    autonomy_level = _get_setting(session, SETTING_AUTONOMY_LEVEL, DEFAULT_AUTONOMY_LEVEL.value)
    allowed_actions = _get_setting(session, SETTING_ALLOWED_LOW_RISK_ACTIONS, None)
    quiet_hours = _get_setting(session, SETTING_QUIET_HOURS, None)
    action_policies = _get_setting(session, SETTING_ACTION_POLICIES, None)
    confidence_thresholds = _get_setting(session, SETTING_CONFIDENCE_THRESHOLDS, None)
    return AutonomySettings(
        autonomy_level=_parse_autonomy_level(autonomy_level),
        allowed_low_risk_actions=_parse_json_list(allowed_actions, DEFAULT_ALLOWED_LOW_RISK_ACTIONS),
        quiet_hours=_parse_json_dict(quiet_hours, DEFAULT_QUIET_HOURS),
        action_policies=_parse_action_policies(action_policies),
        confidence_thresholds=_parse_confidence_thresholds(confidence_thresholds),
    )


def update_autonomy_settings(session, updates: dict[str, Any]) -> AutonomySettings:
    if "autonomy_level" in updates and updates["autonomy_level"] is not None:
        level = _parse_autonomy_level(str(updates["autonomy_level"]))
        _set_setting(session, SETTING_AUTONOMY_LEVEL, level.value)
    if "allowed_low_risk_actions" in updates and updates["allowed_low_risk_actions"] is not None:
        _set_setting(
            session,
            SETTING_ALLOWED_LOW_RISK_ACTIONS,
            json.dumps(list(updates["allowed_low_risk_actions"])),
        )
    if "quiet_hours" in updates and updates["quiet_hours"] is not None:
        _set_setting(session, SETTING_QUIET_HOURS, json.dumps(dict(updates["quiet_hours"])))
    if "action_policies" in updates and updates["action_policies"] is not None:
        _set_setting(session, SETTING_ACTION_POLICIES, json.dumps(_normalize_action_policies(updates["action_policies"])))
    if "confidence_thresholds" in updates and updates["confidence_thresholds"] is not None:
        _set_setting(
            session,
            SETTING_CONFIDENCE_THRESHOLDS,
            json.dumps(_normalize_confidence_thresholds(updates["confidence_thresholds"])),
        )
    return get_autonomy_settings(session)


def record_low_risk_action(
    session,
    user_id: int,
    action_type: str,
    action_payload: dict[str, Any],
    undo_strategy: str,
    undo_payload: dict[str, Any] | None = None,
    source: str | None = None,
) -> models.UndoLog:
    undo_payload = undo_payload or {}
    record = models.UndoLog(
        user_id=user_id,
        action_type=action_type,
        action_payload_json=action_payload,
        undo_strategy=undo_strategy,
        undo_payload_json=undo_payload,
        status=models.UndoStatus.PENDING,
        created_at=datetime.utcnow(),
        executed_at=datetime.utcnow(),
    )
    session.add(record)
    session.add(
        models.AuditLog(
            actor_id=user_id,
            action=f"autonomy_l2_action:{action_type}",
            path=source or "autonomy",
            method="AUTONOMY",
        )
    )
    return record


def undo_last_action(session, user_id: int) -> models.UndoLog | None:
    record = (
        session.query(models.UndoLog)
        .filter(models.UndoLog.user_id == user_id, models.UndoLog.status == models.UndoStatus.PENDING)
        .order_by(models.UndoLog.created_at.desc())
        .first()
    )
    if not record:
        return None
    ok, reason = _apply_undo_strategy(session, record)
    if ok:
        record.status = models.UndoStatus.UNDONE
        record.undone_at = datetime.utcnow()
        session.add(
            models.AuditLog(
                actor_id=user_id,
                action=f"undo_applied:{record.action_type}",
                path="autonomy.undo",
                method="UNDO",
            )
        )
    else:
        record.status = models.UndoStatus.FAILED
        record.failure_reason = reason or "undo_failed"
        session.add(
            models.AuditLog(
                actor_id=user_id,
                action=f"undo_failed:{record.action_type}",
                path="autonomy.undo",
                method="UNDO",
            )
        )
    session.add(record)
    return record


def _apply_undo_strategy(session, record: models.UndoLog) -> tuple[bool, str | None]:
    if record.undo_strategy == "noop":
        return True, None
    payload = record.undo_payload_json or {}
    if record.undo_strategy == "delete_followup":
        follow_up_id = payload.get("follow_up_id")
        if follow_up_id:
            session.query(models.FollowUp).filter(models.FollowUp.id == follow_up_id).delete()
        return True, None
    if record.undo_strategy == "delete_memory_item":
        memory_id = payload.get("memory_id")
        if memory_id:
            session.query(models.MemoryItem).filter(models.MemoryItem.id == memory_id).delete()
        return True, None
    if record.undo_strategy == "restore_work_style":
        profile_id = payload.get("profile_id")
        created = bool(payload.get("created"))
        if not profile_id:
            return False, "Missing profile_id"
        profile = session.get(models.WorkStyleProfile, profile_id)
        if created:
            if profile:
                session.delete(profile)
            return True, None
        before = payload.get("before") or {}
        if not profile:
            return False, "Profile not found"
        for key, value in before.items():
            setattr(profile, key, value)
        session.add(profile)
        return True, None
    if record.undo_strategy == "restore_contact_profile":
        contact_id = payload.get("contact_id")
        created = bool(payload.get("created"))
        if not contact_id:
            return False, "Missing contact_id"
        contact = session.get(models.Contact, contact_id)
        if created:
            if contact:
                session.query(models.Relationship).filter(models.Relationship.contact_id == contact.id).delete()
                session.delete(contact)
            return True, None
        if not contact:
            return False, "Contact not found"
        before = payload.get("before") or {}
        contact.relationship_type = before.get("relationship_type", contact.relationship_type)
        contact.tone_profile_id = before.get("tone_profile_id", contact.tone_profile_id)
        session.add(contact)
        relationship_id = before.get("relationship_id")
        relationship_style = before.get("communication_style")
        if relationship_id and relationship_style:
            relationship = session.get(models.Relationship, relationship_id)
            if relationship:
                relationship.communication_style = models.CommunicationStyle(relationship_style)
                session.add(relationship)
        return True, None
    return False, f"Unsupported undo strategy: {record.undo_strategy}"


def check_or_request_approval(
    session,
    user_id: int,
    action_type: str,
    payload: dict[str, Any],
    summary_md: str,
    confidence: float | None = None,
    requires_confirmation: bool = False,
    task_id: int | None = None,
    step_index: int | None = None,
) -> tuple[ActionDecision, models.ApprovalRequest | None]:
    decision = evaluate_action(
        session,
        action_type=action_type,
        payload=payload,
        confidence=confidence,
        requires_confirmation=requires_confirmation,
        user_id=user_id,
    )
    if not decision.allowed and not decision.requires_approval:
        return decision, None
    if decision.requires_approval:
        approval = governance.request_action_intent(
            session,
            user_id,
            action_type,
            payload,
            summary_md=summary_md,
            task_id=task_id,
            step_index=step_index,
        )
        session.add(
            models.AuditLog(
                actor_id=user_id,
                action=f"approval_request:{action_type}:{approvals.redact_payload(payload)}",
                path="autonomy",
                method="APPROVAL",
            )
        )
        return decision, approval
    return decision, None


def evaluate_action(
    session,
    *,
    action_type: str,
    payload: dict[str, Any] | None = None,
    confidence: float | None = None,
    requires_confirmation: bool = False,
    user_id: int | None = None,
) -> ActionDecision:
    payload = payload or {}
    settings = get_autonomy_settings(session)
    contract = get_action_contract(action_type)
    action_policy = _resolve_action_policy(settings.action_policies, contract.action_type)
    decision = decide_action(
        contract,
        settings.autonomy_level,
        settings.allowed_low_risk_actions,
        action_policy=action_policy,
        requires_confirmation=requires_confirmation,
    )
    thresholds = settings.confidence_thresholds or DEFAULT_CONFIDENCE_THRESHOLDS
    auto_execute_min = float(thresholds.get("auto_execute_min", DEFAULT_CONFIDENCE_THRESHOLDS["auto_execute_min"]))
    ask_first_min = float(thresholds.get("ask_first_min", DEFAULT_CONFIDENCE_THRESHOLDS["ask_first_min"]))

    if confidence is None:
        return decision
    confidence_input = max(0.0, min(1.0, float(confidence)))
    learned_bias = _learned_confidence_bias(session, user_id, contract.action_type)
    preference_bias, bias_breakdown = _preference_confidence_bias(
        session,
        user_id=user_id,
        action_type=contract.action_type,
        payload=payload,
    )
    confidence_bias = learned_bias + preference_bias
    confidence_effective = max(0.0, min(1.0, confidence_input + confidence_bias))

    if decision.allowed and confidence_effective < auto_execute_min:
        return ActionDecision(
            allowed=False,
            requires_approval=True,
            risk=decision.risk,
            reason=f"Low confidence ({confidence_effective:.2f})",
            needs_clarification=confidence_effective < ask_first_min,
            clarification_question=_build_clarification_question(contract.action_type, payload),
            confidence_input=confidence_input,
            confidence_effective=confidence_effective,
            confidence_bias=confidence_bias,
            preference_bias=preference_bias,
            bias_breakdown=bias_breakdown,
        )

    if confidence_effective < ask_first_min:
        return ActionDecision(
            allowed=decision.allowed,
            requires_approval=True,
            risk=decision.risk,
            reason=f"Very low confidence ({confidence_effective:.2f})",
            needs_clarification=True,
            clarification_question=_build_clarification_question(contract.action_type, payload),
            confidence_input=confidence_input,
            confidence_effective=confidence_effective,
            confidence_bias=confidence_bias,
            preference_bias=preference_bias,
            bias_breakdown=bias_breakdown,
        )
    decision.confidence_input = confidence_input
    decision.confidence_effective = confidence_effective
    decision.confidence_bias = confidence_bias
    decision.preference_bias = preference_bias
    decision.bias_breakdown = bias_breakdown
    return decision


def ensure_approved_or_request(
    session,
    user_id: int,
    action_type: str,
    payload: dict[str, Any],
    summary_md: str,
) -> models.ApprovalRequest | None:
    try:
        governance.require_approved_action_intent(session, user_id, action_type, payload)
        return None
    except PermissionError:
        approval = governance.request_action_intent(session, user_id, action_type, payload, summary_md=summary_md)
        session.add(
            models.AuditLog(
                actor_id=user_id,
                action=f"approval_request:{action_type}:{approvals.redact_payload(payload)}",
                path="autonomy",
                method="APPROVAL",
            )
        )
        return approval


def should_reduce_interrupts(settings: AutonomySettings, now: datetime) -> bool:
    quiet = settings.quiet_hours or {}
    if not quiet.get("enabled"):
        return False
    start = int(quiet.get("start_hour", 22))
    end = int(quiet.get("end_hour", 7))
    if start == end:
        return True
    if start < end:
        return start <= now.hour < end
    return now.hour >= start or now.hour < end


def _get_setting(session, key: str, default: str | None) -> str | None:
    record = session.query(models.Setting).filter(models.Setting.key == key).first()
    return record.value if record else default


def _set_setting(session, key: str, value: str) -> None:
    record = session.query(models.Setting).filter(models.Setting.key == key).first()
    if record:
        record.value = value
        session.add(record)
        return
    session.add(models.Setting(key=key, value=value))


def _parse_autonomy_level(value: str | None) -> AutonomyLevel:
    if not value:
        return DEFAULT_AUTONOMY_LEVEL
    normalized = value.strip().upper()
    for level in AutonomyLevel:
        if level.value == normalized:
            return level
    return DEFAULT_AUTONOMY_LEVEL


def _parse_json_list(value: str | None, fallback: list[str]) -> list[str]:
    if not value:
        return list(fallback)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return list(fallback)
    if isinstance(parsed, list):
        return [str(item) for item in parsed]
    return list(fallback)


def _parse_json_dict(value: str | None, fallback: dict[str, Any]) -> dict[str, Any]:
    if not value:
        return dict(fallback)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return dict(fallback)
    if isinstance(parsed, dict):
        return parsed
    return dict(fallback)


def _parse_action_policies(value: str | None) -> dict[str, str]:
    if not value:
        return dict(DEFAULT_ACTION_POLICIES)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return dict(DEFAULT_ACTION_POLICIES)
    return _normalize_action_policies(parsed)


def _normalize_action_policies(raw: Any) -> dict[str, str]:
    policies = dict(DEFAULT_ACTION_POLICIES)
    if not isinstance(raw, dict):
        return policies
    for key, value in raw.items():
        normalized_key = str(key).strip().lower()
        if not normalized_key:
            continue
        normalized_value = str(value).strip().lower()
        if normalized_value not in VALID_ACTION_POLICIES:
            continue
        policies[normalized_key] = normalized_value
    return policies


def _resolve_action_policy(policies: dict[str, str], action_type: str) -> str:
    normalized_action = (action_type or "").strip().lower()
    if normalized_action and normalized_action in policies:
        return policies[normalized_action]
    return policies.get("default", ACTION_POLICY_INHERIT)


def _parse_confidence_thresholds(value: str | None) -> dict[str, float]:
    if not value:
        return dict(DEFAULT_CONFIDENCE_THRESHOLDS)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return dict(DEFAULT_CONFIDENCE_THRESHOLDS)
    return _normalize_confidence_thresholds(parsed)


def _normalize_confidence_thresholds(raw: Any) -> dict[str, float]:
    normalized = dict(DEFAULT_CONFIDENCE_THRESHOLDS)
    if not isinstance(raw, dict):
        return normalized
    for key in ("auto_execute_min", "ask_first_min"):
        if key not in raw:
            continue
        try:
            value = float(raw[key])
        except (TypeError, ValueError):
            continue
        normalized[key] = max(0.0, min(1.0, value))
    if normalized["ask_first_min"] > normalized["auto_execute_min"]:
        normalized["ask_first_min"] = normalized["auto_execute_min"]
    return normalized


def _build_clarification_question(action_type: str, payload: dict[str, Any]) -> str:
    action_label = (action_type or "diese Aktion").replace("_", " ").strip()
    key_hint = next((str(k) for k in payload.keys() if str(k).strip()), None)
    if key_hint:
        return f"Meinst du mit '{action_label}' konkret den Schritt mit '{key_hint}'?"
    return f"Soll ich '{action_label}' jetzt ausfuehren oder erst genauer nachfragen?"


def _learned_confidence_bias(session, user_id: int | None, action_type: str) -> float:
    if not user_id:
        return 0.0
    model = (
        session.query(models.UserBehaviorModel)
        .filter(models.UserBehaviorModel.user_id == user_id)
        .first()
    )
    if not model:
        return 0.0
    norms = model.response_time_norms_json or {}
    bucket = norms.get(action_type) if isinstance(norms, dict) else None
    if not isinstance(bucket, dict):
        return 0.0
    approved = max(0, int(bucket.get("approved", 0)))
    rejected = max(0, int(bucket.get("rejected", 0)))
    total = approved + rejected
    if total <= 0:
        return 0.0
    score = (approved - rejected) / float(total)
    decay = _feedback_recency_decay(bucket.get("last_feedback_at"))
    raw_bias = score * MAX_LEARNED_CONFIDENCE_BIAS * decay
    return max(-MAX_LEARNED_CONFIDENCE_BIAS, min(MAX_LEARNED_CONFIDENCE_BIAS, raw_bias))


def _feedback_recency_decay(value: Any) -> float:
    if not value:
        return 1.0
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1]
    try:
        ts = datetime.fromisoformat(text)
    except ValueError:
        return 1.0
    age_days = max(0.0, (datetime.utcnow() - ts).total_seconds() / 86400.0)
    if age_days <= 0:
        return 1.0
    half_lives = age_days / LEARNED_BIAS_HALF_LIFE_DAYS
    return max(0.1, 0.5 ** half_lives)


def _preference_confidence_bias(
    session,
    *,
    user_id: int | None,
    action_type: str,
    payload: dict[str, Any],
) -> tuple[float, dict[str, float]]:
    if not user_id:
        return 0.0, {}

    breakdown: dict[str, float] = {}
    decision_style = _load_profile_setting(session, user_id, "decision_style_json")
    risk_profile = _load_profile_setting(session, user_id, "risk_profile_json")
    productivity = _load_profile_setting(session, user_id, "productivity_pattern_json")
    communication = _load_profile_setting(session, user_id, "preferred_communication_style_json")

    if isinstance(decision_style, dict):
        speed_pref = str(decision_style.get("speed_vs_precision") or "").strip().lower()
        if speed_pref in {"precise", "praezise", "precision"}:
            breakdown["decision_style"] = breakdown.get("decision_style", 0.0) - 0.04
        elif speed_pref in {"fast", "quick", "schnell"}:
            breakdown["decision_style"] = breakdown.get("decision_style", 0.0) + 0.03

    if isinstance(risk_profile, dict):
        risk_pref = str(risk_profile.get("financial_risk") or "").strip().lower()
        risky_actions = {"execute_trade", "deploy", "self_update_deploy", "delete_data", "device_control"}
        if action_type in risky_actions:
            if risk_pref in {"low", "niedrig", "conservative"}:
                breakdown["risk_profile"] = breakdown.get("risk_profile", 0.0) - 0.08
            elif risk_pref in {"high", "hoch", "aggressive"}:
                breakdown["risk_profile"] = breakdown.get("risk_profile", 0.0) + 0.05

    if isinstance(productivity, dict):
        sharpest = str(productivity.get("sharpest_time") or "").strip().lower()
        hour = _resolve_hour(payload)
        if sharpest == "morning" and not (6 <= hour <= 11):
            breakdown["time_window"] = breakdown.get("time_window", 0.0) - 0.03
        elif sharpest == "evening" and not (17 <= hour <= 23):
            breakdown["time_window"] = breakdown.get("time_window", 0.0) - 0.03

    if isinstance(communication, dict):
        requires_confirm = bool(communication.get("require_confirmation_external"))
        if requires_confirm and action_type in {"send_email", "send_briefing", "schedule_event", "update_event"}:
            breakdown["communication_form"] = breakdown.get("communication_form", 0.0) - 0.08

    total = sum(breakdown.values())
    total = max(-0.2, min(0.2, total))
    return total, breakdown


def _load_profile_setting(session, user_id: int, suffix: str) -> Any:
    key = f"profile:{user_id}:{suffix}"
    raw = _get_setting(session, key, None)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _resolve_hour(payload: dict[str, Any]) -> int:
    raw = payload.get("current_hour")
    try:
        hour = int(raw)
    except (TypeError, ValueError):
        return int(datetime.utcnow().hour)
    return max(0, min(23, hour))
