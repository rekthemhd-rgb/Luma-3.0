from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import autonomy, cognitive_loop, context_fusion, governance, intent_action_engine, learning_loop, local_llm, memory_loop, models, personal_profile, proactive_attention, research, style, weather
from libs.core.world import WorldStateAggregator
from libs.core.calendar_tools import CalendarTool
from libs.core.intent import match_intent
from libs.core.planner import plan_goal
from libs.core.schemas import FireTvCommandRequest, TaskRead
from libs.core.smalltalk import build_context, count_critical_tasks, evaluate_social_context, generate_smalltalk
from libs.core.workstyle import apply_updates, get_or_create_work_style, to_constraints

from ..celery_app import celery_app
from ..contact_intelligence import upsert_contact_from_name
from ..deps import enforce_kill_switch, get_current_user, get_db, require_device_scopes
from ..event_bus import event_bus
from libs.core.cognitive_mirror import generate_weekly_report
from ..firetv_control import execute_firetv_command
from ..followup_intelligence import create_follow_up
from ..pc_control import check_pc_control_agent_health, execute_pc_control_action
from ..pc_control_fallback import (
    get_pc_control_fallback_snapshot,
    is_pc_control_fallback_active,
    record_pc_control_execution_result,
)
from ..runtime_overrides import runtime_bool, runtime_float, runtime_int
from ..scheduling import handle_scheduling_intent
from .calendar import get_calendar_client_for_user, get_calendar_client_optional
from .hud import create_hud_card

router = APIRouter(prefix="/assistant-command", tags=["assistant-command"])
device_router = APIRouter(prefix="/assistant-device", tags=["assistant-command"])

BANNED_KEYWORDS = {"password", "secret", "api_key", "token", "private_key"}
CONFIDENCE_THRESHOLD = 0.6
STRUCTURED_INTENT_CONFIDENCE_THRESHOLD = 0.6
PENDING_ACTION_PREFIX = "assistant_pending_action:"
PROFILE_FOLLOWUP_PREFIX = "assistant_profile_followup:"
PROFILE_ONBOARDING_PENDING_PREFIX = "assistant_profile_onboarding_pending:"
PROFILE_BOOTSTRAP_PREFIX = "assistant_profile_bootstrap:"
PROFILE_FOLLOWUP_COOLDOWN_SECONDS = 0
PC_IMPLICIT_AUTO_LOW_RISK_ACTIONS = {"open_url", "wait"}
OPERATIONAL_AWARENESS_PREFIX = "assistant_operational_awareness:"
ACTIVE_MISSION_PREFIX = "assistant_active_mission:"


@router.post("", response_model=TaskRead)
def assistant_command(
    payload: dict,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: CalendarTool | None = Depends(get_calendar_client_optional),
    __: None = Depends(enforce_kill_switch),
):
    task = _run_assistant_command(payload, session, user, tool)
    return task


@device_router.post("/command", response_model=TaskRead)
def assistant_command_device(
    payload: dict,
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("voice:write")),
    __: None = Depends(enforce_kill_switch),
):
    user = _resolve_device_user(session, device_token)
    tool = None
    try:
        tool = get_calendar_client_for_user(session, user)
    except HTTPException:
        tool = None
    task = _run_assistant_command(payload, session, user, tool)
    return task


def _run_assistant_command(
    payload: dict,
    session: Session,
    user: models.User,
    tool: CalendarTool | None = None,
) -> models.Task:
    text = payload.get("text")
    run_sync = bool(payload.get("sync"))
    if not text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing text")
    language_code = payload.get("language") or payload.get("response_language")

    base_context = context_fusion.load_session_context(session, user.id, payload)
    context_fusion.mark_user_message(session, user.id, payload, base_context)
    memory_loop.store_turn(session, user.id, "user", text, "assistant_command")
    memory_loop.maybe_store_personal_fact(session, user.id, text)
    memory_loop.maybe_prompt_stale_memory(session, user.id)
    _refresh_operational_awareness(session, user, language_code=language_code)
    _maybe_start_action_mission(session, user.id, text)
    if learning_loop.is_correction_phrase(text):
        learning_loop.create_from_user_correction(
            session,
            user,
            text,
            context={"last_action_spec": base_context.last_action_spec, "recent_queries": base_context.recent_queries},
        )

    correction_memory = memory_loop.consume_pending_correction(session, user.id, text)
    if correction_memory:
        response_text = "Okay. Ich merke mir das."
        task = models.Task(
            name="assistant_command",
            description="Learning update",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=f"# Summary\n{response_text}\n\n# Actions\n- learn\n\n# Results\n- Memory stored\n\n# Recommendations\nNone",
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
        session.add(run)
        memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        return task

    if _is_self_knowledge_query(text):
        language_code = payload.get("language") or payload.get("response_language")
        response_text = _build_self_knowledge_response(session, user, language_code)
        task = models.Task(
            name="assistant_command",
            description="Self knowledge summary",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=(
                f"# Summary\n{response_text}\n\n# Actions\n- profile_summary\n\n# Results\n- Responded\n\n# Recommendations\nNone"
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
        session.add(run)
        memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        return task

    _maybe_bootstrap_profile_from_history_once(session, user.id)
    force_profile_onboarding = _is_profile_onboarding_pending(session, user.id)
    if (
        force_profile_onboarding
        and _should_prioritize_action_over_profile(text)
        and _looks_like_operational_followup(text)
    ):
        force_profile_onboarding = False
    prefetched_intent = match_intent(text)
    skip_onboarding_for_implicit_action = bool(
        prefetched_intent and prefetched_intent.implicit_pattern and not force_profile_onboarding
    )
    onboarding_answer_response = None
    if not skip_onboarding_for_implicit_action:
        onboarding_answer_response = _try_consume_profile_onboarding_answer(
            session,
            user,
            text,
            language_code,
            force=force_profile_onboarding,
        )
    if onboarding_answer_response:
        _clear_profile_onboarding_pending(session, user.id)
        task = models.Task(
            name="assistant_command",
            description="Profile onboarding answer",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=(
                f"# Summary\n{onboarding_answer_response}\n\n# Actions\n- profile_onboarding_answer\n\n# Results\n"
                "- Stored answer and continued onboarding\n\n# Recommendations\nAnswer briefly."
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
        session.add(run)
        memory_loop.store_turn(session, user.id, "assistant", onboarding_answer_response, "assistant_command")
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=55,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        return task

    if _is_profile_completion_request(text):
        _mark_profile_onboarding_pending(session, user.id)
        response_text = _build_profile_completion_response(session, user, language_code)
        task = models.Task(
            name="assistant_command",
            description="Profile completion prompt",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=(
                f"# Summary\n{response_text}\n\n# Actions\n- profile_followup\n\n# Results\n- Prompted for profile completion\n\n# Recommendations\nAnswer briefly."
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
        session.add(run)
        memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=55,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        return task

    pending_truth = _load_pending_truth_gate_request(session, user.id, "cognitive_mirror")
    if pending_truth:
        normalized = _normalize_user_text(text)
        if _is_truth_consent_importance(normalized):
            preference = _get_or_create_truth_preference(session, user.id, "cognitive_mirror")
            preference.mode = models.TruthConsentMode.ASK_IF_SEVERE
            preference.updated_at = datetime.utcnow()
            pending_truth.status = models.TruthGateStatus.DECLINED
            pending_truth.resolved_at = datetime.utcnow()
            session.add(preference)
            session.add(pending_truth)
            response_text = "Okay. I will only ask for direct truth when it is important."
            return _assistant_response_task(session, user, text, response_text, action="truth_preference")
        if _is_truth_consent_yes(normalized):
            pending_truth.status = models.TruthGateStatus.APPROVED
            pending_truth.resolved_at = datetime.utcnow()
            session.add(pending_truth)
            report_md = str((pending_truth.payload_json or {}).get("report_md") or "").strip()
            summary_text = _extract_weekly_reflection_summary(report_md)
            task = models.Task(
                name="assistant_command",
                description="Weekly reflection",
                goal_type="assistant_command",
                goal_payload={"text": text},
                report_md=f"# Summary\n{summary_text}\n\n# Details\n{report_md}",
                confirmed=True,
            )
            session.add(task)
            session.flush()
            run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
            session.add(run)
            return task
        if _is_truth_consent_no(normalized):
            pending_truth.status = models.TruthGateStatus.DECLINED
            pending_truth.resolved_at = datetime.utcnow()
            session.add(pending_truth)
            response_text = "Understood. I will keep it gentle for now."
            return _assistant_response_task(session, user, text, response_text, action="truth_declined")

    if _looks_like_ambiguous_choice(text) and _looks_like_action_request(text):
        task = models.Task(
            name="assistant_command",
            description="Needs clarification",
            goal_type="assistant_command",
            goal_payload={"text": text, "reason": "ambiguous_choice"},
            report_md=(
                "# Summary\nClarification required\n\n# Actions\n- None\n\n# Results\n"
                "- Ambiguous request\n\n# Recommendations\nPlease clarify the request."
            ),
            confirmed=False,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
        session.add(run)
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "needs_human"},
            priority=60,
        )
        event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human"})
        return task

    if _is_system_readiness_query(text):
        summary_text, report_md, missing_keys = _build_system_readiness_report(session, user, language_code)
        self_heal_note = _maybe_trigger_pc_self_heal_for_missing(session, user, text, missing_keys)
        if self_heal_note:
            report_md = f"{report_md}\n\n# Self-heal\n{self_heal_note}"
            summary_text = f"{summary_text} {self_heal_note}"
        task = models.Task(
            name="assistant_command",
            description="System readiness check",
            goal_type="assistant_command",
            goal_payload={"text": text, "intent": "system_health_check"},
            report_md=report_md,
            confirmed=True,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
        _mission_update_for_task(session, user.id, task, status="done")
        memory_loop.store_turn(session, user.id, "assistant", summary_text, "assistant_command")
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        return task

    if _is_proactive_loop_query(text):
        language_code = payload.get("language") or payload.get("response_language")
        summary_text, report_md = _run_proactive_attention_loop(session, user, language_code)
        task = models.Task(
            name="assistant_command",
            description="Proactive loop run",
            goal_type="assistant_command",
            goal_payload={"text": text, "intent": "proactive_loop"},
            report_md=report_md,
            confirmed=True,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
        _mission_update_for_task(session, user.id, task, status="done")
        memory_loop.store_turn(session, user.id, "assistant", summary_text, "assistant_command")
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        return task

    normalized_text = _normalize_user_text(text)
    skip_structured_layer = any(token in normalized_text for token in ("nachtmodus", "night mode"))
    structured_task, force_conversation = (None, False)
    if not skip_structured_layer:
        structured_task, force_conversation = _run_structured_intent_layer(payload, session, user, text)
    if structured_task:
        inferred_status, blocker = _infer_mission_status_from_task(session, structured_task)
        _mission_update_for_task(session, user.id, structured_task, status=inferred_status, blocker=blocker)
        return structured_task
    if force_conversation and _looks_like_action_request(text):
        force_conversation = False

    implicit_policy = "auto"
    intent = None if force_conversation else prefetched_intent
    if intent and intent.implicit_pattern:
        intent.confidence = _apply_implicit_confidence_bias(session, user.id, intent)
        clarification_delta = _apply_clarification_confidence_bias(session, user.id, intent)
        if clarification_delta:
            intent.confidence = max(0.0, min(1.0, float(intent.confidence) + float(clarification_delta)))
        implicit_policy = _load_implicit_pattern_policy(session, user.id, intent.implicit_pattern)
        if implicit_policy == "off":
            _record_implicit_policy_hit(session, user.id, intent.implicit_pattern, "off_blocked")
            blocked_task = _assistant_response_task(
                session=session,
                user=user,
                user_text=text,
                response_text=(
                    f"Implicit execution for {intent.implicit_pattern} is disabled. "
                    "Use an explicit command if you want me to do this."
                ),
                action="implicit_policy_off",
            )
            blocked_task.report_md = (
                f"{str(blocked_task.report_md or '').strip()}\n\n# Policy\n"
                f"- Implicit pattern '{intent.implicit_pattern}' is disabled."
            )
            session.add(blocked_task)
            return blocked_task
        if implicit_policy == "ask":
            _record_implicit_policy_hit(session, user.id, intent.implicit_pattern, "ask_forced")
            intent.requires_confirmation = True
        if implicit_policy == "auto" and _should_force_adaptive_ask(
            session, user.id, intent, float(clarification_delta or 0.0)
        ):
            _record_implicit_policy_hit(session, user.id, intent.implicit_pattern, "adaptive_forced_ask")
            implicit_policy = "adaptive_ask"
            intent.requires_confirmation = True
    if intent and _has_implicit_uncertainty_markers(text) and _looks_like_action_request(text):
        if intent.implicit_pattern and implicit_policy == "auto":
            _record_implicit_policy_hit(session, user.id, intent.implicit_pattern, "uncertain_forced_ask")
            implicit_policy = "uncertain_ask"
        intent.requires_confirmation = True
    raw_history = memory_loop.get_recent_history(session, user.id, exclude_text=text)
    keep_weather = _should_keep_weather_context(raw_history, text)
    if intent and intent.intent == "weather_current" and not _query_mentions_weather(text) and not keep_weather:
        intent = None
    audit = models.AuditLog(
        actor_id=user.id,
        action=f"intent_match:{intent.intent if intent else 'unknown'}",
        path="/assistant-command",
        method="INTENT",
    )
    session.add(audit)

    if not intent:
        if _looks_like_action_request(text) and not _looks_like_smalltalk(text):
            if _looks_like_ambiguous_choice(text):
                task = models.Task(
                    name="assistant_command",
                    description="Needs clarification",
                    goal_type="assistant_command",
                    goal_payload={"text": text},
                    report_md=(
                        "# Summary\nClarification required\n\n# Actions\n- None\n\n# Results\n"
                        "- Unable to match intent\n\n# Recommendations\nPlease clarify the request."
                    ),
                    confirmed=False,
                )
                session.add(task)
                session.flush()
                run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
                session.add(run)
                create_hud_card(
                    session,
                    user.id,
                    "task_status",
                    {"task_id": task.id, "status": "needs_human"},
                    priority=60,
                )
                event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human"})
                return task
            integration_response = _integration_setup_response(
                text,
                payload.get("language") or payload.get("response_language"),
            )
            if integration_response:
                return _assistant_response_task(
                    session=session,
                    user=user,
                    user_text=text,
                    response_text=integration_response,
                    action="integration_setup",
                )
            response_text, clarification_kind = _clarify_action_request_with_kind(
                text, payload.get("language") or payload.get("response_language")
            )
            _record_clarification_kind(session, user.id, clarification_kind)
            task = models.Task(
                name="assistant_command",
                description="Needs clarification",
                goal_type="assistant_command",
                goal_payload={
                    "text": text,
                    "reason": "action_needs_clarification",
                    "clarification_kind": clarification_kind,
                },
                report_md=(
                    f"# Summary\n{response_text}\n\n# Actions\n- clarify_action\n\n# Results\n"
                    "- Action intent detected, missing details\n\n# Recommendations\nProvide one missing detail."
                ),
                confirmed=True,
            )
            session.add(task)
            session.flush()
            run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
            session.add(run)
            memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
            create_hud_card(
                session,
                user.id,
                "task_status",
                {"task_id": task.id, "status": "success"},
                priority=55,
            )
            event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
            return task
        # Try local LLM for natural conversation, then fallback to smalltalk/clarification.
        language_code = payload.get("language") or payload.get("response_language")
        raw_history = memory_loop.get_recent_history(session, user.id, exclude_text=text)
        keep_weather = _should_keep_weather_context(raw_history, text)
        history = _filter_history_for_query(raw_history, text, allow_weather=keep_weather)
        _, context_md = memory_loop.retrieve_relevant_memories(session, user.id, text)
        world_md = _world_context_md(session, user, text)
        if world_md:
            context_md = f"{context_md}\n\n{world_md}".strip() if context_md else world_md
        if not context_md:
            context_md = _auto_research_context(session, user.id, text)
        context_md = _append_conversation_timing_context(session, user.id, context_md)
        response_text = local_llm.generate_response(text, language_code, history, context_md)
        if not response_text:
            response_text = _smalltalk_fallback(session, user, text, language_code)
        if not response_text:
            response_text = _answer_guarantee_fallback(session, user, text, language_code)
        if not response_text:
            response_text = _clarify_fallback(language_code)
        if response_text:
            response_text = _append_profile_followup_if_needed(session, user, text, response_text, language_code)
            response_text = _rewrite_generic_profile_reply(text, response_text, language_code)

        task = models.Task(
            name="assistant_command",
            description="Smalltalk",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=(
                f"# Summary\n{response_text}\n\n# Actions\n- smalltalk\n\n# Results\n- Responded\n\n# Recommendations\nNone"
                if response_text
                else "# Summary\nClarification required\n\n# Actions\n- None\n\n# Results\n- Unable to match intent\n\n# Recommendations\nPlease clarify the request."
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run_status = models.TaskStatus.SUCCESS if response_text else models.TaskStatus.NEEDS_HUMAN
        run = models.TaskRun(task_id=task.id, status=run_status)
        session.add(run)
        if response_text:
            memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
        _maybe_attach_smalltalk(session, user, payload, task)
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": run_status.value},
            priority=50 if response_text else 60,
        )
        event_bus.publish("new_task", {"task_id": task.id, "status": run_status.value})
        return task

    allow_low_confidence = intent.intent == "update_work_style" and intent.confidence >= 0.5
    if intent.confidence < CONFIDENCE_THRESHOLD and not allow_low_confidence:
        if intent.implicit_pattern:
            _record_implicit_pattern_feedback(session, user.id, intent.implicit_pattern, success=False)
        if _looks_like_ambiguous_choice(text):
            task = models.Task(
                name="assistant_command",
                description="Needs clarification",
                goal_type="assistant_command",
                goal_payload={"text": text, "confidence": intent.confidence},
                report_md=(
                    "# Summary\nClarification required\n\n# Actions\n- None\n\n# Results\n"
                    "- Low confidence intent match\n\n# Recommendations\nPlease clarify the request."
                ),
                confirmed=False,
            )
            session.add(task)
            session.flush()
            run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
            session.add(run)
            create_hud_card(
                session,
                user.id,
                "task_status",
                {"task_id": task.id, "status": "needs_human"},
                priority=60,
            )
            event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human"})
            return task
        if _looks_like_action_request(text) and not _looks_like_smalltalk(text):
            if _looks_like_ambiguous_choice(text):
                task = models.Task(
                    name="assistant_command",
                    description="Needs clarification",
                    goal_type="assistant_command",
                    goal_payload={"text": text, "confidence": intent.confidence},
                    report_md=(
                        "# Summary\nClarification required\n\n# Actions\n- None\n\n# Results\n"
                        "- Low confidence intent match\n\n# Recommendations\nPlease clarify the request."
                    ),
                    confirmed=False,
                )
                session.add(task)
                session.flush()
                run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
                session.add(run)
                create_hud_card(
                    session,
                    user.id,
                    "task_status",
                    {"task_id": task.id, "status": "needs_human"},
                    priority=60,
                )
                event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human"})
                return task
            response_text, clarification_kind = _clarify_action_request_with_kind(
                text, payload.get("language") or payload.get("response_language")
            )
            _record_clarification_kind(session, user.id, clarification_kind)
            task = models.Task(
                name="assistant_command",
                description="Needs clarification",
                goal_type="assistant_command",
                goal_payload={
                    "text": text,
                    "confidence": intent.confidence,
                    "reason": "low_confidence_action",
                    "clarification_kind": clarification_kind,
                },
                report_md=(
                    f"# Summary\n{response_text}\n\n# Actions\n- clarify_action\n\n# Results\n"
                    "- Low confidence action intent\n\n# Recommendations\nProvide one missing detail."
                ),
                confirmed=True,
            )
            session.add(task)
            session.flush()
            run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
            session.add(run)
            memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
            create_hud_card(
                session,
                user.id,
                "task_status",
                {"task_id": task.id, "status": "success"},
                priority=55,
            )
            event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
            return task
        language_code = payload.get("language") or payload.get("response_language")
        raw_history = memory_loop.get_recent_history(session, user.id, exclude_text=text)
        keep_weather = _should_keep_weather_context(raw_history, text)
        history = _filter_history_for_query(raw_history, text, allow_weather=keep_weather)
        _, context_md = memory_loop.retrieve_relevant_memories(session, user.id, text)
        world_md = _world_context_md(session, user, text)
        if world_md:
            context_md = f"{context_md}\n\n{world_md}".strip() if context_md else world_md
        if not context_md:
            context_md = _auto_research_context(session, user.id, text)
        context_md = _append_conversation_timing_context(session, user.id, context_md)
        response_text = local_llm.generate_response(text, language_code, history, context_md)
        if not response_text:
            response_text = _answer_guarantee_fallback(session, user, text, language_code)
        if response_text:
            response_text = _append_profile_followup_if_needed(session, user, text, response_text, language_code)
            response_text = _rewrite_generic_profile_reply(text, response_text, language_code)
            task = models.Task(
                name="assistant_command",
                description="Assistant reply",
                goal_type="assistant_command",
                goal_payload={"text": text},
                report_md=f"# Summary\n{response_text}\n\n# Actions\n- reply\n\n# Results\n- Responded\n\n# Recommendations\nNone",
                confirmed=True,
            )
            session.add(task)
            session.flush()
            run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
            session.add(run)
            memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
            create_hud_card(
                session,
                user.id,
                "task_status",
                {"task_id": task.id, "status": "success"},
                priority=50,
            )
            event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
            return task

        task = models.Task(
            name="assistant_command",
            description="Needs clarification",
            goal_type="assistant_command",
            goal_payload={"text": text, "confidence": intent.confidence},
            report_md=(
                "# Summary\nClarification required\n\n# Actions\n- None\n\n# Results\n"
                "- Low confidence intent match\n\n# Recommendations\nPlease clarify the request."
            ),
            confirmed=False,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
        session.add(run)
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "needs_human"},
            priority=60,
        )
        event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human"})
        _maybe_attach_smalltalk(session, user, payload, task)
        return task

    if intent.intent in {"schedule_meeting", "reschedule_meeting", "propose_times"}:
        task, _ = handle_scheduling_intent(intent, session, user, tool)
        policy_note = _implicit_policy_report_note(intent, implicit_policy)
        if policy_note:
            existing = str(task.report_md or "").strip()
            task.report_md = f"{existing}\n\n# Policy\n- {policy_note}"
            session.add(task)
        if intent.implicit_pattern:
            _record_implicit_pattern_feedback(session, user.id, intent.implicit_pattern, success=True)
        return task

    if intent.intent == "prepare_email_reply":
        recipient = intent.payload.get("recipient") or "contact"
        draft_subject, draft_body = _build_email_reply_draft(
            session=session,
            user=user,
            recipient=recipient,
            user_text=text,
            time_hint=intent.payload.get("time_hint"),
        )
        draft_task = models.Task(
            name="assistant_command",
            description="Email draft prepared",
            goal_type="assistant_command",
            goal_payload={"recipient": recipient, "subject": draft_subject},
            report_md=(
                f"# Summary\nEmail draft prepared for {recipient}\n\n# Draft\nSubject: {draft_subject}\n\n{draft_body}\n\n"
                "# Actions\n- draft_email\n\n# Results\n- Draft ready for approval\n\n# Recommendations\nReview and approve sending."
            ),
            confirmed=True,
        )
        session.add(draft_task)
        session.flush()
        session.add(models.TaskRun(task_id=draft_task.id, status=models.TaskStatus.SUCCESS))
        draft_artifact_content = json.dumps(
            {"recipient": recipient, "subject": draft_subject, "body": draft_body},
            ensure_ascii=True,
            separators=(",", ":"),
        )
        session.add(
            models.TaskArtifact(
                task_id=draft_task.id,
                kind="email_draft_preview",
                content=draft_artifact_content,
                content_hash=hashlib.sha256(draft_artifact_content.encode("utf-8")).hexdigest(),
            )
        )
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": draft_task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": draft_task.id, "status": "success"})
        approval_payload = {
            "recipient": recipient,
            "query": intent.payload.get("query") or text,
            "subject": draft_subject,
            "body": draft_body,
            "draft_task_id": draft_task.id,
            "time_hint": intent.payload.get("time_hint"),
        }
        _decision, approval = autonomy.check_or_request_approval(
            session,
            user.id,
            "send_email",
            approval_payload,
            summary_md=f"Prepare email reply for {recipient}",
            confidence=intent.confidence,
            requires_confirmation=True,
        )
        if not _decision.allowed and not _decision.requires_approval:
            return _policy_denied_task(
                session,
                user,
                "Email reply draft",
                approval_payload,
                _decision.reason,
            )
        if approval:
            if intent.implicit_pattern:
                _record_implicit_pattern_feedback(session, user.id, intent.implicit_pattern, success=True)
            approval_task = _approval_task(
                session=session,
                user=user,
                description="Send email draft",
                goal_payload=approval_payload,
                summary=f"Email draft ready for {recipient}. Awaiting send approval.",
                approval_id=approval.id,
            )
            approval_task.report_md = (
                f"# Summary\nEmail draft ready for {recipient}. Awaiting send approval.\n\n"
                f"# Draft\nSubject: {draft_subject}\n\n{draft_body}\n\n"
                "# Actions\n- draft_email\n- request_approval\n\n# Results\n- Approval requested\n\n"
                "# Recommendations\nApprove to send."
            )
            policy_note = _implicit_policy_report_note(intent, implicit_policy)
            if policy_note:
                approval_task.report_md = f"{approval_task.report_md}\n\n# Policy\n- {policy_note}"
            session.add(approval_task)
            return approval_task
        return _assistant_response_task(
            session=session,
            user=user,
            user_text=text,
            response_text=f"I prepared and sent the email for {recipient}.",
            action="email_prepare_reply",
        )

    if intent.intent == "personal_fact_query":
        label = intent.payload.get("label")
        memory = memory_loop.retrieve_personal_fact(session, user.id, label)
        if memory:
            response_text = memory.content.split(":", 1)[-1].strip()
            if label == "name":
                response_text = f"Du heiÃƒÆ’Ã‚Å¸t {response_text}."
            elif label == "role":
                response_text = f"Du arbeitest als {response_text}."
            elif label == "company":
                response_text = f"Du arbeitest bei {response_text}."
            elif label == "address":
                response_text = f"Deine Adresse ist {response_text}."
            elif label == "email":
                response_text = f"Deine E-Mail ist {response_text}."
            elif label == "birthday":
                response_text = f"Dein Geburtstag ist {response_text}."
        else:
            if label == "name":
                response_text = "Sag mir kurz deinen Namen, dann merke ich ihn mir."
            elif label == "role":
                response_text = "Sag mir kurz deinen Beruf, dann merke ich ihn mir."
            elif label == "company":
                response_text = "Sag mir kurz, bei welcher Firma du arbeitest, dann merke ich es mir."
            elif label == "address":
                response_text = "Sag mir kurz deine Adresse, dann merke ich sie mir."
            elif label == "email":
                response_text = "Sag mir kurz deine E-Mail, dann merke ich sie mir."
            elif label == "birthday":
                response_text = "Sag mir kurz dein Geburtsdatum, dann merke ich es mir."
            else:
                response_text = "Sag mir kurz das Detail, dann merke ich es mir."
        task = models.Task(
            name="assistant_command",
            description="Personal fact lookup",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=f"# Summary\n{response_text}\n\n# Actions\n- personal_fact_query\n\n# Results\n- Responded\n\n# Recommendations\nNone",
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
        session.add(run)
        memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        return task

    if intent.intent == "request_correction":
        memory_loop.create_pending_correction(session, user.id)
        response_text = "Sag mir kurz, was ich mir merken soll."
        task = models.Task(
            name="assistant_command",
            description="Learning prompt",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=f"# Summary\n{response_text}\n\n# Actions\n- prompt\n\n# Results\n- Awaiting correction\n\n# Recommendations\nNone",
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
        session.add(run)
        memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=55,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        return task

    if intent.intent == "firetv_command":
        command_request = FireTvCommandRequest(
            command=intent.payload.get("command", ""),
            parameters=intent.payload.get("parameters") or {},
            delay_minutes=intent.payload.get("delay_minutes"),
            activity=intent.payload.get("activity"),
        )
        _decision, approval = autonomy.check_or_request_approval(
            session,
            user.id,
            "firetv_command",
            command_request.model_dump(),
            summary_md=f"Fire TV command: {command_request.command}",
            confidence=intent.confidence,
            requires_confirmation=True,
        )
        if not _decision.allowed and not _decision.requires_approval:
            return _policy_denied_task(
                session,
                user,
                "Fire TV command",
                {"command": command_request.command},
                _decision.reason,
            )
        if approval:
            return _approval_task(
                session,
                user,
                "Fire TV command",
                {"command": command_request.command},
                "Fire TV command pending approval",
                approval.id,
            )

        result = execute_firetv_command(session, user, command_request, source="assistant_command")
        summary = "Fire TV command executed."
        if result["status"] == "scheduled":
            summary = "Fire TV command scheduled."
        task = models.Task(
            name="firetv_command",
            description=command_request.command,
            goal_type="firetv_command",
            goal_payload=command_request.model_dump(),
            report_md=(
                "# Summary\n"
                f"{summary}\n\n"
                "# Actions\n- firetv_command\n\n"
                "# Results\n- {result['status']}\n\n"
                "# Recommendations\nMonitor device state."
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        _maybe_attach_smalltalk(session, user, payload, task)
        return task

    if intent.intent == "system_health_check":
        language_code = payload.get("language") or payload.get("response_language")
        summary_text, report_md = _build_system_readiness_report(session, user, language_code)
        task = models.Task(
            name="assistant_command",
            description="System readiness check",
            goal_type="assistant_command",
            goal_payload={"text": text, "intent": "system_health_check"},
            report_md=report_md,
            confirmed=True,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
        memory_loop.store_turn(session, user.id, "assistant", summary_text, "assistant_command")
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        return task

    if intent.intent == "pc_control_action":
        action = str(intent.payload.get("action") or "").strip().lower()
        params = intent.payload.get("params") or {}
        summary_md = str(intent.payload.get("summary_md") or f"Execute PC action '{action}'").strip()
        implicit_high_risk = bool(intent.implicit_pattern) and not _is_pc_implicit_auto_low_risk(action, params)
        fallback_active = is_pc_control_fallback_active(session, user.id)
        forced_ask_note = None
        if fallback_active:
            forced_ask_note = (
                "PC control fallback is active after recent execution failures; manual approval enforced. "
                "A successful approved PC action can clear the fallback lock."
            )
        elif implicit_high_risk:
            forced_ask_note = (
                f"Implicit PC action '{action}' is not low-risk; manual approval enforced."
            )
        if not action:
            return _assistant_response_task(
                session,
                user,
                text,
                "Ich brauche eine konkrete PC-Aktion, z.B. eine URL zum Oeffnen.",
                action="pc_control_clarify",
            )

        decision, approval = autonomy.check_or_request_approval(
            session,
            user.id,
            "pc_control_action",
            {"action": action, "params": params},
            summary_md=summary_md,
            confidence=intent.confidence,
            requires_confirmation=bool(intent.requires_confirmation or implicit_high_risk or fallback_active),
        )
        if decision.needs_clarification:
            clarification_text = str(decision.clarification_question or "").strip() or (
                "Meinst du, dass ich diese PC-Aktion jetzt ausfuehren soll?"
            )
            return _assistant_response_task(
                session,
                user,
                text,
                clarification_text,
                action="pc_control_clarify",
            )
        if not decision.allowed and not decision.requires_approval:
            return _policy_denied_task(
                session,
                user,
                "PC control action",
                {"action": action, "params": params},
                decision.reason,
            )
        if approval:
            if intent.implicit_pattern:
                _record_implicit_pattern_feedback(session, user.id, intent.implicit_pattern, success=True)
            approval_task = _approval_task(
                session,
                user,
                "PC control action",
                {"action": action, "params": params},
                "PC control action pending approval",
                approval.id,
            )
            policy_note = _implicit_policy_report_note(intent, implicit_policy)
            if policy_note:
                existing = str(approval_task.report_md or "").strip()
                approval_task.report_md = f"{existing}\n\n# Policy\n- {policy_note}"
                session.add(approval_task)
            if forced_ask_note:
                existing = str(approval_task.report_md or "").strip()
                approval_task.report_md = f"{existing}\n- {forced_ask_note}"
                session.add(approval_task)
            return approval_task

        try:
            execution = execute_pc_control_action(
                session,
                user,
                {"action": action, "params": params},
                source="/assistant-command",
            )
        except Exception:
            record_pc_control_execution_result(session, user.id, success=False)
            raise
        execution_status = str(execution.get("status") or "executed").strip().lower()
        record_pc_control_execution_result(session, user.id, success=execution_status in {"executed", "ok"})
        task = models.Task(
            name="pc_control_action",
            description=action,
            goal_type="assistant_command",
            goal_payload={"action": action, "params": params},
            report_md=(
                "# Summary\nPC control action executed.\n\n"
                "# Actions\n- pc_control_action\n\n"
                f"# Results\n- status: {execution.get('status')}\n- action: {action}\n\n"
                "# Recommendations\nUse approvals view for history and rollback context."
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        _maybe_attach_smalltalk(session, user, payload, task)
        if intent.implicit_pattern:
            _record_implicit_pattern_feedback(session, user.id, intent.implicit_pattern, success=True)
        return task

    if intent.intent == "cognitive_mirror":
        report = generate_weekly_report(session, user.id)
        preference = _get_or_create_truth_preference(session, user.id, "cognitive_mirror")
        severity = _weekly_reflection_severity(report.summary_md)
        should_gate = preference.mode == models.TruthConsentMode.ALWAYS_ASK
        if preference.mode == models.TruthConsentMode.ASK_IF_SEVERE and severity >= 1:
            should_gate = True
        if should_gate and severity > 0:
            for existing in (
                session.query(models.TruthGateRequest)
                .filter(
                    models.TruthGateRequest.user_id == user.id,
                    models.TruthGateRequest.category == "cognitive_mirror",
                    models.TruthGateRequest.status == models.TruthGateStatus.PENDING,
                )
                .all()
            ):
                existing.status = models.TruthGateStatus.SUPERSEDED
                existing.resolved_at = datetime.utcnow()
                session.add(existing)
            gate = models.TruthGateRequest(
                user_id=user.id,
                category="cognitive_mirror",
                payload_json={
                    "report_md": report.summary_md,
                    "highlights": _weekly_reflection_highlights(report.summary_md),
                },
                severity=severity,
                status=models.TruthGateStatus.PENDING,
                created_at=datetime.utcnow(),
            )
            session.add(gate)
            response_text = "I have a direct truth reflection. Do you want direct truth now?"
            return _assistant_response_task(session, user, text, response_text, action="truth_gate_prompt")
        task = models.Task(
            name="cognitive_mirror",
            description="Weekly reflection",
            goal_type="cognitive_mirror",
            goal_payload={"days": 7},
            report_md=report.summary_md,
            confirmed=True,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        _maybe_attach_smalltalk(session, user, payload, task)
        return task

    if intent.intent == "weather_current":
        language_code = payload.get("language") or payload.get("response_language")
        location = (
            session.query(models.UserLocation)
            .filter(models.UserLocation.user_id == user.id)
            .first()
        )
        if not location:
            response_text = _weather_missing_location(language_code)
        else:
            day_offset = int(intent.payload.get("day_offset") or 0)
            if day_offset > 0:
                target_date = datetime.utcnow().date() + timedelta(days=day_offset)
                summary = weather.get_weather_for_date(
                    location.latitude,
                    location.longitude,
                    target_date,
                )
                day_label = "morgen" if day_offset == 1 else "ÃƒÂ¼bermorgen" if day_offset == 2 else None
            else:
                summary = weather.get_current_weather(location.latitude, location.longitude)
                day_label = None
            response_text = _weather_response(summary, language_code, day_label)

        task = models.Task(
            name="assistant_command",
            description="Weather",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=(
                f"# Summary\n{response_text}\n\n# Actions\n- weather\n\n# Results\n- Responded\n\n# Recommendations\nNone"
                if response_text
                else "# Summary\nWeather unavailable\n\n# Actions\n- weather\n\n# Results\n- No data\n\n# Recommendations\nCheck connection or location."
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run_status = models.TaskStatus.SUCCESS if response_text else models.TaskStatus.NEEDS_HUMAN
        run = models.TaskRun(task_id=task.id, status=run_status)
        session.add(run)
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": run_status.value},
            priority=50 if response_text else 60,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": run_status.value})
        return task

    if intent.intent == "undo_last_action":
        language_code = payload.get("language") or payload.get("response_language")
        language = (language_code or "de").split("-", 1)[0].lower()
        record = autonomy.undo_last_action(session, user.id)
        if record and record.status == models.UndoStatus.UNDONE:
            response_text = (
                "Alles klar, die letzte Aktion ist rÃƒÆ’Ã‚Â¼ckgÃƒÆ’Ã‚Â¤ngig gemacht."
                if language == "de"
                else "Done. I undid the last action."
            )
        elif record:
            response_text = (
                "Ich konnte die letzte Aktion nicht rÃƒÆ’Ã‚Â¼ckgÃƒÆ’Ã‚Â¤ngig machen."
                if language == "de"
                else "I couldn't undo the last action."
            )
        else:
            response_text = (
                "Es gibt gerade nichts zum RÃƒÆ’Ã‚Â¼ckgÃƒÆ’Ã‚Â¤ngig machen."
                if language == "de"
                else "There's nothing to undo right now."
            )
        task = models.Task(
            name="assistant_command",
            description="Undo last action",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=f"# Summary\n{response_text}\n\n# Actions\n- undo\n\n# Results\n- Responded\n\n# Recommendations\nNone",
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
        session.add(run)
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        return task

    if intent.intent == "smalltalk":
        language_code = payload.get("language") or payload.get("response_language")
        response_text = _smalltalk_fallback(session, user, text, language_code) or _clarify_fallback(language_code)
        if response_text:
            response_text = _append_profile_followup_if_needed(session, user, text, response_text, language_code)
        task = models.Task(
            name="assistant_command",
            description="Smalltalk",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=(
                f"# Summary\n{response_text}\n\n# Actions\n- smalltalk\n\n# Results\n- Responded\n\n# Recommendations\nNone"
                if response_text
                else "# Summary\nClarification required\n\n# Actions\n- None\n\n# Results\n- Unable to match intent\n\n# Recommendations\nPlease clarify the request."
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run_status = models.TaskStatus.SUCCESS if response_text else models.TaskStatus.NEEDS_HUMAN
        run = models.TaskRun(task_id=task.id, status=run_status)
        session.add(run)
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": run_status.value},
            priority=50 if response_text else 60,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": run_status.value})
        return task

    if intent.intent == "cancel_scheduled_item":
        language_code = payload.get("language") or payload.get("response_language")
        language = (language_code or "de").split("-", 1)[0].lower()
        if not tool:
            response_text = (
                "Dein Kalender ist nicht verbunden. Bitte verbinde ihn zuerst."
                if language == "de"
                else "Your calendar is not connected yet. Please connect it first."
            )
            task = models.Task(
                name="assistant_command",
                description="Cancel request",
                goal_type="assistant_command",
                goal_payload={"text": text},
                report_md=f"# Summary\n{response_text}\n\n# Actions\n- clarify\n\n# Results\n- No calendar\n\n# Recommendations\nConnect calendar.",
                confirmed=False,
            )
            session.add(task)
            session.flush()
            run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
            session.add(run)
            create_hud_card(
                session,
                user.id,
                "task_status",
                {"task_id": task.id, "status": "needs_human"},
                priority=60,
            )
            event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human"})
            return task

        event, subject = _find_cancel_event(tool, text)
        if not event:
            response_text = (
                "Welchen Termin genau soll ich lÃƒÂ¶schen? Sag mir bitte Titel und Datum/Uhrzeit."
                if language == "de"
                else "Which event should I delete? Please tell me the title and date/time."
            )
            task = models.Task(
                name="assistant_command",
                description="Cancel request",
                goal_type="assistant_command",
                goal_payload={"text": text},
                report_md=f"# Summary\n{response_text}\n\n# Actions\n- clarify\n\n# Results\n- Needs details\n\n# Recommendations\nProvide title and date.",
                confirmed=False,
            )
            session.add(task)
            session.flush()
            run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
            session.add(run)
            create_hud_card(
                session,
                user.id,
                "task_status",
                {"task_id": task.id, "status": "needs_human"},
                priority=60,
            )
            event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human"})
            return task

        payload_changes = {"status": "cancelled"}
        summary = (
            f"Termin lÃƒÂ¶schen: {event.title}"
            if language == "de"
            else f"Delete event: {event.title}"
        )
        approval = governance.request_action_intent(
            session,
            user.id,
            "update_event",
            {"event_id": event.id, "changes": payload_changes, "title": event.title},
            summary_md=summary,
            expires_at=datetime.utcnow() + timedelta(hours=2),
        )
        task = models.Task(
            name="assistant_command",
            description="Cancel request",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=(
                f"# Summary\n{summary}\n\n# Actions\n- cancel_event\n\n# Results\n- Approval requested\n\n# Recommendations\nApprove to delete."
            ),
            confirmed=False,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
        session.add(run)
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "needs_human"},
            priority=60,
        )
        event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human", "approval_id": approval.id})
        return task

    if intent.intent in {"write_memory", "forget_memory"}:
        if intent.intent == "write_memory":
            if any(keyword in text.lower() for keyword in BANNED_KEYWORDS):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Memory content appears to contain secrets",
                )
            content = intent.payload.get("content", text)
            _decision, approval = autonomy.check_or_request_approval(
                session,
                user.id,
                "write_memory",
                {"content": content},
                summary_md="Store memory item",
                confidence=intent.confidence,
            )
            if not _decision.allowed and not _decision.requires_approval:
                return _policy_denied_task(
                    session,
                    user,
                    "Memory stored",
                    {"text": text},
                    _decision.reason,
                )
            if approval:
                return _approval_task(
                    session,
                    user,
                    "Memory stored",
                    {"text": text},
                    "Memory write pending approval",
                    approval.id,
                )
            memory = models.MemoryItem(
                user_id=user.id,
                type=models.MemoryType.SEMANTIC,
                content=content,
                source="assistant_command",
                tags=["assistant_command"],
                importance=models.MemoryImportance.HIGH,
                last_accessed_at=datetime.utcnow(),
                access_count=1,
            )
            session.add(memory)
            session.flush()
            autonomy.record_low_risk_action(
                session,
                user.id,
                "write_memory",
                {"memory_id": memory.id},
                "delete_memory_item",
                undo_payload={"memory_id": memory.id},
                source="assistant_command",
            )
            task = models.Task(
                name="assistant_command",
                description="Memory stored",
                goal_type="assistant_command",
                goal_payload={"text": text},
                report_md="# Summary\nMemory stored\n\n# Actions\n- write_memory\n\n# Results\n- Memory item created\n\n# Recommendations\nNone",
                confirmed=True,
            )
            session.add(task)
            session.flush()
            run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
            session.add(run)
            create_hud_card(
                session,
                user.id,
                "task_status",
                {"task_id": task.id, "status": "success"},
                priority=50,
            )
            event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
            _maybe_attach_smalltalk(session, user, payload, task)
            return task

        query_text = intent.payload.get("query", text)
        _decision, approval = autonomy.check_or_request_approval(
            session,
            user.id,
            "forget_memory",
            {"query": query_text},
            summary_md=f"Forget memory containing: {query_text}",
            confidence=intent.confidence,
            requires_confirmation=True,
        )
        if not _decision.allowed and not _decision.requires_approval:
            return _policy_denied_task(
                session,
                user,
                "Memory forgotten",
                {"text": text},
                _decision.reason,
            )
        if approval:
            return _approval_task(
                session,
                user,
                "Memory forgotten",
                {"text": text},
                "Memory removal pending approval",
                approval.id,
            )
        deleted = (
            session.query(models.MemoryItem)
            .filter(models.MemoryItem.user_id == user.id)
            .filter(models.MemoryItem.content.ilike(f"%{query_text}%"))
            .delete(synchronize_session=False)
        )
        task = models.Task(
            name="assistant_command",
            description="Memory forgotten",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md=(
                "# Summary\nMemory removal\n\n# Actions\n- forget_memory\n\n# Results\n"
                f"- Deleted {deleted} items\n\n# Recommendations\nNone"
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
        session.add(run)
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        _maybe_attach_smalltalk(session, user, payload, task)
        return task

    if intent.intent == "query_followups":
        language_code = payload.get("language") or payload.get("response_language")
        is_english = (language_code or "").lower().startswith("en")
        open_followups = (
            session.query(models.FollowUp)
            .filter(
                models.FollowUp.user_id == user.id,
                models.FollowUp.status == models.FollowUpStatus.OPEN,
            )
            .order_by(models.FollowUp.due_at.asc())
            .all()
        )
        if is_english:
            summary = "No open follow-ups." if not open_followups else f"{len(open_followups)} open follow-ups."
        else:
            summary = "Keine offenen Follow-ups." if not open_followups else f"{len(open_followups)} offene Follow-ups."
        task = models.Task(
            name="assistant_command",
            description="Follow-up overview",
            goal_type="assistant_command",
            goal_payload={"count": len(open_followups)},
            report_md=f"# Summary\n{summary}\n\n# Actions\n- list_followups\n\n# Results\n- Retrieved follow-ups\n\n# Recommendations\nReview as needed.",
            confirmed=True,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        _maybe_attach_smalltalk(session, user, payload, task)
        return task

    if intent.intent == "create_followup":
        days = int(intent.payload.get("days", 5))
        due_at = datetime.utcnow() + timedelta(days=days)
        name = intent.payload.get("name") or "Kontakt"
        contact_name = str(intent.payload.get("contact_name") or "").strip()
        followup_contact = upsert_contact_from_name(session, user, contact_name) if contact_name else None
        suggested_action = str(intent.payload.get("suggested_action") or f"Erinnere mich an {name}.").strip()
        priority_value = intent.payload.get("priority")
        priority = int(priority_value) if priority_value is not None else None
        queued_actions = [str(item).strip() for item in (intent.payload.get("task_queue") or []) if str(item).strip()]
        _decision, approval = autonomy.check_or_request_approval(
            session,
            user.id,
            "create_followup",
            {
                "due_at": due_at.isoformat(),
                "name": name,
                "suggested_action": suggested_action,
                "priority": priority,
            },
            summary_md=f"Create follow-up for {name}",
            confidence=intent.confidence,
            requires_confirmation=bool(intent.requires_confirmation),
        )
        if not _decision.allowed and not _decision.requires_approval:
            return _policy_denied_task(
                session,
                user,
                "Follow-up reminder",
                {"name": name},
                _decision.reason,
            )
        if approval:
            if intent.implicit_pattern:
                _record_implicit_pattern_feedback(session, user.id, intent.implicit_pattern, success=True)
            approval_task = _approval_task(
                session,
                user,
                "Follow-up reminder",
                {"name": name},
                "Follow-up creation pending approval",
                approval.id,
            )
            policy_note = _implicit_policy_report_note(intent, implicit_policy)
            if policy_note:
                existing = str(approval_task.report_md or "").strip()
                approval_task.report_md = f"{existing}\n\n# Policy\n- {policy_note}"
                session.add(approval_task)
            return approval_task
        follow_up = create_follow_up(
            session,
            user,
            source="voice",
            due_at=due_at,
            suggested_action=suggested_action,
            contact=followup_contact,
            priority=priority,
        )
        queued_followups: list[models.FollowUp] = []
        if queued_actions:
            base_priority = priority if priority is not None else int(follow_up.priority or 60)
            for index, action_text in enumerate(queued_actions, start=1):
                queued_followups.append(
                    create_follow_up(
                        session,
                        user,
                        source="voice_queue",
                        due_at=due_at + timedelta(days=index),
                        suggested_action=action_text,
                        contact=followup_contact,
                        priority=max(40, base_priority - (index * 10)),
                    )
                )
        autonomy.record_low_risk_action(
            session,
            user.id,
            "create_followup",
            {"follow_up_id": follow_up.id},
            "delete_followup",
            undo_payload={"follow_up_id": follow_up.id},
            source="assistant_command",
        )
        task = models.Task(
            name="assistant_command",
            description="Follow-up reminder",
            goal_type="assistant_command",
            goal_payload={"follow_up_id": follow_up.id},
            report_md=(
                "# Summary\nFollow-up reminder created\n\n# Actions\n- create_followup\n\n# Results\n"
                f"- Reminder set for {due_at.date()}"
                + (
                    "".join(
                        f"\n- Queued step {idx + 1}: {item.suggested_action}"
                        for idx, item in enumerate(queued_followups)
                    )
                    if queued_followups
                    else ""
                )
                + "\n\n# Recommendations\nNone"
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        _maybe_attach_smalltalk(session, user, payload, task)
        if intent.implicit_pattern:
            _record_implicit_pattern_feedback(session, user.id, intent.implicit_pattern, success=True)
        return task

    if intent.intent == "update_work_style":
        existing_profile = (
            session.query(models.WorkStyleProfile)
            .filter(models.WorkStyleProfile.user_id == user.id)
            .first()
        )
        profile = existing_profile or get_or_create_work_style(session, user.id)
        created = existing_profile is None
        before = _snapshot_work_style(profile)
        updates = intent.payload
        approval = None
        if os.getenv("JARVIS_DISABLE_CELERY", "false").lower() != "true":
            _decision, approval = autonomy.check_or_request_approval(
                session,
                user.id,
                "update_work_style",
                {"updates": updates},
                summary_md="Update work style preferences",
                confidence=intent.confidence,
            )
            if not _decision.allowed and not _decision.requires_approval:
                return _policy_denied_task(
                    session,
                    user,
                    "Work style updated",
                    updates,
                    _decision.reason,
                )
        if approval:
            if intent.implicit_pattern:
                _record_implicit_pattern_feedback(session, user.id, intent.implicit_pattern, success=True)
            return _approval_task(
                session,
                user,
                "Work style updated",
                updates,
                "Work style update pending approval",
                approval.id,
            )
        apply_updates(profile, updates)
        session.add(profile)
        autonomy.record_low_risk_action(
            session,
            user.id,
            "update_work_style",
            {"profile_id": profile.id},
            "restore_work_style",
            undo_payload={"profile_id": profile.id, "created": created, "before": before},
            source="assistant_command",
        )
        task = models.Task(
            name="assistant_command",
            description="Work style updated",
            goal_type="assistant_command",
            goal_payload=updates,
            report_md=(
                "# Summary\nWork style updated\n\n# Actions\n- update_work_style\n\n# Results\n"
                "- Preferences stored\n\n# Recommendations\nNone"
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        _maybe_attach_smalltalk(session, user, payload, task)
        if intent.implicit_pattern:
            _record_implicit_pattern_feedback(session, user.id, intent.implicit_pattern, success=True)
        return task

    if intent.intent in {"update_contact_profile", "update_contact_tone"}:
        name = intent.payload.get("name", "Kontakt")
        tone_key = intent.payload.get("tone")
        relationship_type = intent.payload.get("relationship_type")
        communication_style = intent.payload.get("communication_style")
        existing_contact = (
            session.query(models.Contact)
            .filter(models.Contact.user_id == user.id, models.Contact.name.ilike(name))
            .first()
        )
        existing_relationship = None
        if existing_contact:
            existing_relationship = (
                session.query(models.Relationship)
                .filter(
                    models.Relationship.user_id == user.id,
                    models.Relationship.contact_id == existing_contact.id,
                    models.Relationship.context == "general",
                )
                .first()
            )
        if tone_key == "formal_client":
            rules = {
                "formality": 90,
                "warmth": 40,
                "brevity": 50,
                "directness": 60,
                "greeting_templates": ["Sehr geehrte(r) {name},", "Guten Tag {name},"],
                "closing_templates": ["Mit freundlichen GrÃƒÂ¼ÃƒÅ¸en,"],
                "forbidden_phrases": ["ASAP", "Hey"],
                "signature_template": "Mit freundlichen GrÃƒÂ¼ÃƒÅ¸en,\nJarvis",
            }
            tone = style.get_or_create_tone_profile(session, user.id, "formal_client", rules)
        elif tone_key == "direct_brief":
            rules = {
                "formality": 50,
                "warmth": 30,
                "brevity": 85,
                "directness": 90,
                "greeting_templates": ["Hi {name},", "Hello {name},"],
                "closing_templates": ["Thanks,"],
                "forbidden_phrases": ["ASAP"],
                "signature_template": "Thanks,\nJarvis",
            }
            tone = style.get_or_create_tone_profile(session, user.id, "direct_brief", rules)
        else:
            tone = style.ensure_default_tone_profile(session, user.id)

        _decision, approval = autonomy.check_or_request_approval(
            session,
            user.id,
            "update_contact_profile",
            {
                "name": name,
                "tone_profile_id": tone.id if tone_key else None,
                "relationship_type": relationship_type,
                "communication_style": communication_style,
            },
            summary_md=f"Update contact profile for {name}",
            confidence=intent.confidence,
        )
        if not _decision.allowed and not _decision.requires_approval:
            return _policy_denied_task(
                session,
                user,
                "Contact profile updated",
                {"name": name},
                _decision.reason,
            )
        if approval:
            return _approval_task(
                session,
                user,
                "Contact profile updated",
                {"name": name},
                "Contact profile update pending approval",
                approval.id,
            )

        contact = upsert_contact_from_name(
            session,
            user,
            name=name,
            relationship_type=relationship_type,
            tone_profile_id=tone.id if tone_key else None,
            communication_style=communication_style,
        )
        autonomy.record_low_risk_action(
            session,
            user.id,
            "update_contact_profile",
            {"contact_id": contact.id},
            "restore_contact_profile",
            undo_payload={
                "contact_id": contact.id,
                "created": existing_contact is None,
                "before": {
                    "relationship_type": existing_contact.relationship_type if existing_contact else None,
                    "tone_profile_id": existing_contact.tone_profile_id if existing_contact else None,
                    "relationship_id": existing_relationship.id if existing_relationship else None,
                    "communication_style": (
                        existing_relationship.communication_style.value if existing_relationship else None
                    ),
                },
            },
            source="assistant_command",
        )

        task = models.Task(
            name="assistant_command",
            description="Contact profile updated",
            goal_type="assistant_command",
            goal_payload={
                "name": name,
                "tone": tone.name if tone_key else None,
                "relationship_type": relationship_type,
            },
            report_md=(
                "# Summary\nContact profile updated\n\n# Actions\n- update_contact_profile\n\n# Results\n"
                f"- {name} set to {tone.name}\n\n# Recommendations\nNone"
            ),
            confirmed=True,
        )
        session.add(task)
        session.flush()
        run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
        session.add(run)
        create_hud_card(
            session,
            user.id,
            "task_status",
            {"task_id": task.id, "status": "success"},
            priority=50,
        )
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        _maybe_attach_smalltalk(session, user, payload, task)
        return task

    work_style = get_or_create_work_style(session, user.id)
    intent.payload["work_style"] = to_constraints(work_style)

    task = models.Task(
        name=intent.intent,
        description="Assistant command",
        goal_type=intent.intent,
        goal_payload=intent.payload,
        plan_json=plan_goal(intent.intent, intent.payload).to_dict(),
        confirmed=not intent.requires_confirmation,
    )
    session.add(task)
    session.flush()

    run_status = models.TaskStatus.PENDING
    if intent.requires_confirmation:
        run_status = models.TaskStatus.NEEDS_HUMAN
        task.report_md = (
            "# Summary\nNeeds confirmation\n\n# Actions\n- Pending confirmation\n\n# Results\n"
            "- Critical action requires approval\n\n# Recommendations\nConfirm to proceed."
        )
    run = models.TaskRun(task_id=task.id, status=run_status)
    session.add(run)
    create_hud_card(
        session,
        user.id,
        "task_status",
        {"task_id": task.id, "status": run_status.value},
        priority=60,
    )
    event_bus.publish("new_task", {"task_id": task.id, "status": run_status.value})

    _maybe_attach_smalltalk(session, user, payload, task)

    if (
        run_status == models.TaskStatus.PENDING
        and not run_sync
        and os.getenv("JARVIS_DISABLE_CELERY", "false").lower() != "true"
    ):
        celery_app.send_task("worker.execute_plan", args=[task.id])

    return task


def _run_structured_intent_layer(
    payload: dict,
    session: Session,
    user: models.User,
    text: str,
) -> tuple[models.Task | None, bool]:
    session_context = context_fusion.load_session_context(session, user.id, payload)
    context_bundle = context_fusion.build_context_bundle(session, user, text, session_context)
    mapping_override = learning_loop.load_action_mapping_override(session, text)
    if mapping_override:
        override_spec = {
            "id": intent_action_engine.build_action_spec(
                {
                    "intent": "mapping_override",
                    "confidence": 1.0,
                    "domain": mapping_override.get("domain") or "world",
                    "action": mapping_override.get("action") or "query",
                    "args": mapping_override.get("args") or {},
                    "requires_followup": False,
                }
            )["id"],
            "domain": mapping_override.get("domain") or "world",
            "action": mapping_override.get("action") or "query",
            "args": mapping_override.get("args") or {},
            "risk_tier": 0,
            "created_at": datetime.utcnow().isoformat() + "Z",
            "intent_confidence": 1.0,
            "has_evidence": False,
        }
        override_spec = intent_action_engine.enrich_action_spec(session, user, override_spec, context_bundle)
        return _execute_actionspec_cognitive_loop(
            session,
            user,
            text,
            override_spec,
            payload,
            session_context,
            context_bundle,
            1,
        ), False
    pending = _load_pending_action(session, user.id)
    llm_prompt = intent_action_engine.build_structured_intent_prompt(text, context_bundle)
    llm_raw = local_llm.generate_response(llm_prompt, payload.get("language") or payload.get("response_language"))
    parsed = intent_action_engine.parse_structured_intent(llm_raw)

    if pending:
        merged = intent_action_engine.merge_followup_args(pending, text, parsed.payload if parsed.is_valid else None)
        merged = intent_action_engine.enrich_action_spec(session, user, merged, context_bundle)
        missing = intent_action_engine.missing_required_args(merged)
        if missing:
            _save_pending_action(session, user.id, merged)
            context_fusion.mark_pending_followup(session, user.id, payload, session_context, merged)
            return _followup_task(session, user, merged, missing, text), False
        _clear_pending_action(session, user.id)
        context_fusion.clear_pending_followup(session, user.id, payload, session_context)
        return _execute_actionspec(session, user, text, merged, payload, session_context), False

    if not session_context.last_action_spec:
        recent_tasks = (
            session.query(models.Task)
            .filter(models.Task.goal_type == "assistant_command")
            .order_by(models.Task.id.desc())
            .limit(20)
            .all()
        )
        for recent_task in recent_tasks:
            goal_payload = recent_task.goal_payload or {}
            if not isinstance(goal_payload, dict):
                continue
            spec = goal_payload.get("action_spec")
            if isinstance(spec, dict) and spec.get("domain") and spec.get("action"):
                session_context.last_action_spec = spec
                # Rehydrate key follow-up entities from the latest execution payload.
                if str(spec.get("domain") or "").lower() == "email":
                    spec_args = spec.get("args") or {}
                    execution = goal_payload.get("execution") or {}
                    draft_id = (
                        ((execution.get("result") or {}) if isinstance(execution, dict) else {}).get("draft_id")
                        or spec_args.get("draft_id")
                    )
                    session_context.last_entities = {
                        **(session_context.last_entities or {}),
                        "emails": {
                            "to": spec_args.get("to") or [],
                            "subject": spec_args.get("subject"),
                            "body": spec_args.get("body"),
                            "draft_id": draft_id,
                        },
                    }
                if isinstance(context_bundle.get("session_context"), dict):
                    context_bundle["session_context"]["last_action_spec"] = session_context.last_action_spec
                    context_bundle["session_context"]["last_entities"] = session_context.last_entities
                break

    contextual = context_fusion.resolve_contextual_followup(text, session_context)
    if contextual:
        if contextual.get("requires_clarification"):
            return _followup_task(session, user, session_context.last_action_spec or {}, [], text), False
        contextual_spec = {
            "id": str(contextual.get("id") or intent_action_engine.build_action_spec(
                {
                    "intent": "contextual_followup",
                    "confidence": 1.0,
                    "domain": contextual.get("domain"),
                    "action": contextual.get("action"),
                    "args": contextual.get("args") or {},
                    "requires_followup": False,
                }
            )["id"]),
            "domain": contextual.get("domain"),
            "action": contextual.get("action"),
            "args": contextual.get("args") or {},
            "risk_tier": 0,
            "created_at": datetime.utcnow().isoformat() + "Z",
        }
        contextual_spec = intent_action_engine.enrich_action_spec(session, user, contextual_spec, context_bundle)
        missing = intent_action_engine.missing_required_args(contextual_spec)
        if missing:
            _save_pending_action(session, user.id, contextual_spec)
            context_fusion.mark_pending_followup(session, user.id, payload, session_context, contextual_spec)
            return _followup_task(session, user, contextual_spec, missing, text), False
        return _execute_actionspec(session, user, text, contextual_spec, payload, session_context), False

    if parsed.invalid_json:
        return None, False
    if not parsed.is_valid or not parsed.payload:
        return None, False

    confidence = float(parsed.payload.get("confidence", 0.0))
    if confidence < STRUCTURED_INTENT_CONFIDENCE_THRESHOLD:
        return None, True

    action_spec = intent_action_engine.build_action_spec(parsed.payload)
    action_spec["intent_confidence"] = confidence
    action_spec = intent_action_engine.enrich_action_spec(session, user, action_spec, context_bundle)
    missing = intent_action_engine.missing_required_args(action_spec)
    requires_followup = bool(parsed.payload.get("requires_followup", False))
    if requires_followup or missing:
        _save_pending_action(session, user.id, action_spec)
        context_fusion.mark_pending_followup(session, user.id, payload, session_context, action_spec)
        return _followup_task(session, user, action_spec, missing, text), False
    context_fusion.clear_pending_followup(session, user.id, payload, session_context)
    risk = intent_action_engine.RiskEngine().evaluate(session, action_spec)
    tier = int(risk.get("tier", 3))
    if tier <= 0:
        return _execute_actionspec(session, user, text, action_spec, payload, session_context), False
    return _execute_actionspec_cognitive_loop(
        session,
        user,
        text,
        action_spec,
        payload,
        session_context,
        context_bundle,
        tier,
    ), False


def _execute_actionspec_cognitive_loop(
    session: Session,
    user: models.User,
    text: str,
    action_spec: dict,
    payload: dict,
    session_context: context_fusion.SessionContext,
    context_bundle: dict,
    risk_tier: int,
) -> models.Task:
    def _progress(progress: dict) -> None:
        message = str(progress.get("message") or "Progress")
        status_text = str(progress.get("status") or "running")
        create_hud_card(
            session,
            user.id,
            "result_card",
            {
                "title": "Cognitive Loop",
                "subtitle": status_text,
                "body": message,
                "buttons": [],
                "type": "result_card",
                "pinned": True,
                "ttl_ms": 120000,
            },
            priority=70,
        )
        event_bus.publish(
            "result_card",
            {
                "user_id": user.id,
                "result_card": {
                    "title": "Cognitive Loop",
                    "subtitle": status_text,
                    "body": message,
                    "buttons": [],
                },
            },
        )

    task = cognitive_loop.run_for_action(
        session,
        user,
        text,
        action_spec,
        context_bundle,
        risk_tier,
        progress_cb=_progress,
    )
    latest_run = (
        session.query(models.TaskRun)
        .filter(models.TaskRun.task_id == task.id)
        .order_by(models.TaskRun.id.desc())
        .first()
    )
    status_value = latest_run.status.value if latest_run else models.TaskStatus.NEEDS_HUMAN.value
    if latest_run and latest_run.status == models.TaskStatus.SUCCESS:
        execution_payload = task.goal_payload.get("execution") if isinstance(task.goal_payload, dict) else None
        context_fusion.update_after_execution(
            session,
            user,
            payload,
            session_context,
            action_spec,
            execution_payload if isinstance(execution_payload, dict) else None,
            text,
            task_id=task.id,
        )
        create_hud_card(session, user.id, "task_status", {"task_id": task.id, "status": "success"}, priority=50)
        event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
        _mission_update_for_task(session, user.id, task, status="done")
        return task

    if latest_run and latest_run.status == models.TaskStatus.AWAITING_APPROVAL:
        create_hud_card(session, user.id, "task_status", {"task_id": task.id, "status": "awaiting_approval"}, priority=70)
        event_bus.publish("new_task", {"task_id": task.id, "status": "awaiting_approval"})
        _mission_update_for_task(session, user.id, task, status="awaiting_approval")
        return task

    create_hud_card(session, user.id, "task_status", {"task_id": task.id, "status": status_value}, priority=60)
    event_bus.publish("new_task", {"task_id": task.id, "status": status_value})
    _mission_update_for_task(session, user.id, task, status="blocked", blocker=status_value)
    return task


def _execute_actionspec(
    session: Session,
    user: models.User,
    text: str,
    action_spec: dict,
    payload: dict,
    session_context: context_fusion.SessionContext,
) -> models.Task:
    risk_engine = intent_action_engine.RiskEngine()
    risk = risk_engine.evaluate(session, action_spec)
    tier = int(risk.get("tier", 3))
    action_spec["risk_tier"] = tier
    action_spec_payload = {
        "id": action_spec.get("id"),
        "domain": action_spec.get("domain"),
        "action": action_spec.get("action"),
        "args": action_spec.get("args") or {},
        "risk_tier": tier,
        "created_at": action_spec.get("created_at"),
    }
    if tier == 3:
        task = models.Task(
            name="assistant_command",
            description="Action blocked",
            goal_type="assistant_command",
            goal_payload={"text": text, "action_spec": action_spec_payload},
            report_md=(
                "# Summary\nAction blocked\n\n# Actions\n- blocked\n\n# Results\n"
                f"- {risk.get('reason')}\n\n# Recommendations\nUse a safer action."
            ),
            confirmed=False,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN))
        _mission_update_for_task(session, user.id, task, status="blocked", blocker=str(risk.get("reason") or "risk_tier_3"))
        create_hud_card(session, user.id, "task_status", {"task_id": task.id, "status": "needs_human"}, priority=70)
        event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human"})
        return task

    if tier == 2:
        action_type = intent_action_engine.action_type_for(action_spec)
        approval = governance.request_action_intent(
            session,
            user.id,
            action_type,
            action_spec_payload,
            summary_md=f"ActionSpec approval: {action_spec.get('domain')}.{action_spec.get('action')}",
        )
        return _approval_task(
            session,
            user,
            "ActionSpec approval",
            {"text": text, "action_spec": action_spec_payload},
            "Action pending approval",
            approval.id,
        )

    result = intent_action_engine.execute_action_spec(session, user, action_spec)
    used_spec = dict(action_spec)
    attempts: list[dict[str, object]] = [
        {"kind": "primary", "domain": used_spec.get("domain"), "action": used_spec.get("action"), "status": str(result.get("status") or "")}
    ]
    if not _is_actionspec_success_status(result):
        max_attempts = _action_replan_max_attempts(session)
        replan_specs = _build_actionspec_replan_candidates(action_spec, result, max_candidates=max(0, max_attempts - 1))
        for idx, candidate in enumerate(replan_specs, start=1):
            retry_result = intent_action_engine.execute_action_spec(session, user, candidate)
            attempts.append(
                {
                    "kind": "replan",
                    "attempt": idx,
                    "domain": candidate.get("domain"),
                    "action": candidate.get("action"),
                    "status": str(retry_result.get("status") or ""),
                }
            )
            if _is_actionspec_success_status(retry_result):
                result = retry_result
                used_spec = dict(candidate)
                break
        if not _is_actionspec_success_status(result):
            fail_report = (
                "# Summary\nAction execution failed after automatic replan attempts.\n\n"
                f"# Actions\n- {action_spec.get('domain')}.{action_spec.get('action')}\n\n"
                f"# Results\n- attempts: {json.dumps(attempts, ensure_ascii=True)}\n\n"
                "# Recommendations\nProvide more detail or approve an alternative execution path."
            )
            task = models.Task(
                name="assistant_command",
                description="ActionSpec execution failed",
                goal_type="assistant_command",
                goal_payload={
                    "text": text,
                    "action_spec": action_spec_payload,
                    "execution": result,
                    "replan_attempts": attempts,
                },
                report_md=fail_report,
                confirmed=False,
            )
            session.add(task)
            session.flush()
            session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN))
            _mission_update_for_task(session, user.id, task, status="blocked", blocker="execution_failed_after_replan")
            create_hud_card(session, user.id, "task_status", {"task_id": task.id, "status": "needs_human"}, priority=70)
            event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human"})
            return task

    result_payload = result.get("result") if isinstance(result, dict) else None
    if isinstance(result_payload, dict) and result_payload.get("needs_disambiguation"):
        _save_pending_action(session, user.id, used_spec)
        context_fusion.mark_pending_followup(session, user.id, payload, session_context, used_spec)
    result_card = _build_result_card(used_spec, result)
    if result_card:
        create_hud_card(
            session,
            user.id,
            "result_card",
            {
                **result_card,
                "type": "result_card",
                "pinned": True,
                "ttl_ms": 120000,
            },
            priority=75,
        )
        event_bus.publish("result_card", {"user_id": user.id, "result_card": result_card})
    summary = "Action executed."
    if len(attempts) > 1:
        summary = f"Action executed after {len(attempts) - 1} auto-replan attempt(s)."
    if result.get("status") == "queued":
        summary = "Action queued."
    report = (
        f"# Summary\n{summary}\n\n# Actions\n- {used_spec.get('domain')}.{used_spec.get('action')}\n\n"
        f"# Results\n- {json.dumps(result, ensure_ascii=True)}\n- attempts: {json.dumps(attempts, ensure_ascii=True)}\n\n# Recommendations\nNone"
    )
    task = models.Task(
        name="assistant_command",
        description="ActionSpec execution",
        goal_type="assistant_command",
        goal_payload={"text": text, "action_spec": action_spec_payload, "execution": result, "result_card": result_card, "replan_attempts": attempts},
        report_md=report,
        confirmed=True,
    )
    session.add(task)
    session.flush()
    session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
    _mission_update_for_task(session, user.id, task, status="done")
    create_hud_card(session, user.id, "task_status", {"task_id": task.id, "status": "success"}, priority=50)
    if tier == 1:
        create_hud_card(
            session,
            user.id,
            "risk_notice",
            {"message": "Tier1 action executed", "domain": used_spec.get("domain"), "action": used_spec.get("action")},
            priority=65,
        )
        event_bus.publish("risk_notice", {"user_id": user.id, "tier": 1})
    event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
    context_fusion.update_after_execution(
        session,
        user,
        payload,
        session_context,
        used_spec,
        result,
        text,
        task_id=task.id,
    )
    return task


def _followup_task(
    session: Session,
    user: models.User,
    action_spec: dict,
    missing: list[str],
    user_text: str | None = None,
) -> models.Task:
    if missing:
        missing_text = ", ".join(missing)
        response_text = f"Ich brauche noch: {missing_text}."
    else:
        response_text = "Ich brauche noch: den konkreten Empfaenger oder Kontext."
    task = models.Task(
        name="assistant_command",
        description="Follow-up required",
        goal_type="assistant_command",
        goal_payload={"text": user_text or "", "action_spec": action_spec, "pending": True},
        report_md=(
            f"# Summary\n{response_text}\n\n# Actions\n- followup\n\n# Results\n- Pending action saved\n\n# Recommendations\nProvide missing details."
        ),
        confirmed=True,
    )
    session.add(task)
    session.flush()
    session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
    _mission_update_for_task(session, user.id, task, status="needs_input", blocker="missing_required_args")
    memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
    create_hud_card(session, user.id, "task_status", {"task_id": task.id, "status": "success"}, priority=55)
    event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
    return task


def _build_result_card(action_spec: dict, result: dict) -> dict | None:
    domain = str(action_spec.get("domain") or "").lower()
    action = str(action_spec.get("action") or "").lower()
    payload = result.get("result") if isinstance(result, dict) else {}
    title = f"{domain}.{action}" if domain and action else "Result"
    subtitle = str(result.get("status") or "ok")
    body = ""
    buttons: list[dict] = []

    if domain == "files" and action in {"open", "summarize"} and isinstance(payload, dict):
        asset_id = payload.get("asset_id")
        body = str(payload.get("path") or payload.get("summary") or "")
        if asset_id is not None:
            buttons = [
                {"label": "Preview", "action_ref": f"/files/{asset_id}/preview"},
                {"label": "Download", "action_ref": f"/files/{asset_id}/download"},
            ]
    elif domain == "files" and action == "search" and isinstance(payload, dict):
        body = str(payload.get("answer") or "")
        for hit in (payload.get("hits") or [])[:3]:
            if str(hit.get("type")) == "file":
                buttons.append({"label": f"Open {hit.get('title', 'file')}", "action_ref": f"/files/{hit.get('id')}/preview"})
    elif domain == "email" and action == "open_thread" and isinstance(payload, dict):
        thread_id = payload.get("thread_id")
        body = str(payload.get("summary") or "")
        if thread_id:
            buttons.append({"label": "Open Thread", "action_ref": f"/email/thread/{thread_id}/view"})
    elif domain == "email" and action == "search" and isinstance(payload, dict):
        body = str(payload.get("answer") or "")
        for hit in (payload.get("hits") or [])[:3]:
            if str(hit.get("type")) == "email":
                buttons.append({"label": f"Open {hit.get('title', 'email')}", "action_ref": f"/email/thread/{hit.get('id')}/view"})
    elif domain == "world" and action == "query" and isinstance(payload, dict):
        body = str(payload.get("answer") or "")
        for option in (payload.get("options") or [])[:3]:
            buttons.append({"label": str(option.get("label") or "Choose"), "action_ref": f"/world/resolve_feedback?ref={option.get('ref')}"})
    else:
        body = str(payload)[:300] if payload else subtitle

    return {"title": title, "subtitle": subtitle, "body": body[:500], "buttons": buttons[:5]}


def _is_actionspec_success_status(result: dict | None) -> bool:
    status_value = str((result or {}).get("status") or "").strip().lower()
    return status_value in {"ok", "queued", "executed", "success"}


def _action_replan_max_attempts(session: Session) -> int:
    return max(1, min(4, runtime_int(session, "JARVIS_ACTION_REPLAN_MAX_ATTEMPTS", 2)))


def _build_actionspec_replan_candidates(
    action_spec: dict,
    result: dict | None,
    *,
    max_candidates: int,
) -> list[dict]:
    if max_candidates <= 0:
        return []
    candidates: list[dict] = []
    base = dict(action_spec)
    # First fallback is always a direct retry.
    candidates.append(dict(base))
    domain = str(base.get("domain") or "").strip().lower()
    action = str(base.get("action") or "").strip().lower()
    args = base.get("args") if isinstance(base.get("args"), dict) else {}
    if domain == "system" and action == "status":
        candidates.append({**base, "action": "diagnostics"})
    if domain == "files" and action in {"open", "summarize"}:
        query = str(args.get("query") or args.get("path") or "").strip()
        if query:
            candidates.append({**base, "action": "search", "args": {"query": query}})
    unique: list[dict] = []
    seen: set[str] = set()
    for item in candidates:
        key = json.dumps(
            {
                "domain": item.get("domain"),
                "action": item.get("action"),
                "args": item.get("args") if isinstance(item.get("args"), dict) else {},
            },
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
        if len(unique) >= max_candidates:
            break
    return unique


def _pending_action_key(user_id: int) -> str:
    return f"{PENDING_ACTION_PREFIX}{user_id}"


def _profile_followup_key(user_id: int) -> str:
    return f"{PROFILE_FOLLOWUP_PREFIX}{user_id}"


def _profile_onboarding_pending_key(user_id: int) -> str:
    return f"{PROFILE_ONBOARDING_PENDING_PREFIX}{user_id}"


def _load_pending_truth_gate_request(
    session: Session,
    user_id: int,
    category: str,
) -> models.TruthGateRequest | None:
    return (
        session.query(models.TruthGateRequest)
        .filter(
            models.TruthGateRequest.user_id == user_id,
            models.TruthGateRequest.category == category,
            models.TruthGateRequest.status == models.TruthGateStatus.PENDING,
        )
        .order_by(models.TruthGateRequest.created_at.desc())
        .first()
    )


def _get_or_create_truth_preference(
    session: Session,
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


def _weekly_reflection_severity(report_md: str) -> int:
    missed = _extract_metric_value(report_md, "Missed deadlines")
    rushed = _extract_metric_value(report_md, "Rushed messages")
    emotional = _extract_metric_value(report_md, "Emotional language flags")
    return missed + rushed + emotional


def _extract_metric_value(report_md: str, label: str) -> int:
    match = re.search(rf"-\s*{re.escape(label)}\s*:\s*(\d+)", report_md, flags=re.IGNORECASE)
    if not match:
        return 0
    try:
        return int(match.group(1))
    except ValueError:
        return 0


def _extract_weekly_reflection_summary(report_md: str) -> str:
    missed = _extract_metric_value(report_md, "Missed deadlines")
    rushed = _extract_metric_value(report_md, "Rushed messages")
    return f"Missed deadlines: {missed}. Rushed messages: {rushed}."


def _weekly_reflection_highlights(report_md: str) -> list[str]:
    missed = _extract_metric_value(report_md, "Missed deadlines")
    rushed = _extract_metric_value(report_md, "Rushed messages")
    highlights = [f"Missed deadlines: {missed}"]
    if rushed > 0:
        highlights.append(f"Rushed messages: {rushed}")
    return highlights


def _is_truth_consent_yes(normalized_text: str) -> bool:
    return any(
        token in normalized_text
        for token in ("ja", "yes", "sag", "tell me", "go ahead", "mach")
    )


def _is_truth_consent_no(normalized_text: str) -> bool:
    return any(token in normalized_text for token in ("nein", "no", "not now", "spater", "später"))


def _is_truth_consent_importance(normalized_text: str) -> bool:
    return any(token in normalized_text for token in ("wichtig", "important", "only if"))


def _is_profile_onboarding_pending(session: Session, user_id: int) -> bool:
    key = _profile_onboarding_pending_key(user_id)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    return bool(row and str(row.value or "").strip() == "1")


def _mark_profile_onboarding_pending(session: Session, user_id: int) -> None:
    key = _profile_onboarding_pending_key(user_id)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = "1"
        session.add(row)
        return
    session.add(models.Setting(key=key, value="1"))


def _clear_profile_onboarding_pending(session: Session, user_id: int) -> None:
    key = _profile_onboarding_pending_key(user_id)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row:
        return
    row.value = "0"
    session.add(row)


def _profile_bootstrap_key(user_id: int) -> str:
    return f"{PROFILE_BOOTSTRAP_PREFIX}{int(user_id)}"


def _is_profile_bootstrap_done(session: Session, user_id: int) -> bool:
    row = session.query(models.Setting).filter(models.Setting.key == _profile_bootstrap_key(user_id)).first()
    return bool(row and str(row.value or "").strip())


def _mark_profile_bootstrap_done(session: Session, user_id: int, status_value: str) -> None:
    key = _profile_bootstrap_key(user_id)
    compact = str(status_value or "done").strip()[:64] or "done"
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = compact
        session.add(row)
        return
    session.add(models.Setting(key=key, value=compact))


def _maybe_bootstrap_profile_from_history_once(session: Session, user_id: int) -> None:
    if _is_profile_bootstrap_done(session, user_id):
        return
    try:
        prompt = personal_profile.get_onboarding_prompt(session, user_id, max_questions=1)
        completeness_score = int(prompt.get("completeness_score") or 0)
    except Exception:
        _mark_profile_bootstrap_done(session, user_id, "prompt_error")
        return
    if completeness_score >= 85:
        _mark_profile_bootstrap_done(session, user_id, "skipped_high_score")
        return
    try:
        result = personal_profile.bootstrap_from_chatgpt_assets(session, user_id, max_assets=12, max_chars=80_000)
    except Exception:
        _mark_profile_bootstrap_done(session, user_id, "bootstrap_error")
        return
    status_value = "bootstrap_applied" if bool(result.get("applied")) else "bootstrap_checked"
    _mark_profile_bootstrap_done(session, user_id, status_value)


def _should_prioritize_action_over_profile(text: str | None) -> bool:
    if not _looks_like_action_request(text):
        return False
    if _is_profile_completion_request(text) or _is_profile_related_request(text):
        return False
    return True


def _should_suppress_profile_followup(text: str | None) -> bool:
    if _looks_like_action_request(text):
        return True
    if _query_mentions_weather(text) or _query_mentions_email(text) or _query_mentions_calendar(text):
        return True
    if _query_mentions_task(text) or _query_mentions_location(text):
        return True
    return False


def _append_conversation_timing_context(session: Session, user_id: int, context_md: str | None) -> str:
    timing = context_fusion.get_conversation_timing_summary(session, user_id)
    timing_lines = ["Conversation timing (UTC):"]
    if timing.get("last_user_message_at"):
        timing_lines.append(f"- last_user_message_at={timing['last_user_message_at']}")
    if timing.get("last_assistant_message_at"):
        timing_lines.append(f"- last_assistant_message_at={timing['last_assistant_message_at']}")
    if timing.get("seconds_since_last_interaction") is not None:
        timing_lines.append(f"- seconds_since_last_interaction={timing['seconds_since_last_interaction']}")
    if timing.get("turns_last_24h") is not None:
        timing_lines.append(f"- turns_last_24h={timing['turns_last_24h']}")
    timing_md = "\n".join(timing_lines)
    if context_md:
        return f"{context_md}\n\n{timing_md}"
    return timing_md


def _append_profile_followup_if_needed(
    session: Session,
    user: models.User,
    user_text: str,
    response_text: str,
    language_code: str | None,
) -> str:
    if not response_text.strip():
        return response_text
    if _should_suppress_profile_followup(user_text):
        return response_text
    if _is_self_knowledge_query(user_text):
        return response_text
    prompt = personal_profile.get_onboarding_prompt(session, user.id, max_questions=1)
    if prompt.get("completed"):
        return response_text
    completeness_score = int(prompt.get("completeness_score") or 0)
    if completeness_score >= 90:
        return response_text
    if _is_profile_followup_on_cooldown(session, user.id):
        return response_text
    questions = prompt.get("questions") or []
    if not questions:
        return response_text
    next_question = str(questions[0].get("question") or "").strip()
    if not next_question:
        return response_text
    if next_question in response_text:
        return response_text
    _mark_profile_followup_asked(session, user.id)
    if (language_code or "de").lower().startswith("de"):
        return f"{response_text}\n\nNaechste Frage: {next_question}"
    return f"{response_text}\n\nNext question: {next_question}"


def _is_profile_followup_on_cooldown(session: Session, user_id: int) -> bool:
    if PROFILE_FOLLOWUP_COOLDOWN_SECONDS <= 0:
        return False
    key = _profile_followup_key(user_id)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row or not row.value:
        return False
    raw = str(row.value).strip()
    try:
        if raw.endswith("Z"):
            then = datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
        else:
            then = datetime.fromisoformat(raw)
    except Exception:
        return False
    return (datetime.utcnow() - then).total_seconds() < PROFILE_FOLLOWUP_COOLDOWN_SECONDS


def _mark_profile_followup_asked(session: Session, user_id: int) -> None:
    key = _profile_followup_key(user_id)
    value = datetime.utcnow().isoformat() + "Z"
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = value
        session.add(row)
        return
    session.add(models.Setting(key=key, value=value))


def _save_pending_action(session: Session, user_id: int, action_spec: dict) -> None:
    payload = {
        "id": action_spec.get("id"),
        "domain": action_spec.get("domain"),
        "action": action_spec.get("action"),
        "args": action_spec.get("args") or {},
        "created_at": action_spec.get("created_at"),
    }
    compact = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    if len(compact) > 250:
        trimmed_args = {}
        for key, value in (payload.get("args") or {}).items():
            if isinstance(value, str):
                trimmed_args[key] = value[:80]
            elif isinstance(value, list):
                trimmed_args[key] = value[:3]
        payload["args"] = trimmed_args
        compact = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    if len(compact) > 250:
        payload["args"] = {}
        compact = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    key = _pending_action_key(user_id)
    record = session.query(models.Setting).filter(models.Setting.key == key).first()
    if record:
        record.value = compact
        session.add(record)
        return
    session.add(models.Setting(key=key, value=compact))


def _assistant_response_task(
    session: Session,
    user: models.User,
    user_text: str,
    response_text: str,
    *,
    action: str,
) -> models.Task:
    task = models.Task(
        name="assistant_command",
        description=action,
        goal_type="assistant_command",
        goal_payload={"text": user_text},
        report_md=(
            f"# Summary\n{response_text}\n\n# Actions\n- {action}\n\n# Results\n- Responded\n\n# Recommendations\nNone"
        ),
        confirmed=True,
    )
    session.add(task)
    session.flush()
    run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
    session.add(run)
    action_norm = str(action or "").strip().lower()
    mission_status = "done"
    blocker = None
    if any(token in action_norm for token in ("clarify", "prompt", "followup")):
        mission_status = "needs_input"
        blocker = action_norm or "clarification_required"
    elif "denied" in action_norm or "blocked" in action_norm:
        mission_status = "blocked"
        blocker = action_norm
    _mission_update_for_task(session, user.id, task, status=mission_status, blocker=blocker)
    memory_loop.store_turn(session, user.id, "assistant", response_text, "assistant_command")
    create_hud_card(
        session,
        user.id,
        "task_status",
        {"task_id": task.id, "status": "success"},
        priority=55,
    )
    event_bus.publish("task_update", {"task_id": task.id, "status": "success"})
    return task


def _load_pending_action(session: Session, user_id: int) -> dict | None:
    key = _pending_action_key(user_id)
    record = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not record or not record.value:
        return None
    try:
        payload = json.loads(record.value)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def _clear_pending_action(session: Session, user_id: int) -> None:
    key = _pending_action_key(user_id)
    session.query(models.Setting).filter(models.Setting.key == key).delete()


def _resolve_device_user(session: Session, device_token: models.DeviceToken) -> models.User:
    if not device_token.device or not device_token.device.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device is not assigned to a user")
    user = session.get(models.User, device_token.device.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device user not found")
    return user


def _smalltalk_banter_profile_key(user_id: int) -> str:
    return f"assistant_banter_profile:{user_id}"


def _load_smalltalk_banter_profile(session: Session, user_id: int) -> dict[str, object]:
    defaults: dict[str, object] = {"enabled": True, "tease_level": 1, "humor_style": "dry"}
    row = session.query(models.Setting).filter(models.Setting.key == _smalltalk_banter_profile_key(user_id)).first()
    if not row or not row.value:
        return defaults
    try:
        parsed = json.loads(row.value)
    except Exception:
        return defaults
    if not isinstance(parsed, dict):
        return defaults
    enabled = bool(parsed.get("enabled", True))
    try:
        tease_level = int(parsed.get("tease_level", 1))
    except Exception:
        tease_level = 1
    tease_level = max(0, min(3, tease_level))
    humor_style = str(parsed.get("humor_style") or "dry").strip().lower()
    if humor_style not in {"dry", "playful"}:
        humor_style = "dry"
    return {"enabled": enabled, "tease_level": tease_level, "humor_style": humor_style}


def _compose_smalltalk_banter_line(
    profile: dict[str, object],
    normalized: str,
    language: str,
) -> str | None:
    if not bool(profile.get("enabled", True)):
        return None
    tease_level = int(profile.get("tease_level", 1) or 1)
    if tease_level <= 0:
        return None
    style_name = str(profile.get("humor_style") or "dry").strip().lower()
    if any(token in normalized for token in ("danke", "thanks", "thx")):
        if language == "de":
            return "Ich buche das auf dein Karma-Konto."
        return "Adding that to your karma ledger."
    if any(token in normalized for token in ("wie geht es dir", "wie geht's", "wie gehts", "how are you")):
        if language == "de":
            if tease_level >= 2:
                return "CPU stabil, Humor aktiv. Dein Kaffee-Status ist dagegen fraglich."
            return "Stabil. Ich halte nur diskret mit, wie oft du \"kurz spaeter\" sagst."
        if tease_level >= 2:
            return "CPU stable, sarcasm online. Your coffee uptime still looks risky."
        return "Stable. I quietly track how often you say \"in a minute\"."
    if any(token in normalized for token in ("hallo", "hi", "hey", "guten morgen", "guten abend")):
        if style_name == "playful":
            return "Mission accepted."
        return "Ready when you are."
    return None


def _smalltalk_fallback(session: Session, user: models.User, text: str, language_code: str | None) -> str | None:
    normalized = text.strip().lower()
    language = (language_code or "de").split("-", 1)[0].lower()
    condition_map_de = {
        "dry": "es bleibt trocken",
        "clear": "es ist klar",
        "partly cloudy": "es ist teilweise bew??lkt",
        "mostly cloudy": "es ist meist bew??lkt",
        "cloudy": "es ist bew??lkt",
        "overcast": "es ist bedeckt",
        "rain": "es regnet",
        "drizzle": "es nieselt",
        "snow": "es schneit",
        "fog": "es ist neblig",
        "windy": "es ist windig",
        "thunderstorm": "es gibt Gewitter",
    }
    condition_map_en = {
        "dry": "it stays dry",
        "clear": "it is clear",
        "partly cloudy": "it is partly cloudy",
        "mostly cloudy": "it is mostly cloudy",
        "cloudy": "it is cloudy",
        "overcast": "it is overcast",
        "rain": "it is raining",
        "drizzle": "it is drizzling",
        "snow": "it is snowing",
        "fog": "it is foggy",
        "windy": "it is windy",
        "thunderstorm": "there are thunderstorms",
    }

    if any(token in normalized for token in ("wie geht es dir", "wie geht's", "wie gehts", "how are you")):
        base = (
            "Mir gehtÃ¢â‚¬â„¢s gut, danke! Und dir?"
            if language == "de"
            else "I'm doing well, thanks! How are you?"
        )
        profile = _load_smalltalk_banter_profile(session, user.id)
        banter = _compose_smalltalk_banter_line(profile, normalized, language)
        return f"{base} {banter}".strip() if banter else base
    if any(token in normalized for token in ("wer bist du", "wer bist du?", "what are you", "who are you")):
        return (
            "Ich bin Jarvis, dein Assistent."
            if language == "de"
            else "I'm Jarvis, your assistant."
        )
    if re.search(r"\bich will\b.*\bnaechsten?\b.*\btagen?\b", normalized):
        return (
            "Danke, gespeichert. Naechste Frage: Was blockiert dich dabei aktuell am staerksten?"
            if language == "de"
            else "Thanks, saved. Next question: What currently blocks you the most?"
        )
    if any(token in normalized for token in ("hallo", "hi", "hey", "guten morgen", "guten abend")):
        base = (
            "Hallo! Wobei kann ich dir helfen?"
            if language == "de"
            else "Hi! How can I help?"
        )
        profile = _load_smalltalk_banter_profile(session, user.id)
        banter = _compose_smalltalk_banter_line(profile, normalized, language)
        return f"{base} {banter}".strip() if banter else base
    if any(token in normalized for token in ("danke", "thanks", "thx")):
        base = (
            "Gern! Noch etwas?"
            if language == "de"
            else "You're welcome! Anything else?"
        )
        profile = _load_smalltalk_banter_profile(session, user.id)
        banter = _compose_smalltalk_banter_line(profile, normalized, language)
        return f"{base} {banter}".strip() if banter else base
    return None


def _clarify_fallback(language_code: str | None) -> str:
    language = (language_code or "de").split("-", 1)[0].lower()
    return (
        "Ich bin mir nicht sicher, kannst du das bitte genauer erklÃƒÂ¤ren?"
        if language == "de"
        else "I'm not sure Ã¢â‚¬â€ could you clarify?"
    )


def _build_email_reply_draft(
    *,
    session: Session,
    user: models.User,
    recipient: str,
    user_text: str,
    time_hint: str | None = None,
) -> tuple[str, str]:
    contact = (
        session.query(models.Contact)
        .filter(models.Contact.user_id == user.id, models.Contact.name.ilike(recipient))
        .first()
    )
    tone_profile = None
    relationship_type = "unknown"
    if contact:
        relationship_type = str(contact.relationship_type or "unknown")
        if contact.tone_profile_id:
            tone_profile = session.get(models.ToneProfile, contact.tone_profile_id)
    if not tone_profile:
        tone_profile = style.ensure_default_tone_profile(session, user.id)

    work_style = get_or_create_work_style(session, user.id)
    deadline = ""
    if time_hint == "today":
        deadline = " today"
    elif time_hint == "tomorrow":
        deadline = " by tomorrow"
    elif time_hint == "this_week":
        deadline = " this week"
    elif time_hint == "next_week":
        deadline = " next week"
    subject = f"Re: Quick update for {recipient}"
    stance = "follow-up on the open point"
    if user_text:
        stance = f'follow-up context: "{user_text}"'
    constraints = f"Please keep this concise{deadline}."
    context = style.ToneContext(
        situation=style.infer_situation(user_text, relationship_type),
        counterpart_relationship=relationship_type,
    )
    enforced = style.enforce_response_style(
        tone_profile=tone_profile,
        recipient_name=recipient,
        stance=stance,
        constraints=constraints,
        input_text=user_text,
        context=context,
        work_style=work_style,
        behavior=None,
        explicit_variant=None,
    )
    body = enforced.message + "\n\n(Draft generated for approval)"
    return subject, body


def _weather_missing_location(language_code: str | None) -> str:
    language = (language_code or "de").split("-", 1)[0].lower()
    return (
        "Ich brauche deinen Standort fuer das Wetter. Aktiviere Standortzugriff in Jarvis Remote."
        if language == "de"
        else "I need your location for weather. Please enable location access in Jarvis Remote."
    )


def _weather_response(
    summary: weather.WeatherSummary | None,
    language_code: str | None,
    day_label: str | None = None,
) -> str:
    language = (language_code or "de").split("-", 1)[0].lower()
    condition_map_de = {
        "dry": "es bleibt trocken",
        "clear": "es ist klar",
        "partly cloudy": "es ist teilweise bewÃƒÂ¶lkt",
        "mostly cloudy": "es ist meist bewÃƒÂ¶lkt",
        "cloudy": "es ist bewÃƒÂ¶lkt",
        "overcast": "es ist bedeckt",
        "rain": "es regnet",
        "drizzle": "es nieselt",
        "snow": "es schneit",
        "fog": "es ist neblig",
        "windy": "es ist windig",
        "thunderstorm": "es gibt Gewitter",
    }
    condition_map_en = {
        "dry": "it stays dry",
        "clear": "it is clear",
        "partly cloudy": "it is partly cloudy",
        "mostly cloudy": "it is mostly cloudy",
        "cloudy": "it is cloudy",
        "overcast": "it is overcast",
        "rain": "it is raining",
        "drizzle": "it is drizzling",
        "snow": "it is snowing",
        "fog": "it is foggy",
        "windy": "it is windy",
        "thunderstorm": "there are thunderstorms",
    }
    if not summary:
        return (
            "Gerade kann ich keine Wetterdaten abrufen."
            if language == "de"
            else "I can't reach weather data right now."
        )

    if summary.temperature_c is None and not summary.condition:
        return "Wetterdaten verfuegbar." if language == "de" else "Weather data available."

    condition = summary.condition
    if condition and any(ch.isdigit() for ch in condition):
        condition = None
    if condition:
        key = condition.strip().lower()
        key = re.split(r"[;,/]|\s+und\s+", key)[0].strip().strip(".")
        if language == "de":
            condition = condition_map_de.get(key) or {
                "regen": "es regnet",
                "nieselregen": "es nieselt",
                "schnee": "es schneit",
                "nebel": "es ist neblig",
                "bedeckt": "es ist bedeckt",
                "bewoelkt": "es ist bew?lkt",
                "bew?lkt": "es ist bew?lkt",
                "klar": "es ist klar",
                "trocken": "es bleibt trocken",
                "windig": "es ist windig",
                "sonnig": "es ist sonnig",
            }.get(key)
            if condition is None:
                condition = f"es ist {key}"
        else:
            condition = condition_map_en.get(key)
            if condition is None:
                condition = f"it is {key}"

    if language == "de":
        if summary.temperature_c is not None:
            temp_value = int(round(summary.temperature_c))
            sign = "minus " if temp_value < 0 else ""
            temp_text = f"Es sind {sign}{abs(temp_value)} Grad Celsius"
        else:
            temp_text = "Aktuell liegen keine Temperaturdaten vor"
        if day_label in {"morgen", "ÃƒÂ¼bermorgen"}:
            temp_text = temp_text.replace("Es sind", f"{day_label.capitalize()} sind")
        if condition:
            return _normalize_weather_text(_sanitize_weather_tail(f"{temp_text}. {condition}."))
        return _normalize_weather_text(_sanitize_weather_tail(f"{temp_text}."))

    if summary.temperature_c is not None:
        temp_value = int(round(summary.temperature_c))
        temp_text = f"It is {temp_value} degrees Celsius"
    else:
        temp_text = "Temperature data is not available"
    if day_label:
        temp_text = f"Tomorrow {temp_text.lower()}" if day_label == "morgen" else f"The day after tomorrow {temp_text.lower()}"
    if condition:
        return _normalize_weather_text(_sanitize_weather_tail(f"{temp_text}. {condition}."))
    return _normalize_weather_text(_sanitize_weather_tail(f"{temp_text}."))


def build_assistant_text(task: models.Task) -> str:
    if not task.report_md:
        return task.description or "Done."
    lines = [line.strip() for line in task.report_md.splitlines()]
    summary_line = None
    summary_block: list[str] = []
    if "# Summary" in lines:
        start = lines.index("# Summary") + 1
        for line in lines[start:]:
            if not line:
                continue
            if line.startswith("#"):
                break
            summary_block.append(line.removeprefix("- ").strip())
        if summary_block:
            summary_line = summary_block[0]
            if len(summary_block) > 1:
                question_item = next((item for item in summary_block[1:] if "?" in item), None)
                if summary_line.endswith(":"):
                    top_items = [item for item in summary_block[1:4] if item]
                    if question_item and question_item not in top_items:
                        top_items.append(question_item)
                    if top_items:
                        summary_line = f"{summary_line} {', '.join(top_items)}"
                elif question_item:
                    summary_line = f"{summary_line} {question_item}"
    smalltalk_line = None
    if "# Smalltalk" in lines:
        start = lines.index("# Smalltalk") + 1
        for line in lines[start:]:
            if line:
                smalltalk_line = line
                break
    if summary_line and summary_line.lower() in {"success", "done", "erledigt"} and "# Results" in lines:
        results_start = lines.index("# Results") + 1
        for line in lines[results_start:]:
            if not line or line.startswith("#"):
                continue
            return line.removeprefix("- ").strip() or summary_line
    if summary_line:
        summary_line = _sanitize_weather_tail(summary_line)
    if summary_line and smalltalk_line:
        text = f"{summary_line} {smalltalk_line}"
    elif summary_line:
        text = summary_line
    elif smalltalk_line:
        text = smalltalk_line
    else:
        text = lines[0] if lines else (task.description or "Done.")
    # Guard against stray numeric condition outputs like "und 3".
    text = _sanitize_weather_tail(text)
    goal_payload = task.goal_payload if isinstance(task.goal_payload, dict) else {}
    mission = goal_payload.get("mission") if isinstance(goal_payload.get("mission"), dict) else {}
    prefix = _mission_voice_prefix(mission)
    if prefix:
        text = _merge_operator_prefix(prefix, text)
    return text


def _mission_voice_prefix(mission: dict[str, object] | None) -> str:
    status = str((mission or {}).get("status") or "").strip().lower()
    if status == "needs_input":
        return "Ich brauche noch Details."
    if status == "awaiting_approval":
        return "Ich warte auf deine Freigabe."
    if status == "blocked":
        return "Ich bin blockiert."
    return ""


def _merge_operator_prefix(prefix: str, text: str) -> str:
    prefix_clean = str(prefix or "").strip()
    text_clean = str(text or "").strip()
    if not prefix_clean:
        return text_clean
    if not text_clean:
        return prefix_clean
    if text_clean.lower().startswith(prefix_clean.lower()):
        return text_clean
    return f"{prefix_clean} {text_clean}"


def _sanitize_weather_tail(text: str) -> str:
    trimmed_text = text.strip()
    # Remove trailing "und 3"/"and 3" or similar numeric tails (optionally with units).
    cleaned = re.sub(
        r"\s+(und|and)\s+[-+]?\d+(?:[.,]\d+)?(?:\s*(?:\u00b0c|\u00b0|c|%|km/h|kmh|m/s))?\.?$",
        "",
        trimmed_text,
        flags=re.IGNORECASE,
    ).strip()
    if cleaned != trimmed_text:
        return cleaned if cleaned.endswith(".") else f"{cleaned}."
    return trimmed_text


def _normalize_weather_text(text: str) -> str:
    cleaned = re.sub(r"\bcelcius\b", "Celsius", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"(\b\d+)\s+grad\b", r"\1 Grad", cleaned, flags=re.IGNORECASE)
    return cleaned


def _extract_cancel_subject(text: str) -> str | None:
    lowered = text.lower()
    match = re.search(r"(?:lÃƒÂ¶sche|loesch|delete|cancel|streich|entfern)\s+(.*)", lowered)
    if not match:
        return None
    subject = match.group(1)
    subject = re.split(r"\b(aus|vom|von|meinem|meinen|meine|dem|den|die|das|plan|kalender)\b", subject)[0]
    subject = subject.strip(" .,!?:;\"'").strip()
    return subject or None


def _parse_cancel_datetime(text: str) -> tuple[datetime | None, datetime | None]:
    normalized = text.lower()
    now = datetime.utcnow()
    target_date = None
    if "ÃƒÂ¼bermorgen" in normalized or "uebermorgen" in normalized:
        target_date = now.date() + timedelta(days=2)
    elif "morgen" in normalized or "tomorrow" in normalized:
        target_date = now.date() + timedelta(days=1)
    elif "heute" in normalized or "today" in normalized:
        target_date = now.date()

    date_match = re.search(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?\b", normalized)
    if date_match:
        day = int(date_match.group(1))
        month = int(date_match.group(2))
        year = int(date_match.group(3)) if date_match.group(3) else now.year
        if year < 100:
            year += 2000
        try:
            target_date = datetime(year, month, day).date()
        except ValueError:
            target_date = target_date

    time_match = re.search(r"\b([01]?\d|2[0-3])(?:[:.](\d{2}))?\s*uhr?\b", normalized)
    if not time_match:
        time_match = re.search(r"\bum\s+([01]?\d|2[0-3])(?:[:.](\d{2}))?\b", normalized)
    target_time = None
    if time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2) or 0)
        target_time = (hour, minute)

    if not target_date and target_time:
        target_date = now.date()

    if not target_date:
        return None, None

    if target_time:
        start = datetime.combine(target_date, datetime.min.time()).replace(hour=target_time[0], minute=target_time[1])
        return start - timedelta(minutes=90), start + timedelta(minutes=90)
    start = datetime.combine(target_date, datetime.min.time())
    return start, start + timedelta(days=1)


def _find_cancel_event(
    tool: CalendarTool,
    text: str,
    *,
    fallback_days: int = 7,
) -> tuple[object | None, str | None]:
    subject = _extract_cancel_subject(text)
    window_start, window_end = _parse_cancel_datetime(text)
    if not window_start or not window_end:
        window_start = datetime.utcnow()
        window_end = window_start + timedelta(days=fallback_days)
    events = tool.list(window_start.isoformat() + "Z", window_end.isoformat() + "Z")
    if not events:
        return None, subject

    filtered = events
    if subject:
        subject_tokens = [token for token in re.split(r"\s+", subject) if token]
        def score(event):
            title = event.title.lower()
            return sum(1 for token in subject_tokens if token in title)
        scored = [(score(event), event) for event in events]
        filtered = [event for score_value, event in scored if score_value > 0]
        if not filtered:
            return None, subject
        if len(filtered) > 1 and window_start and window_end and (window_end - window_start) <= timedelta(hours=4):
            def distance(event):
                try:
                    start = datetime.fromisoformat(event.start.replace("Z", "+00:00")).replace(tzinfo=None)
                except ValueError:
                    return timedelta.max
                target = window_start + (window_end - window_start) / 2
                return abs(start - target)
            filtered.sort(key=distance)
    if len(filtered) == 1:
        return filtered[0], subject
    return None, subject


def _maybe_attach_smalltalk(
    session: Session,
    user: models.User,
    payload: dict,
    task: models.Task,
    language_code: str | None = None,
) -> None:
    mode = payload.get("mode", "normal")
    channel = payload.get("channel")
    if channel in {"voice", "alexa"}:
        return
    user_pref = (
        session.query(models.Setting)
        .filter(models.Setting.key == "smalltalk_enabled")
        .first()
    )
    pref_enabled = user_pref.value.lower() == "true" if user_pref else False
    work_style = get_or_create_work_style(session, user.id)
    open_incidents = session.query(models.Incident).count()
    critical_tasks = count_critical_tasks(session)
    last_log = (
        session.query(models.SmalltalkLog)
        .filter(models.SmalltalkLog.user_id == user.id)
        .order_by(models.SmalltalkLog.created_at.desc())
        .first()
    )
    context = build_context(
        mode=mode,
        user_preference=pref_enabled,
        open_critical_tasks=critical_tasks,
        open_incidents=open_incidents,
        last_smalltalk_at=last_log.created_at if last_log else None,
        interruption_tolerance=work_style.interruption_tolerance,
    )
    decision = evaluate_social_context(context)
    language = language_code or payload.get("response_language") or payload.get("language")
    response = generate_smalltalk(decision, mode, language)
    if not response:
        return

    log_entry = models.SmalltalkLog(
        user_id=user.id,
        decision=decision,
        style=response.style,
        text=response.text,
        confidence=response.confidence,
        reason=response.reason,
    )
    session.add(log_entry)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"smalltalk:{decision}",
            path="/assistant-command",
            method="SMALLTALK",
        )
    )
    if task.report_md:
        task.report_md += f"\n\n# Smalltalk\n{response.text}"


def _snapshot_work_style(profile: models.WorkStyleProfile) -> dict:
    return {
        "preferred_response_speed": profile.preferred_response_speed,
        "meeting_density_preference": profile.meeting_density_preference,
        "deep_work_blocks": profile.deep_work_blocks,
        "deep_work_block_length": profile.deep_work_block_length,
        "decision_style": profile.decision_style,
        "language_preference_json": profile.language_preference_json,
        "interruption_tolerance": profile.interruption_tolerance,
    }


def _approval_task(
    session: Session,
    user: models.User,
    description: str,
    goal_payload: dict,
    summary: str,
    approval_id: int,
) -> models.Task:
    task = models.Task(
        name="assistant_command",
        description=description,
        goal_type="assistant_command",
        goal_payload=goal_payload,
        report_md=(
            f"# Summary\n{summary}\n\n# Actions\n- {description}\n\n# Results\n- Approval requested\n\n"
            "# Recommendations\nApprove to continue."
        ),
        confirmed=False,
    )
    session.add(task)
    session.flush()
    run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
    session.add(run)
    _mission_update_for_task(session, user.id, task, status="awaiting_approval", blocker=f"approval:{approval_id}")
    create_hud_card(
        session,
        user.id,
        "task_status",
        {"task_id": task.id, "status": "needs_human"},
        priority=60,
    )
    event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human", "approval_id": approval_id})
    return task


def _policy_denied_task(
    session: Session,
    user: models.User,
    description: str,
    goal_payload: dict,
    reason: str | None,
) -> models.Task:
    summary = reason or "Action denied by autonomy policy."
    task = models.Task(
        name="assistant_command",
        description=description,
        goal_type="assistant_command",
        goal_payload=goal_payload,
        report_md=(
            f"# Summary\n{summary}\n\n# Actions\n- {description}\n\n# Results\n- Blocked by policy\n\n"
            "# Recommendations\nAdjust autonomy policy or confirm manually."
        ),
        confirmed=False,
    )
    session.add(task)
    session.flush()
    run = models.TaskRun(task_id=task.id, status=models.TaskStatus.NEEDS_HUMAN)
    session.add(run)
    _mission_update_for_task(session, user.id, task, status="blocked", blocker=summary)
    create_hud_card(
        session,
        user.id,
        "task_status",
        {"task_id": task.id, "status": "needs_human"},
        priority=60,
    )
    event_bus.publish("new_task", {"task_id": task.id, "status": "needs_human"})
    return task

def _auto_research_context(session: Session, user_id: int, text: str) -> str | None:
    if not _auto_research_enabled():
        return None
    if not _should_auto_research(text):
        return None
    try:
        fetcher = research.WebFetcher()
        _sources, summary_md = research.run_research(text, fetcher)
        if not summary_md:
            return None
        content = summary_md.strip()
        if len(content) > 2000:
            content = content[:2000].rstrip() + "..."
        memory = models.MemoryItem(
            user_id=user_id,
            type=models.MemoryType.SEMANTIC,
            content=f"Research: {text}\n\n{content}",
            source="auto_research",
            tags=["research", "auto", "web"],
            importance=models.MemoryImportance.NORMAL,
            last_accessed_at=datetime.utcnow(),
            access_count=1,
        )
        session.add(memory)
        return content
    except Exception:
        return None


def _auto_research_enabled() -> bool:
    return os.getenv("JARVIS_AUTO_RESEARCH", "false").strip().lower() in {"1", "true", "yes", "on"}


def _should_auto_research(text: str) -> bool:
    normalized = text.lower().strip()
    triggers = (
        "was ist",
        "wer ist",
        "wann",
        "wo",
        "wie viele",
        "wie hoch",
        "aktuell",
        "stand",
        "latest",
        "current",
        "today",
        "news",
    )
    return any(trigger in normalized for trigger in triggers) or normalized.endswith("?")


def _is_self_knowledge_query(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    triggers = (
        "was weisst du ueber mich",
        "was weisst du von mir",
        "was weisst du bereits ueber mich",
        "was hast du ueber mich gelernt",
        "was hast du von mir gelernt",
        "what do you know about me",
        "what have you learned about me",
        "tell me what you know about me",
    )
    if any(trigger in normalized for trigger in triggers):
        return True
    if re.search(r"\bwhat\b.*\bknow\b.*\babout me\b", normalized):
        return True
    if re.search(r"\bwas\b.*\bweisst?\b.*\b(ueber mich|von mir)\b", normalized):
        return True
    return False


def _is_profile_completion_request(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    patterns = (
        r"\bvervollstaendig\w*\b.*\b(nutzer)?profil\b",
        r"\bprofil\b.*\bvervollstaendig\w*\b",
        r"\bkomplettier\w*\b.*\bprofil\b",
        r"\bcomplete\b.*\b(user )?profile\b",
        r"\bfill\b.*\bprofile\b",
    )
    return any(re.search(pattern, normalized) for pattern in patterns)


def _is_profile_related_request(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    profile_terms = (
        "profil",
        "nutzerprofil",
        "user profile",
        "profile",
        "persoenlichkeitsprofil",
        "personality profile",
    )
    profile_actions = (
        "vervollstaend",
        "komplett",
        "complete",
        "update",
        "aktualisier",
        "improve",
        "optimi",
        "lernen",
        "kennenlernen",
        "know me",
    )
    return any(term in normalized for term in profile_terms) and any(action in normalized for action in profile_actions)


def _build_profile_completion_response(session: Session, user: models.User, language_code: str | None) -> str:
    prompt = personal_profile.get_onboarding_prompt(session, user.id, max_questions=1)
    if prompt.get("completed"):
        if (language_code or "de").lower().startswith("de"):
            return "Dein Nutzerprofil ist bereits vollstaendig."
        return "Your user profile is already complete."
    score = int(prompt.get("completeness_score") or 0)
    questions = prompt.get("questions") or []
    if (language_code or "de").lower().startswith("de"):
        lines = [f"Alles klar, wir vervollstaendigen jetzt dein Profil ({score}% vollstaendig)."]
        for idx, item in enumerate(questions, start=1):
            q = str(item.get("question") or "").strip()
            if q:
                lines.append(f"{idx}. {q}")
        return "\n".join(lines)
    lines = [f"Great, let's complete your profile now ({score}% complete)."]
    for idx, item in enumerate(questions, start=1):
        q = str(item.get("question") or "").strip()
        if q:
            lines.append(f"{idx}. {q}")
    return "\n".join(lines)


def _looks_like_explicit_command_text(text: str | None) -> bool:
    normalized = _normalize_user_text(text)
    if not normalized:
        return False
    starters = (
        "jarvis", "mach", "mache", "tu", "erstell", "create", "find", "suche", "open", "oeffne",
        "send", "schick", "sende", "draft", "entwurf", "analys", "optimi", "starte", "run", "zeige", "summar",
        "reply", "antworte", "check", "pruef", "bitte", "kannst du", "can you", "could you",
    )
    return any(normalized.startswith(prefix) for prefix in starters)


def _try_consume_profile_onboarding_answer(
    session: Session,
    user: models.User,
    text: str,
    language_code: str | None,
    *,
    force: bool = False,
) -> str | None:
    if _looks_like_operational_followup(text):
        return None
    if not force and (_is_profile_completion_request(text) or _is_profile_related_request(text)):
        return None
    if not force and _looks_like_explicit_command_text(text):
        return None
    if not force and not _looks_like_profile_answer_text(text):
        return None
    prompt = personal_profile.get_onboarding_prompt(session, user.id, max_questions=1)
    questions = prompt.get("questions") or []
    question = questions[0] if questions else None
    if not question:
        return None
    question_id = str(question.get("id") or "").strip()
    if not question_id:
        return None
    answer = (text or "").strip()
    if len(answer) < 2:
        return None
    try:
        personal_profile.answer_onboarding_question(session, user.id, question_id, answer)
    except ValueError:
        return None
    next_prompt = personal_profile.get_onboarding_prompt(session, user.id, max_questions=1)
    score = int(next_prompt.get("completeness_score") or 0)
    if next_prompt.get("completed"):
        if (language_code or "de").lower().startswith("de"):
            return f"Danke, gespeichert. Dein Profil ist jetzt vollstaendig ({score}%)."
        return f"Thanks, saved. Your profile is now complete ({score}%)."
    next_questions = next_prompt.get("questions") or []
    next_question = str(next_questions[0].get("question") or "").strip() if next_questions else ""
    if (language_code or "de").lower().startswith("de"):
        if next_question:
            return f"Danke, gespeichert. Naechste Frage: {next_question}"
        return f"Danke, gespeichert. Wir sind jetzt bei {score}%."
    if next_question:
        return f"Thanks, saved. Next question: {next_question}"
    return f"Thanks, saved. We are now at {score}%."


def _looks_like_profile_answer_text(text: str | None) -> bool:
    normalized = _normalize_user_text(text)
    if not normalized or len(normalized) < 20:
        return False
    markers = ("ich ", " ich", "mein ", "meine ", "my ", "i ")
    return any(marker in normalized for marker in markers)


def _looks_like_operational_followup(text: str | None) -> bool:
    normalized = _normalize_user_text(text)
    if not normalized:
        return False
    cues = (
        "so schnell wie moeglich",
        "asap",
        "integration",
        "connector",
        "schnittstelle",
        "anbindung",
        "wetter",
        "weather",
        "kalender",
        "calendar",
        "email",
        "mail",
        "task",
        "aufgabe",
        "automatisch",
        "automate",
    )
    return any(cue in normalized for cue in cues)


def _rewrite_generic_profile_reply(text: str | None, response_text: str | None, language_code: str | None) -> str | None:
    if not response_text:
        return response_text
    normalized_text = _normalize_user_text(text)
    normalized_reply = _normalize_user_text(response_text)
    if re.search(r"\bich will\b.*\bnaechsten?\b.*\btagen?\b", normalized_text):
        if "hallo! wobei kann ich dir helfen" in normalized_reply or "hi! how can i help" in normalized_reply:
            if (language_code or "de").lower().startswith("de"):
                return "Danke, gespeichert. Naechste Frage: Was blockiert dich dabei aktuell am staerksten?"
            return "Thanks, saved. Next question: What currently blocks you the most?"
    return response_text


def _build_self_knowledge_response(session: Session, user: models.User, language_code: str | None) -> str:
    profile = personal_profile.get_profile(session, user.id)
    onboarding_prompt = personal_profile.get_onboarding_prompt(session, user.id, max_questions=1)
    completeness_score = int(onboarding_prompt.get("completeness_score") or 0)
    projects = []
    for item in profile.get("core_projects_json") or []:
        if isinstance(item, dict):
            name = str(item.get("name") or item.get("project") or "").strip()
        else:
            name = str(item).strip()
        if name:
            projects.append(name)
    risk = (profile.get("risk_profile_json") or {}).get("financial_risk")
    peak_time = (profile.get("productivity_pattern_json") or {}).get("sharpest_time")

    semantic_memories = (
        session.query(models.MemoryItem)
        .filter(models.MemoryItem.user_id == user.id)
        .filter(models.MemoryItem.type == models.MemoryType.SEMANTIC)
        .order_by(models.MemoryItem.created_at.desc())
        .limit(50)
        .all()
    )
    personal_memories = []
    for row in semantic_memories:
        tags = row.tags or []
        if isinstance(tags, list) and "personal" in tags:
            personal_memories.append(row)
        if len(personal_memories) >= 5:
            break
    memory_lines = []
    for row in personal_memories:
        content = (row.content or "").strip()
        if content and content not in memory_lines:
            memory_lines.append(content)

    has_profile_data = bool(projects or risk or peak_time or memory_lines)
    if (language_code or "de").lower().startswith("de"):
        if not has_profile_data:
            return "Ich habe aktuell noch kein belastbares Profilwissen gespeichert. Lass uns mit den Onboarding-Fragen starten."
        lines = ["Das habe ich bereits ueber dich gespeichert:"]
        if projects:
            lines.append(f"- Kernprojekte: {', '.join(projects[:6])}")
        if risk:
            lines.append(f"- Risikoprofil: {risk}")
        if peak_time:
            lines.append(f"- Produktive Tageszeit: {peak_time}")
        if memory_lines:
            lines.append("- Weitere gemerkte Fakten:")
            for item in memory_lines[:3]:
                lines.append(f"  - {item}")
        if not onboarding_prompt.get("completed") and completeness_score < 85:
            questions = onboarding_prompt.get("questions") or []
            if questions:
                next_question = str(questions[0].get("question") or "").strip()
                if next_question:
                    lines.append(f"- Damit ich dich besser verstehe ({completeness_score}% vollstaendig): {next_question}")
        return "\n".join(lines)

    if not has_profile_data:
        return "I do not have reliable profile knowledge stored yet. Let's start with onboarding questions."
    lines = ["This is what I currently have stored about you:"]
    if projects:
        lines.append(f"- Core projects: {', '.join(projects[:6])}")
    if risk:
        lines.append(f"- Risk profile: {risk}")
    if peak_time:
        lines.append(f"- Productive time of day: {peak_time}")
    if memory_lines:
        lines.append("- Additional remembered facts:")
        for item in memory_lines[:3]:
            lines.append(f"  - {item}")
    if not onboarding_prompt.get("completed") and completeness_score < 85:
        questions = onboarding_prompt.get("questions") or []
        if questions:
            next_question = str(questions[0].get("question") or "").strip()
            if next_question:
                lines.append(f"- To improve my understanding ({completeness_score}% complete): {next_question}")
    return "\n".join(lines)


def _answer_guarantee_fallback(
    session: Session,
    user: models.User,
    text: str | None,
    language_code: str | None,
) -> str | None:
    language = (language_code or "de").split("-", 1)[0].lower()
    latest_world = (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user.id)
        .order_by(models.WorldStateSnapshot.ts.desc())
        .first()
    )
    if _query_mentions_email(text):
        google_connected = (
            session.query(models.OAuthAccount)
            .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
            .first()
            is not None
        )
        if latest_world and isinstance(latest_world.comms_summary_json, dict):
            unread_total = latest_world.comms_summary_json.get("unread_total")
            if unread_total is not None:
                if language == "de":
                    return f"Aktuell sehe ich {int(unread_total)} ungelesene Mails. Soll ich die Top-3 priorisieren?"
                return f"I currently see {int(unread_total)} unread emails. Want me to prioritize the top 3?"
        if language == "de":
            return (
                "Ich kann dir dazu direkt helfen, brauche dafuer aber den Google-Connector. "
                "Sobald verbunden, kann ich Inbox/Threads sofort zusammenfassen."
                if not google_connected
                else "Ich habe gerade keine Mail-Zusammenfassung im World-Model. Soll ich jetzt ein Mail-Indexing starten?"
            )
        return (
            "I can answer that directly, but I need the Google connector. "
            "Once connected, I can summarize inbox and threads immediately."
            if not google_connected
            else "I currently have no email summary in the world model. Should I start email indexing now?"
        )

    if _query_mentions_weather(text):
        location = (
            session.query(models.UserLocation)
            .filter(models.UserLocation.user_id == user.id)
            .first()
        )
        if not location:
            return (
                "Ich habe noch keinen Standort von dir. Gib mir einen Standort, dann beantworte ich Wetterfragen direkt."
                if language == "de"
                else "I don't have your location yet. Share one location and I can answer weather questions directly."
            )

    if _query_mentions_location(text):
        location = (
            session.query(models.UserLocation)
            .filter(models.UserLocation.user_id == user.id)
            .first()
        )
        if location:
            if language == "de":
                return f"Dein letzter Standort ist bei {location.latitude:.5f}, {location.longitude:.5f}."
            return f"Your latest location is around {location.latitude:.5f}, {location.longitude:.5f}."

    if _query_mentions_calendar(text):
        if latest_world and isinstance(latest_world.next_events_json, list) and latest_world.next_events_json:
            next_event = latest_world.next_events_json[0] if isinstance(latest_world.next_events_json[0], dict) else {}
            title = str(next_event.get("title") or "Event").strip()
            start = str(next_event.get("start") or next_event.get("start_time") or "").strip()
            if language == "de":
                return f"Naechster Kalenderpunkt: {title}" + (f" um {start}." if start else ".")
            return f"Next calendar item: {title}" + (f" at {start}." if start else ".")
        if language == "de":
            return "Ich habe gerade keinen Kalender-Snapshot. Soll ich den Kalender jetzt synchronisieren?"
        return "I currently have no calendar snapshot. Should I sync calendar now?"

    if _query_mentions_task(text):
        open_statuses = {
            models.TaskStatus.PENDING,
            models.TaskStatus.RUNNING,
            models.TaskStatus.NEEDS_HUMAN,
            models.TaskStatus.AWAITING_APPROVAL,
        }
        open_count = (
            session.query(models.TaskRun)
            .filter(models.TaskRun.status.in_(list(open_statuses)))
            .count()
        )
        if language == "de":
            return f"Derzeit sehe ich {open_count} offene Task-Runs. Soll ich die wichtigsten zusammenfassen?"
        return f"I currently see {open_count} open task runs. Want a quick priority summary?"

    if latest_world and isinstance(latest_world.derived_risks_json, list) and latest_world.derived_risks_json:
        top_risk = str(latest_world.derived_risks_json[0]).strip()
        if top_risk:
            if language == "de":
                return f"Derzeit auffaellig im World-Model: {top_risk}. Soll ich direkt eine Handlung empfehlen?"
            return f"Current world-model risk signal: {top_risk}. Want me to recommend an action?"
    return None


def _integration_setup_response(text: str | None, language_code: str | None) -> str | None:
    if not text:
        return None
    normalized = _normalize_user_text(text)
    integration_terms = ("integration", "connector", "schnittstelle", "anbindung", "verbind", "connect")
    setup_terms = ("erstell", "baue", "richte", "setup", "set up", "einrichten", "konfigurier", "configure")
    if not any(term in normalized for term in integration_terms):
        return None
    if not (any(term in normalized for term in setup_terms) or _looks_like_action_request(text)):
        return None
    is_german = (language_code or "de").lower().startswith("de")
    if _query_mentions_weather(text):
        if is_german:
            return (
                "Verstanden. Wetter ist bereits als Live-Quelle verfuegbar. "
                "Ich richte es jetzt fuer dich ein: teile einen Standard-Ort (z. B. Berlin) oder gib Standortzugriff frei, "
                "dann beantworte ich Wetterfragen direkt ohne weitere Profilfragen."
            )
        return (
            "Understood. Weather is already available as a live source. "
            "I will set it up now: share a default location (for example Berlin) or enable location access, "
            "then I can answer weather requests directly without profile follow-up."
        )
    if is_german:
        return (
            "Verstanden. Ich uebernehme die Integration. "
            "Nenne mir den Zieldienst und welche konkrete Aktion danach automatisch laufen soll."
        )
    return (
        "Understood. I will handle the integration. "
        "Tell me the target service and the exact action you want automated afterwards."
    )


def _query_mentions_weather(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    triggers = (
        "wetter", "temperatur", "regen", "sonne", "wind", "vorhersage", "sturm",
        "weather", "temperature", "rain", "sun", "wind", "forecast", "storm", "feels like",
    )
    return any(trigger in normalized for trigger in triggers)


def _query_mentions_location(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    triggers = (
        "standort", "location", "adresse", "address", "position", "koordinat", "koord",
        "gps", "lat", "lon", "longitude", "latitude", "wo bin ich", "where am i",
    )
    return any(trigger in normalized for trigger in triggers)


def _query_mentions_email(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    triggers = (
        "email", "e-mail", "mail", "posteingang", "inbox", "gmail", "nachricht", "nachrichten",
        "mailbox", "mails", "emails",
    )
    return any(trigger in normalized for trigger in triggers)


def _query_mentions_calendar(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    triggers = (
        "kalender",
        "calendar",
        "termin",
        "meeting",
        "agenda",
        "event",
        "events",
    )
    return any(trigger in normalized for trigger in triggers)


def _query_mentions_task(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    triggers = (
        "task",
        "aufgabe",
        "todo",
        "to-do",
        "offen",
        "open tasks",
    )
    return any(trigger in normalized for trigger in triggers)


def _implicit_pattern_key(user_id: int, pattern: str) -> str:
    safe = re.sub(r"[^a-z0-9_\\-]", "_", (pattern or "").strip().lower())
    return f"assistant_implicit_pattern:{user_id}:{safe}"


def _implicit_pattern_policy_key(user_id: int, pattern: str) -> str:
    safe = re.sub(r"[^a-z0-9_\\-]", "_", (pattern or "").strip().lower())
    return f"assistant_implicit_policy:{user_id}:{safe}"


def _implicit_pattern_policy_stats_key(user_id: int, pattern: str) -> str:
    safe = re.sub(r"[^a-z0-9_\\-]", "_", (pattern or "").strip().lower())
    return f"assistant_implicit_policy_stats:{user_id}:{safe}"


def _implicit_pattern_policy_daily_key(user_id: int, pattern: str) -> str:
    safe = re.sub(r"[^a-z0-9_\\-]", "_", (pattern or "").strip().lower())
    return f"assistant_implicit_policy_daily:{user_id}:{safe}"


def _clarification_stats_key(user_id: int) -> str:
    return f"assistant_clarification_stats:{int(user_id)}"


def _record_clarification_kind(session: Session, user_id: int, kind: str) -> None:
    normalized_kind = str(kind or "").strip().lower() or "generic"
    key = _clarification_stats_key(user_id)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    data: dict[str, int] = {}
    if row and row.value:
        try:
            parsed = json.loads(row.value)
            if isinstance(parsed, dict):
                data = {str(k): int(v or 0) for k, v in parsed.items()}
        except Exception:
            data = {}
    data[normalized_kind] = int(data.get(normalized_kind, 0) or 0) + 1
    encoded = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    if row:
        row.value = encoded
        session.add(row)
    else:
        session.add(models.Setting(key=key, value=encoded))


def _load_clarification_stats(session: Session, user_id: int) -> dict[str, int]:
    key = _clarification_stats_key(user_id)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row or not row.value:
        return {}
    try:
        parsed = json.loads(row.value)
    except Exception:
        return {}
    if not isinstance(parsed, dict):
        return {}
    stats: dict[str, int] = {}
    for raw_key, raw_value in parsed.items():
        key_norm = str(raw_key or "").strip().lower()
        if not key_norm:
            continue
        try:
            stats[key_norm] = int(raw_value or 0)
        except Exception:
            stats[key_norm] = 0
    return stats


def _apply_clarification_confidence_bias(session: Session, user_id: int, intent) -> float:
    if not intent:
        return 0.0
    stats = _load_clarification_stats(session, user_id)
    if not stats:
        return 0.0
    total = sum(max(0, int(value or 0)) for value in stats.values())
    if total < 6:
        return 0.0
    if intent.intent == "create_followup":
        uncertainty = int(stats.get("uncertain_followup", 0) or 0)
        task_like = int(stats.get("task_followup", 0) or 0)
        generic = int(stats.get("generic", 0) or 0)
        if uncertainty >= 3:
            return -0.12
        if (uncertainty + task_like + generic) >= 6:
            return -0.07
    if int(stats.get("generic", 0) or 0) >= 8:
        return -0.05
    return 0.0


def _load_implicit_pattern_feedback_counts(session: Session, user_id: int, pattern: str | None) -> tuple[int, int]:
    pattern_norm = str(pattern or "").strip().lower()
    if not pattern_norm:
        return (0, 0)
    key = _implicit_pattern_key(user_id, pattern_norm)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row or not row.value:
        return (0, 0)
    try:
        parsed = json.loads(row.value)
        if isinstance(parsed, dict):
            success = int(parsed.get("success", 0) or 0)
            failure = int(parsed.get("failure", 0) or 0)
            return (max(0, success), max(0, failure))
    except Exception:
        pass
    return (0, 0)


def _should_force_adaptive_ask(session: Session, user_id: int, intent, clarification_delta: float) -> bool:
    if not intent or not getattr(intent, "implicit_pattern", None):
        return False
    if not runtime_bool(session, "JARVIS_ADAPTIVE_POLICY_ENABLED", True):
        return False
    delta_threshold = runtime_float(
        session,
        "JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD",
        -0.1,
        min_value=-1.0,
        max_value=0.0,
    )
    if float(clarification_delta or 0.0) > float(delta_threshold):
        return False
    success, failure = _load_implicit_pattern_feedback_counts(session, user_id, intent.implicit_pattern)
    total = int(success + failure)
    score = int(success - failure)
    relax_min_total = runtime_int(
        session,
        "JARVIS_ADAPTIVE_POLICY_RELAX_MIN_TOTAL",
        6,
        min_value=1,
        max_value=1000,
    )
    relax_min_success = runtime_int(
        session,
        "JARVIS_ADAPTIVE_POLICY_RELAX_MIN_SUCCESS",
        6,
        min_value=1,
        max_value=1000,
    )
    relax_max_failure = runtime_int(
        session,
        "JARVIS_ADAPTIVE_POLICY_RELAX_MAX_FAILURE",
        1,
        min_value=0,
        max_value=1000,
    )
    relax_min_score = runtime_int(
        session,
        "JARVIS_ADAPTIVE_POLICY_RELAX_MIN_SCORE",
        5,
        min_value=0,
        max_value=1000,
    )
    # Hysteresis: if this pattern has shown stable positive outcomes, stop adaptive ask forcing.
    if (
        total >= relax_min_total
        and success >= relax_min_success
        and failure <= relax_max_failure
        and score >= relax_min_score
    ):
        return False
    return True


def _record_implicit_policy_hit(session: Session, user_id: int, pattern: str | None, kind: str) -> None:
    safe = re.sub(r"[^a-z0-9_\\-]", "_", (pattern or "").strip().lower())
    if not safe:
        return
    normalized_kind = str(kind or "").strip().lower()
    if normalized_kind not in {"ask_forced", "off_blocked", "uncertain_forced_ask", "adaptive_forced_ask"}:
        return
    key = _implicit_pattern_policy_stats_key(user_id, safe)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    data = {"ask_forced": 0, "off_blocked": 0, "uncertain_forced_ask": 0, "adaptive_forced_ask": 0}
    if row and row.value:
        try:
            parsed = json.loads(row.value)
            if isinstance(parsed, dict):
                data["ask_forced"] = int(parsed.get("ask_forced", 0) or 0)
                data["off_blocked"] = int(parsed.get("off_blocked", 0) or 0)
                data["uncertain_forced_ask"] = int(parsed.get("uncertain_forced_ask", 0) or 0)
                data["adaptive_forced_ask"] = int(parsed.get("adaptive_forced_ask", 0) or 0)
        except Exception:
            data = {"ask_forced": 0, "off_blocked": 0, "uncertain_forced_ask": 0, "adaptive_forced_ask": 0}
    data[normalized_kind] += 1
    encoded = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    if row:
        row.value = encoded
        session.add(row)
    else:
        session.add(models.Setting(key=key, value=encoded))

    daily_key = _implicit_pattern_policy_daily_key(user_id, safe)
    daily_row = session.query(models.Setting).filter(models.Setting.key == daily_key).first()
    daily_data: dict[str, dict[str, int]] = {}
    if daily_row and daily_row.value:
        try:
            parsed_daily = json.loads(daily_row.value)
            if isinstance(parsed_daily, dict):
                for date_key, payload in parsed_daily.items():
                    if not isinstance(payload, dict):
                        continue
                    daily_data[str(date_key)] = {
                        "ask_forced": int(payload.get("ask_forced", 0) or 0),
                        "off_blocked": int(payload.get("off_blocked", 0) or 0),
                        "uncertain_forced_ask": int(payload.get("uncertain_forced_ask", 0) or 0),
                        "adaptive_forced_ask": int(payload.get("adaptive_forced_ask", 0) or 0),
                    }
        except Exception:
            daily_data = {}
    today = datetime.utcnow().date().isoformat()
    today_bucket = daily_data.get(
        today,
        {"ask_forced": 0, "off_blocked": 0, "uncertain_forced_ask": 0, "adaptive_forced_ask": 0},
    )
    today_bucket[normalized_kind] = int(today_bucket.get(normalized_kind, 0) or 0) + 1
    daily_data[today] = {
        "ask_forced": int(today_bucket.get("ask_forced", 0) or 0),
        "off_blocked": int(today_bucket.get("off_blocked", 0) or 0),
        "uncertain_forced_ask": int(today_bucket.get("uncertain_forced_ask", 0) or 0),
        "adaptive_forced_ask": int(today_bucket.get("adaptive_forced_ask", 0) or 0),
    }
    # Keep at most the latest 30 daily buckets.
    sorted_days = sorted(daily_data.keys(), reverse=True)
    trimmed = {
        day: daily_data[day]
        for day in sorted_days[:30]
    }
    daily_encoded = json.dumps(trimmed, separators=(",", ":"), ensure_ascii=True)
    if daily_row:
        daily_row.value = daily_encoded
        session.add(daily_row)
    else:
        session.add(models.Setting(key=daily_key, value=daily_encoded))


def _load_implicit_pattern_policy(session: Session, user_id: int, pattern: str | None) -> str:
    safe = re.sub(r"[^a-z0-9_\\-]", "_", (pattern or "").strip().lower())
    if not safe:
        return "auto"
    key = _implicit_pattern_policy_key(user_id, safe)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row or not row.value:
        return "auto"
    policy = str(row.value).strip().lower()
    if policy not in {"auto", "ask", "off"}:
        return "auto"
    return policy


def _implicit_policy_report_note(intent, policy: str) -> str | None:
    if not intent or not getattr(intent, "implicit_pattern", None):
        return None
    policy_normalized = str(policy or "").strip().lower()
    if policy_normalized not in {"ask", "uncertain_ask", "adaptive_ask"}:
        return None
    pattern = str(intent.implicit_pattern).strip().lower()
    if policy_normalized == "uncertain_ask":
        return f"Implicit pattern '{pattern}' switched to ask-first due to uncertain user wording."
    if policy_normalized == "adaptive_ask":
        return f"Implicit pattern '{pattern}' switched to ask-first due to repeated clarification history."
    return f"Implicit pattern '{pattern}' forced ask-first behavior."


def _has_implicit_uncertainty_markers(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    markers = (
        "vielleicht",
        "eventuell",
        "eher",
        "unsicher",
        "maybe",
        "perhaps",
        "not sure",
    )
    return any(marker in normalized for marker in markers)


def _is_pc_implicit_auto_low_risk(action: str, params: dict | None) -> bool:
    action_norm = str(action or "").strip().lower()
    if action_norm not in PC_IMPLICIT_AUTO_LOW_RISK_ACTIONS:
        return False
    if action_norm == "open_url":
        url = str((params or {}).get("url") or "").strip().lower()
        return url.startswith("https://")
    return True


def _apply_implicit_confidence_bias(session: Session, user_id: int, intent) -> float:
    pattern = str(intent.implicit_pattern or "").strip().lower()
    if not pattern:
        return float(intent.confidence)
    key = _implicit_pattern_key(user_id, pattern)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    data = {"success": 0, "failure": 0}
    if row and row.value:
        try:
            parsed = json.loads(row.value)
            if isinstance(parsed, dict):
                data["success"] = int(parsed.get("success", 0) or 0)
                data["failure"] = int(parsed.get("failure", 0) or 0)
        except Exception:
            pass
    score = data["success"] - data["failure"]
    delta = max(-0.15, min(0.18, 0.03 * score))
    return max(0.0, min(1.0, float(intent.confidence) + delta))


def _record_implicit_pattern_feedback(
    session: Session,
    user_id: int,
    pattern: str | None,
    *,
    success: bool,
) -> None:
    if not pattern:
        return
    key = _implicit_pattern_key(user_id, pattern)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    data = {"success": 0, "failure": 0}
    if row and row.value:
        try:
            parsed = json.loads(row.value)
            if isinstance(parsed, dict):
                data["success"] = int(parsed.get("success", 0) or 0)
                data["failure"] = int(parsed.get("failure", 0) or 0)
        except Exception:
            data = {"success": 0, "failure": 0}
    if success:
        data["success"] += 1
    else:
        data["failure"] += 1
    encoded = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    if row:
        row.value = encoded
        session.add(row)
        return
    session.add(models.Setting(key=key, value=encoded))


def _is_system_readiness_query(text: str | None) -> bool:
    normalized = _normalize_user_text(text)
    if not normalized:
        return False
    cues = (
        "systemstatus",
        "system status",
        "readiness",
        "bereit",
        "einsatzbereit",
        "was fehlt",
        "what is missing",
        "setup status",
    )
    return any(cue in normalized for cue in cues)


def _is_proactive_loop_query(text: str | None) -> bool:
    normalized = _normalize_user_text(text)
    if not normalized:
        return False
    cues = (
        "proaktive loop",
        "proactive loop",
        "proaktiv",
        "naechste beste aktion",
        "next best action",
        "was sollte ich als naechstes tun",
        "was soll ich als naechstes tun",
        "run proactive",
    )
    return any(cue in normalized for cue in cues)


def _operational_awareness_key(user_id: int) -> str:
    return f"{OPERATIONAL_AWARENESS_PREFIX}{int(user_id)}"


def _load_operational_awareness(session: Session, user_id: int) -> dict[str, object] | None:
    row = session.query(models.Setting).filter(models.Setting.key == _operational_awareness_key(user_id)).first()
    if not row or not row.value:
        return None
    try:
        payload = json.loads(row.value)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def _save_operational_awareness(session: Session, user_id: int, payload: dict[str, object]) -> None:
    key = _operational_awareness_key(user_id)
    encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = encoded
        session.add(row)
        return
    session.add(models.Setting(key=key, value=encoded))


def _refresh_operational_awareness(
    session: Session,
    user: models.User,
    *,
    language_code: str | None = None,
    force: bool = False,
) -> None:
    try:
        now_ts = int(time.time())
        ttl_seconds = max(30, min(900, runtime_int(session, "JARVIS_OPERATIONAL_AWARENESS_TTL_SECONDS", 120)))
        cached = _load_operational_awareness(session, user.id)
        if not force and isinstance(cached, dict):
            updated = int(cached.get("updated_at_unix", 0) or 0)
            if updated and (now_ts - updated) < ttl_seconds:
                return

        _, _, missing_keys = _build_system_readiness_report(session, user, language_code)
        pending_approvals = (
            session.query(models.ApprovalRequest)
            .filter(
                models.ApprovalRequest.user_id == user.id,
                models.ApprovalRequest.status == models.ApprovalStatus.PENDING,
            )
            .count()
        )
        open_task_statuses = {
            models.TaskStatus.PENDING,
            models.TaskStatus.RUNNING,
            models.TaskStatus.NEEDS_HUMAN,
            models.TaskStatus.AWAITING_APPROVAL,
        }
        open_task_runs = (
            session.query(models.TaskRun)
            .join(models.Task, models.Task.id == models.TaskRun.task_id)
            .filter(models.TaskRun.status.in_(list(open_task_statuses)))
            .count()
        )
        open_followups = (
            session.query(models.FollowUp)
            .filter(
                models.FollowUp.user_id == user.id,
                models.FollowUp.status == models.FollowUpStatus.OPEN,
            )
            .count()
        )
        latest_world = (
            session.query(models.WorldStateSnapshot)
            .filter(models.WorldStateSnapshot.user_id == user.id)
            .order_by(models.WorldStateSnapshot.ts.desc())
            .first()
        )
        derived_risks = list((latest_world.derived_risks_json or []) if latest_world else [])
        next_events_count = len((latest_world.next_events_json or []) if latest_world else [])
        unread_total = None
        if latest_world and isinstance(latest_world.comms_summary_json, dict):
            raw_unread = latest_world.comms_summary_json.get("unread_total")
            if raw_unread is not None:
                unread_total = int(raw_unread)
        _save_operational_awareness(
            session,
            user.id,
            {
                "updated_at_unix": now_ts,
                "pending_approvals": pending_approvals,
                "open_task_runs": open_task_runs,
                "open_followups": open_followups,
                "missing_capabilities": list(missing_keys),
                "next_events_count": next_events_count,
                "unread_emails": unread_total,
                "world_risks": derived_risks,
            },
        )
    except Exception:
        # Awareness is best-effort and must not block user commands.
        return


def _active_mission_key(user_id: int) -> str:
    return f"{ACTIVE_MISSION_PREFIX}{int(user_id)}"


def _load_active_mission(session: Session, user_id: int) -> dict[str, object] | None:
    row = session.query(models.Setting).filter(models.Setting.key == _active_mission_key(user_id)).first()
    if not row or not row.value:
        return None
    try:
        payload = json.loads(row.value)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def _save_active_mission(session: Session, user_id: int, mission: dict[str, object]) -> None:
    key = _active_mission_key(user_id)
    compact = _compact_active_mission(mission)
    encoded = json.dumps(compact, ensure_ascii=True, separators=(",", ":"))
    if len(encoded) > 255:
        compact["goal_text"] = ""
        encoded = json.dumps(compact, ensure_ascii=True, separators=(",", ":"))
    if len(encoded) > 255:
        compact.pop("blocker", None)
        encoded = json.dumps(compact, ensure_ascii=True, separators=(",", ":"))
    if len(encoded) > 255:
        compact["status"] = str(compact.get("status") or "accepted")[:16]
        compact["phase"] = str(compact.get("phase") or "planning")[:16]
        encoded = json.dumps(compact, ensure_ascii=True, separators=(",", ":"))
    if len(encoded) > 255:
        encoded = encoded[:255]
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = encoded
        session.add(row)
        return
    session.add(models.Setting(key=key, value=encoded))


def _compact_active_mission(mission: dict[str, object]) -> dict[str, object]:
    goal_text = str(mission.get("goal_text") or "").strip()
    blocker = mission.get("blocker")
    compact: dict[str, object] = {
        "mission_id": str(mission.get("mission_id") or "")[:16],
        "goal_text": goal_text[:96],
        "status": str(mission.get("status") or "accepted")[:24],
        "phase": str(mission.get("phase") or "planning")[:24],
        "updated_at_unix": int(mission.get("updated_at_unix") or 0),
        "created_at_unix": int(mission.get("created_at_unix") or 0),
        "last_task_id": mission.get("last_task_id"),
    }
    if blocker is not None:
        compact["blocker"] = str(blocker)[:64]
    return compact


def _mission_id_for_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _maybe_start_action_mission(session: Session, user_id: int, text: str) -> None:
    if not _looks_like_action_request(text):
        return
    now_ts = int(time.time())
    active = _load_active_mission(session, user_id)
    if isinstance(active, dict) and active.get("status") not in {"done", "blocked"}:
        active["updated_at_unix"] = now_ts
        _save_active_mission(session, user_id, active)
        return
    mission = {
        "mission_id": _mission_id_for_text(text),
        "goal_text": text,
        "status": "accepted",
        "phase": "planning",
        "blocker": None,
        "updated_at_unix": now_ts,
        "created_at_unix": now_ts,
        "last_task_id": None,
        "done_criteria": [
            "requested_outcome_delivered",
            "no_pending_blocker",
        ],
    }
    _save_active_mission(session, user_id, mission)


def _mission_update_for_task(
    session: Session,
    user_id: int,
    task: models.Task,
    *,
    status: str,
    blocker: str | None = None,
) -> None:
    goal_payload = task.goal_payload if isinstance(task.goal_payload, dict) else {}
    user_text = str(goal_payload.get("text") or "").strip()
    if not user_text:
        return
    active = _load_active_mission(session, user_id)
    if not isinstance(active, dict):
        _maybe_start_action_mission(session, user_id, user_text)
        active = _load_active_mission(session, user_id)
    if not isinstance(active, dict):
        return
    if str(active.get("goal_text") or "").strip() and str(active.get("goal_text") or "").strip() != user_text:
        return
    now_ts = int(time.time())
    active["status"] = status
    active["phase"] = "execute" if status in {"accepted", "awaiting_approval", "needs_input"} else "complete"
    active["blocker"] = blocker
    active["last_task_id"] = int(task.id)
    active["updated_at_unix"] = now_ts
    _save_active_mission(session, user_id, active)

    mission_payload = dict(goal_payload.get("mission") or {})
    mission_payload.update(
        {
            "mission_id": active.get("mission_id"),
            "status": status,
            "phase": active.get("phase"),
            "blocker": blocker,
            "updated_at_unix": now_ts,
            "done_criteria": active.get("done_criteria"),
        }
    )
    merged_goal_payload = dict(goal_payload)
    merged_goal_payload["mission"] = mission_payload
    task.goal_payload = merged_goal_payload
    session.add(task)


def _infer_mission_status_from_task(session: Session, task: models.Task) -> tuple[str, str | None]:
    latest_run = (
        session.query(models.TaskRun)
        .filter(models.TaskRun.task_id == task.id)
        .order_by(models.TaskRun.id.desc())
        .first()
    )
    description = str(task.description or "").strip().lower()
    if "follow-up required" in description or "follow-up" in description:
        return "needs_input", "followup_required"
    if latest_run and latest_run.status == models.TaskStatus.AWAITING_APPROVAL:
        return "awaiting_approval", "awaiting_approval"
    if latest_run and latest_run.status == models.TaskStatus.NEEDS_HUMAN:
        return "blocked", "needs_human"
    if latest_run and latest_run.status == models.TaskStatus.SUCCESS:
        return "done", None
    return "accepted", None


def _get_or_create_attention_policy(session: Session, user_id: int) -> models.NotificationPolicy:
    policy = (
        session.query(models.NotificationPolicy)
        .filter(models.NotificationPolicy.user_id == user_id)
        .first()
    )
    if policy:
        proactive_attention.ensure_policy_defaults(policy)
        return policy
    policy = models.NotificationPolicy(user_id=user_id)
    proactive_attention.ensure_policy_defaults(policy)
    session.add(policy)
    session.flush()
    return policy


def _run_proactive_attention_loop(
    session: Session,
    user: models.User,
    language_code: str | None,
) -> tuple[str, str]:
    lang = str(language_code or "de").strip().lower()
    is_de = lang.startswith("de")
    now = datetime.utcnow()
    policy = _get_or_create_attention_policy(session, user.id)
    signals = proactive_attention.collect_signals(session, user, now)
    decisions = proactive_attention.apply_decision_engine(session, user, policy, signals, now)

    delivered = 0
    queued = 0
    auto_executed = 0
    approvals_requested = 0
    execution_failed = 0
    unsupported_actions = 0
    auto_executed_actions: list[str] = []
    requested_approval_ids: list[int] = []
    for decision in decisions:
        proactive_attention.save_decision(session, user.id, decision, snapshot_id=None, now=now)
        if bool(getattr(decision, "delivered", False)):
            delivered += 1
        else:
            queued += 1
        suggested_actions = _proactive_suggested_actions(decision)
        for suggested in suggested_actions[:1]:
            action_spec = _proactive_actionspec_from_suggested(suggested)
            if not action_spec:
                continue
            action_type = _proactive_action_type(action_spec)
            confidence = _proactive_confidence_for_suggested(suggested, default_priority=1)
            decision_result, approval = autonomy.check_or_request_approval(
                session,
                user.id,
                action_type,
                {"domain": action_spec["domain"], "action": action_spec["action"], "args": action_spec["args"]},
                summary_md=f"Proactive loop: {action_spec['domain']}.{action_spec['action']}",
                confidence=confidence,
                requires_confirmation=False,
            )
            if approval is not None:
                approvals_requested += 1
                approval_id = getattr(approval, "id", None)
                if isinstance(approval_id, int):
                    requested_approval_ids.append(approval_id)
                continue
            if not decision_result.allowed:
                continue
            if not _proactive_is_actionspec_executable(action_spec):
                unsupported_actions += 1
                continue
            result = intent_action_engine.execute_action_spec(session, user, action_spec)
            status_value = str((result or {}).get("status") or "").strip().lower()
            if status_value in {"ok", "queued"}:
                auto_executed += 1
                auto_executed_actions.append(f"{action_spec['domain']}.{action_spec['action']}")
            else:
                execution_failed += 1

    if is_de:
        summary = (
            f"Proaktive Loop gelaufen: {len(signals)} Signale erkannt, "
            f"{len(decisions)} priorisiert, {delivered} zugestellt, {queued} geplant, "
            f"{auto_executed} auto-ausgefuehrt, {approvals_requested} approvals."
        )
    else:
        summary = (
            f"Proactive loop completed: {len(signals)} signals detected, "
            f"{len(decisions)} prioritized, {delivered} delivered, {queued} queued, "
            f"{auto_executed} auto-executed, {approvals_requested} approvals."
        )

    lines = ["# Summary", summary, "", "# Top actions"]
    if not decisions:
        lines.append("- none")
    else:
        for decision in decisions[:3]:
            signal = getattr(decision, "signal", None)
            title = str(getattr(signal, "title", "") or "Signal").strip()
            message = str(getattr(signal, "message", "") or "").strip()
            lines.append(f"- {title}: {message}")
    lines.extend(
        [
            "",
            "# Execution",
            f"- auto_executed: {auto_executed}",
            f"- approvals_requested: {approvals_requested}",
            f"- approval_ids: {', '.join(str(item) for item in requested_approval_ids) if requested_approval_ids else '-'}",
            f"- execution_failed: {execution_failed}",
            f"- unsupported_actions: {unsupported_actions}",
            f"- auto_actions: {', '.join(auto_executed_actions) if auto_executed_actions else '-'}",
        ]
    )
    return summary, "\n".join(lines)


def _proactive_suggested_actions(decision: object) -> list[dict[str, object]]:
    signal = getattr(decision, "signal", None)
    raw = getattr(signal, "suggested_actions", None)
    if not isinstance(raw, list):
        return []
    converted: list[dict[str, object]] = []
    for item in raw:
        if isinstance(item, dict):
            converted.append(dict(item))
            continue
        converted.append(
            {
                "domain": getattr(item, "domain", None),
                "action": getattr(item, "action", None),
                "action_type": getattr(item, "action_type", None),
                "args": getattr(item, "args", None),
                "risk_tier": getattr(item, "risk_tier", None),
            }
        )
    return converted


def _proactive_actionspec_from_suggested(suggested: dict[str, object]) -> dict[str, object] | None:
    domain = str(suggested.get("domain") or "").strip().lower()
    action = str(suggested.get("action") or "").strip().lower()
    if not domain or not action:
        return None
    args = suggested.get("args") if isinstance(suggested.get("args"), dict) else {}
    risk_tier = int(suggested.get("risk_tier") or 0)
    return {
        "domain": domain,
        "action": action,
        "args": args,
        "risk_tier": risk_tier,
    }


def _proactive_action_type(action_spec: dict[str, object]) -> str:
    action_type = intent_action_engine.action_type_for(action_spec)
    if action_type and action_type != "assistant_command":
        return action_type
    domain = str(action_spec.get("domain") or "").strip().lower()
    action = str(action_spec.get("action") or "").strip().lower()
    mapping = {
        ("calendar", "open_event"): "open_calendar_event",
        ("calendar", "list_events"): "open_calendar_event",
        ("calendar", "create_event"): "schedule_event",
        ("email", "review_batch"): "review_email_batch",
        ("trading", "review_risk"): "review_trading_risk",
        ("tasks", "review_overdue"): "review_task_queue",
        ("tasks", "review_due_soon"): "review_task_queue",
        ("tasks", "create"): "review_task_queue",
        ("tasks", "list"): "review_task_queue",
        ("tasks", "complete"): "review_task_queue",
        ("world", "open_risk_brief"): "review_world_risk",
        ("system", "diagnostics"): "check_system_health",
    }
    return mapping.get((domain, action), "assistant_command")


def _proactive_confidence_for_suggested(suggested: dict[str, object], default_priority: int = 1) -> float:
    priority = int(suggested.get("priority") or default_priority)
    risk_tier = int(suggested.get("risk_tier") or 0)
    base = 0.6 + (0.1 * max(0, min(priority, 3)))
    if risk_tier >= 2:
        base -= 0.15
    return max(0.2, min(0.95, base))


def _proactive_is_actionspec_executable(action_spec: dict[str, object]) -> bool:
    domain = str(action_spec.get("domain") or "").strip().lower()
    action = str(action_spec.get("action") or "").strip().lower()
    executable = {
        ("system", "status"),
        ("system", "diagnostics"),
        ("world", "query"),
        ("world", "index"),
        ("email", "search"),
        ("email", "open_thread"),
        ("email", "draft_reply"),
        ("email", "send"),
        ("files", "search"),
        ("files", "open"),
        ("files", "summarize"),
        ("files", "export"),
        ("trading", "backtest"),
        ("trading", "optimize"),
        ("trading", "enable_real"),
        ("calendar", "list_events"),
        ("calendar", "create_event"),
        ("tasks", "create"),
        ("tasks", "list"),
        ("tasks", "complete"),
    }
    return (domain, action) in executable


def _build_system_readiness_report(
    session: Session,
    user: models.User,
    language_code: str | None,
) -> tuple[str, str, list[str]]:
    lang = str(language_code or "de").strip().lower()
    is_de = lang.startswith("de")

    google_connected = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .first()
        is not None
    )
    location_set = (
        session.query(models.UserLocation)
        .filter(models.UserLocation.user_id == user.id)
        .first()
        is not None
    )
    mobility_set = (
        session.query(models.MobilityProfile)
        .filter(models.MobilityProfile.user_id == user.id)
        .first()
        is not None
    )
    smarthome_set = (
        session.query(models.HomeAssistantConfig)
        .filter(models.HomeAssistantConfig.user_id == user.id)
        .first()
        is not None
    )
    world_snapshot_exists = (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user.id)
        .first()
        is not None
    )
    token_rows = (
        session.query(models.DeviceToken)
        .filter(models.DeviceToken.revoked_at.is_(None))
        .all()
    )
    voice_ready = any("voice:write" in (row.scopes or []) for row in token_rows)
    pc_agent_health = check_pc_control_agent_health()
    pc_agent_ready = bool(pc_agent_health.get("configured")) and bool(pc_agent_health.get("reachable"))

    checks = [
        ("Google calendar/email", google_connected),
        ("Location", location_set),
        ("Mobility profile", mobility_set),
        ("World model snapshot", world_snapshot_exists),
        ("Smart home", smarthome_set),
        ("Voice device token", voice_ready),
        ("PC control agent", pc_agent_ready),
    ]
    ready_count = sum(1 for _, ok in checks if ok)
    total = len(checks)
    percent = int(round((ready_count / max(1, total)) * 100))

    missing_steps: list[str] = []
    if not google_connected:
        missing_steps.append("Connect Google in /connectors for calendar + email.")
    if not location_set:
        missing_steps.append("Set location once (location endpoint or setup wizard).")
    if not mobility_set:
        missing_steps.append("Set mobility profile defaults for planning.")
    if not world_snapshot_exists:
        missing_steps.append("Run world indexing (/world/index/*) and open /world once.")
    if not smarthome_set:
        missing_steps.append("Configure Home Assistant in /smarthome.")
    if not voice_ready:
        missing_steps.append("Pair a voice-capable device token (scope voice:write).")
    pc_detail = str(pc_agent_health.get("detail") or "").strip()
    pc_detail_lc = pc_detail.lower()
    pc_unreachable_reason = "pc_agent_unreachable"
    if not bool(pc_agent_health.get("reachable")) and bool(pc_agent_health.get("configured")):
        if any(token in pc_detail_lc for token in ("401", "403", "unauthorized", "forbidden", "token")):
            pc_unreachable_reason = "pc_agent_auth"
        elif any(token in pc_detail_lc for token in ("timeout", "timed out")):
            pc_unreachable_reason = "pc_agent_timeout"
        elif any(token in pc_detail_lc for token in ("connection refused", "refused", "unreachable")):
            pc_unreachable_reason = "pc_agent_offline"

    if not bool(pc_agent_health.get("configured")):
        missing_steps.append("Set PC_CONTROL_AGENT_URL + PC_CONTROL_AGENT_TOKEN.")
    elif not bool(pc_agent_health.get("reachable")):
        if pc_unreachable_reason == "pc_agent_auth":
            missing_steps.append("Verify PC_CONTROL_AGENT_TOKEN matches the PC agent token.")
        elif pc_unreachable_reason == "pc_agent_timeout":
            missing_steps.append("Check PC agent process + network route (agent timeout).")
        elif pc_unreachable_reason == "pc_agent_offline":
            missing_steps.append("Start/restart the PC control agent service.")
        if pc_detail:
            missing_steps.append(f"Bring PC control agent online/reachable ({pc_detail}).")
        else:
            missing_steps.append("Bring PC control agent online/reachable.")

    missing_keys: list[str] = []
    if not google_connected:
        missing_keys.append("google")
    if not location_set:
        missing_keys.append("location")
    if not mobility_set:
        missing_keys.append("mobility")
    if not world_snapshot_exists:
        missing_keys.append("world")
    if not smarthome_set:
        missing_keys.append("smarthome")
    if not voice_ready:
        missing_keys.append("voice")
    if not bool(pc_agent_health.get("configured")):
        missing_keys.append("pc_agent_missing_config")
    elif not bool(pc_agent_health.get("reachable")):
        missing_keys.append(pc_unreachable_reason)

    if is_de:
        summary = (
            f"Systemstatus: {ready_count}/{total} Kernbereiche bereit ({percent}%). "
            + ("Alles Wesentliche ist verbunden." if not missing_steps else "Ich habe die nächsten Schritte gelistet.")
        )
    else:
        summary = (
            f"System readiness: {ready_count}/{total} core capabilities ready ({percent}%). "
            + ("Core stack is connected." if not missing_steps else "I listed the next steps.")
        )

    lines = [
        "# Summary",
        summary,
        "",
        "# Checks",
    ]
    for name, ok in checks:
        if name == "PC control agent" and not ok and bool(pc_agent_health.get("configured")):
            lines.append("- PC control agent: unreachable")
        else:
            lines.append(f"- {name}: {'ok' if ok else 'missing'}")
    if missing_steps:
        lines.extend(["", "# Next steps"])
        for step in missing_steps:
            lines.append(f"- {step}")
    else:
        lines.extend(
            [
                "",
                "# Next steps",
                "- Run a live command chain: calendar + email + pc control to validate end-to-end behavior.",
            ]
        )
    return summary, "\n".join(lines), missing_keys


def _should_auto_self_heal_missing(session: Session, text: str | None) -> bool:
    explicit = _normalize_user_text(text)
    if any(token in explicit for token in ("nicht fixen", "dont fix", "don't fix", "nur report", "only report")):
        return False
    if any(token in explicit for token in ("fix", "reparier", "auto-fix", "mach fertig", "beheb", "solve it")):
        return True
    return runtime_bool(session, "JARVIS_PC_SELF_HEAL_ON_MISSING", True)


def _self_heal_pc_actions_for_missing(missing_keys: list[str]) -> list[tuple[str, dict[str, object]]]:
    actions: list[tuple[str, dict[str, object]]] = []
    if "google" in missing_keys:
        actions.append(("Open connectors for Google setup", {"action": "open_url", "params": {"url": "http://localhost:3000/connectors"}}))
    if "location" in missing_keys or "mobility" in missing_keys or "voice" in missing_keys:
        actions.append(("Open setup wizard", {"action": "open_url", "params": {"url": "http://localhost:3000/setup"}}))
    if "world" in missing_keys:
        actions.append(("Open world model page", {"action": "open_url", "params": {"url": "http://localhost:3000/world"}}))
    if "smarthome" in missing_keys:
        actions.append(("Open smart-home config", {"action": "open_url", "params": {"url": "http://localhost:3000/smarthome"}}))
    if any(key in missing_keys for key in ("pc_agent_unreachable", "pc_agent_timeout", "pc_agent_offline")):
        actions.append(("Open diagnostics page", {"action": "open_url", "params": {"url": "http://localhost:3000/diagnostics"}}))
        actions.append(("Open PC control page", {"action": "open_url", "params": {"url": "http://localhost:3000/pc-control"}}))
    if "pc_agent_auth" in missing_keys:
        actions.append(("Open setup wizard", {"action": "open_url", "params": {"url": "http://localhost:3000/setup"}}))
        actions.append(("Open PC control page", {"action": "open_url", "params": {"url": "http://localhost:3000/pc-control"}}))
    unique: list[tuple[str, dict[str, object]]] = []
    seen_urls: set[str] = set()
    for summary, payload in actions:
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        url = str(params.get("url") or "")
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        unique.append((summary, payload))
    return unique


def _prioritize_self_heal_actions(
    actions: list[tuple[str, dict[str, object]]],
    missing_keys: list[str],
    fallback_snapshot: dict[str, object] | None = None,
) -> list[tuple[str, dict[str, object]]]:
    fallback_active = bool((fallback_snapshot or {}).get("fallback_active"))
    has_google_gap = "google" in missing_keys
    has_setup_gap = any(key in missing_keys for key in ("location", "mobility", "voice"))
    has_world_gap = "world" in missing_keys
    has_smarthome_gap = "smarthome" in missing_keys

    def _url(item: tuple[str, dict[str, object]]) -> str:
        payload = item[1] if isinstance(item[1], dict) else {}
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        return str(params.get("url") or "").strip().lower()

    def _base_priority(url: str) -> int:
        if "pc_agent_auth" in missing_keys:
            if url.endswith("/setup"):
                return 10
            if url.endswith("/pc-control"):
                return 20
            if url.endswith("/diagnostics"):
                return 30
        if any(key in missing_keys for key in ("pc_agent_timeout", "pc_agent_offline", "pc_agent_unreachable")):
            if url.endswith("/diagnostics"):
                return 10
            if url.endswith("/pc-control"):
                return 20
            if url.endswith("/setup"):
                return 30
        if has_google_gap and url.endswith("/connectors"):
            return 15
        if has_setup_gap and url.endswith("/setup"):
            return 25
        if has_world_gap and url.endswith("/world"):
            return 35
        if has_smarthome_gap and url.endswith("/smarthome"):
            return 45
        if url.endswith("/connectors"):
            return 50
        if url.endswith("/world"):
            return 60
        if url.endswith("/smarthome"):
            return 70
        if url.endswith("/setup"):
            return 80
        if url.endswith("/diagnostics"):
            return 90
        if url.endswith("/pc-control"):
            return 95
        return 100

    ranked: list[tuple[int, str, tuple[str, dict[str, object]]]] = []
    for item in actions:
        url = _url(item)
        pri = _base_priority(url)
        if fallback_active and url.endswith("/diagnostics"):
            pri -= 5
        if fallback_active and url.endswith("/pc-control"):
            pri -= 3
        ranked.append((pri, url, item))
    ranked.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in ranked]


def _self_heal_max_actions(session: Session) -> int:
    return max(1, min(10, runtime_int(session, "JARVIS_PC_SELF_HEAL_MAX_ACTIONS", 3)))


def _self_heal_retry_state_key(user_id: int) -> str:
    return f"assistant_pc_self_heal_retry:{int(user_id)}"


def _self_heal_retry_base_seconds(session: Session) -> int:
    return max(30, min(86_400, runtime_int(session, "JARVIS_PC_SELF_HEAL_RETRY_BASE_SECONDS", 120)))


def _self_heal_retry_max_seconds(session: Session) -> int:
    return max(60, min(604_800, runtime_int(session, "JARVIS_PC_SELF_HEAL_RETRY_MAX_SECONDS", 7200)))


def _load_self_heal_retry_state(session: Session, user_id: int) -> dict[str, dict[str, object]]:
    row = session.query(models.Setting).filter(models.Setting.key == _self_heal_retry_state_key(user_id)).first()
    if not row or not row.value:
        return {}
    try:
        payload = json.loads(row.value)
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    normalized: dict[str, dict[str, object]] = {}
    for key, value in payload.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            continue
        normalized[key] = {
            "failures": int(value.get("failures", 0) or 0),
            "next_retry_unix": int(value.get("next_retry_unix", 0) or 0),
            "updated_at_unix": int(value.get("updated_at_unix", 0) or 0),
        }
    return normalized


def _save_self_heal_retry_state(session: Session, user_id: int, state: dict[str, dict[str, object]]) -> None:
    key = _self_heal_retry_state_key(user_id)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    encoded = json.dumps(state, ensure_ascii=True, separators=(",", ":"))
    if row:
        row.value = encoded
        session.add(row)
    else:
        session.add(models.Setting(key=key, value=encoded))


def _self_heal_action_url(payload: dict[str, object] | None) -> str:
    if not isinstance(payload, dict):
        return ""
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    url = str(params.get("url") or "").strip().lower()
    return url


def _self_heal_next_retry_seconds(session: Session, failures: int) -> int:
    base = _self_heal_retry_base_seconds(session)
    max_retry = _self_heal_retry_max_seconds(session)
    exp = max(0, min(8, int(failures) - 1))
    retry_seconds = int(base * (2**exp))
    return max(base, min(max_retry, retry_seconds))


def _self_heal_retry_filter_actions(
    session: Session,
    user_id: int,
    actions: list[tuple[str, dict[str, object]]],
    state: dict[str, dict[str, object]],
) -> tuple[list[tuple[str, dict[str, object]]], int]:
    now_ts = int(time.time())
    allowed: list[tuple[str, dict[str, object]]] = []
    skipped = 0
    for summary, payload in actions:
        url = _self_heal_action_url(payload)
        if not url:
            allowed.append((summary, payload))
            continue
        entry = state.get(url) if isinstance(state.get(url), dict) else {}
        next_retry = int((entry or {}).get("next_retry_unix", 0) or 0)
        if next_retry > now_ts:
            skipped += 1
            continue
        allowed.append((summary, payload))
    return allowed, skipped


def _self_heal_retry_mark_result(
    session: Session,
    user_id: int,
    state: dict[str, dict[str, object]],
    payload: dict[str, object] | None,
    *,
    success: bool,
) -> None:
    url = _self_heal_action_url(payload)
    if not url:
        return
    now_ts = int(time.time())
    entry = state.get(url) if isinstance(state.get(url), dict) else {}
    failures = int(entry.get("failures", 0) or 0)
    if success:
        if url in state:
            del state[url]
    else:
        failures = max(0, failures) + 1
        state[url] = {
            "failures": failures,
            "next_retry_unix": now_ts + _self_heal_next_retry_seconds(session, failures),
            "updated_at_unix": now_ts,
        }
    _save_self_heal_retry_state(session, user_id, state)


def _maybe_trigger_pc_self_heal_for_missing(
    session: Session,
    user: models.User,
    text: str | None,
    missing_keys: list[str],
) -> str | None:
    if not missing_keys:
        return None
    if "pc_agent_missing_config" in missing_keys:
        return "PC self-heal skipped: PC control agent is not configured."
    if not _should_auto_self_heal_missing(session, text):
        return None

    fallback_snapshot = get_pc_control_fallback_snapshot(session, user.id)
    retry_state = _load_self_heal_retry_state(session, user.id)
    steps = _self_heal_pc_actions_for_missing(missing_keys)
    steps = _prioritize_self_heal_actions(steps, missing_keys, fallback_snapshot)
    steps, retry_skipped = _self_heal_retry_filter_actions(session, user.id, steps, retry_state)
    steps = steps[: _self_heal_max_actions(session)]
    if not steps:
        if retry_skipped > 0:
            return f"PC self-heal deferred by retry backoff: skipped={retry_skipped}."
        return None

    queued = 0
    executed = 0
    failed = 0
    for summary_md, payload in steps:
        action = str((payload.get("action") if isinstance(payload, dict) else "") or "").strip().lower()
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        decision, approval = autonomy.check_or_request_approval(
            session,
            user.id,
            "pc_control_action",
            {"action": action, "params": params},
            summary_md=summary_md,
            confidence=0.92,
            requires_confirmation=False,
        )
        if approval:
            queued += 1
            continue
        if not decision.allowed:
            failed += 1
            continue
        try:
            result = execute_pc_control_action(
                session,
                user,
                {"action": action, "params": params},
                source="/assistant-command/systemstatus",
            )
            status_value = str((result or {}).get("status") or "").strip().lower()
            ok = status_value in {"ok", "executed"}
            record_pc_control_execution_result(session, user.id, success=ok)
            _self_heal_retry_mark_result(session, user.id, retry_state, payload, success=ok)
            if ok:
                executed += 1
            else:
                failed += 1
        except Exception:
            record_pc_control_execution_result(session, user.id, success=False)
            _self_heal_retry_mark_result(session, user.id, retry_state, payload, success=False)
            failed += 1

    return (
        f"PC self-heal dispatched: executed={executed}, approvals={queued}, failed={failed}, "
        f"backoff_skipped={retry_skipped}."
    )


def _looks_like_smalltalk(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    cues = (
        "wie geht",
        "was machst du",
        "erzaehl",
        "smalltalk",
        "witz",
        "joke",
        "plaudern",
        "quatschen",
        "how are you",
        "tell me something",
    )
    return any(cue in normalized for cue in cues)


def _looks_like_action_request(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    action_verbs = (
        "mach", "mache", "tu", "erstell", "create", "find", "suche", "open", "oeffne",
        "send", "schick", "sende", "draft", "entwurf", "analys", "optimi", "starte", "run", "zeige", "summar",
        "reply", "antwort", "antworte", "check", "pruef",
    )
    domain_cues = (
        "datei", "files", "email", "mail", "gmail", "thread", "pdf", "trading", "strategie",
        "backtest", "kalender", "calendar", "aufgabe", "task", "profil", "profile", "unternehmen",
        "company", "business", "projekt", "project", "integration", "connector", "schnittstelle", "anbindung",
        "wetter", "weather",
    )
    command_markers = (
        "bitte", "please", "kannst du", "can you", "koenntest du", "sollst", "could you",
        "ich moechte", "ich will", "moechte dass", "mochte dass",
    )
    implicit_markers = (
        "ich sollte",
        "ich muesste",
        "ich müsste",
        "ich darf nicht vergessen",
        "waere gut wenn",
        "wäre gut wenn",
        "i should",
        "i need to",
        "don't let me",
        "dont let me",
    )
    if any(cue in normalized for cue in action_verbs):
        return True
    if any(marker in normalized for marker in implicit_markers):
        return True
    if any(cue in normalized for cue in domain_cues) and any(marker in normalized for marker in command_markers):
        return True
    return False


def _looks_like_followup_or_task_request(normalized: str) -> bool:
    if not normalized:
        return False
    cues = (
        "ich sollte",
        "ich muesste",
        "ich muss",
        "i should",
        "i need to",
        "nicht vergessen",
        "dont let me",
        "don't let me",
        "nachfassen",
        "follow up",
        "followup",
        "aufgabe",
        "task",
        "todo",
        "zuerst",
        "danach",
        "dann",
    )
    return any(cue in normalized for cue in cues)


def _looks_like_delegation_request(text: str, normalized: str) -> bool:
    if not normalized:
        return False
    cues = (
        "briefen",
        "informier",
        "informiere",
        "abstimmen",
        "delegier",
        "delegate",
        "assign",
        "weitergeben",
        "beauftragen",
    )
    return any(cue in normalized for cue in cues)


def _looks_like_schedule_request(normalized: str) -> bool:
    if not normalized:
        return False
    cues = (
        "termin",
        "meeting",
        "call",
        "kalender",
        "calendar",
        "einplanen",
        "schedule",
        "reschedule",
        "verschieben",
    )
    return any(cue in normalized for cue in cues)


def _clarify_action_request_with_kind(text: str, language_code: str | None) -> tuple[str, str]:
    normalized = _normalize_user_text(text)
    is_german = (language_code or "de").lower().startswith("de")
    if _is_profile_related_request(text):
        if is_german:
            return (
                "Klar, wir vervollstaendigen dein Profil. Erste Frage: Welches konkrete Ergebnis willst du in den naechsten 14 Tagen im wichtigsten Projekt erreichen?",
                "profile",
            )
        return ("Great, let's complete your profile. First question: How do you notice that a project is going well?", "profile")
    if _has_implicit_uncertainty_markers(text) and _looks_like_followup_or_task_request(normalized):
        if is_german:
            return (
                "Ich kann das uebernehmen, aber die Formulierung klingt unsicher. Soll ich jetzt ein Follow-up anlegen? Wenn ja: fuer wann genau?",
                "uncertain_followup",
            )
        return ("I can take this over, but your wording sounds uncertain. Should I create a follow-up now? If yes, for when exactly?", "uncertain_followup")
    if _looks_like_followup_or_task_request(normalized):
        if is_german:
            return (
                "Ich kann das als Aufgabe anlegen. Was ist der klare naechste Schritt und bis wann soll er erledigt sein?",
                "task_followup",
            )
        return ("I can create that as a task. What is the next concrete step, and what is the deadline?", "task_followup")
    if _looks_like_delegation_request(text, normalized):
        if is_german:
            return ("Ich kann das delegieren. Wer genau soll es uebernehmen und bis wann?", "delegation")
        return ("I can delegate that. Who should own it, and by when?", "delegation")
    if _looks_like_schedule_request(normalized):
        if is_german:
            return ("Ich kann den Termin vorbereiten. Mit wem, wann und in welchem Zeitfenster?", "schedule")
        return ("I can prepare the meeting. With whom, when, and within which time window?", "schedule")
    if is_german:
        if _query_mentions_email(text):
            if "antwort" in normalized or "reply" in normalized:
                return ("Ich kann die Antwort vorbereiten. An wen soll sie gehen und was ist die Kernaussage?", "email_reply")
            return ("Ich kann das erledigen. Was ist der Suchbegriff, Empfaenger oder Betreff der E-Mail?", "email_search")
        if _query_mentions_location(text):
            return ("Ich kann das erledigen. Fuer welchen Ort oder welches Ziel genau?", "location")
        if _query_mentions_weather(text):
            return ("Ich kann das erledigen. Fuer welchen Ort und welchen Zeitraum moechtest du das Wetter?", "weather")
        return ("Ich kann das erledigen. Meinst du Datei, E-Mail, Trading, Kalender oder Profil?", "generic")
    if _query_mentions_email(text):
        if "antwort" in normalized or "reply" in normalized:
            return ("I can draft the reply. Who should receive it and what is the key message?", "email_reply")
        return ("I can do that. What is the email search term, recipient, or subject?", "email_search")
    if _query_mentions_location(text):
        return ("I can do that. Which location or destination exactly?", "location")
    if _query_mentions_weather(text):
        return ("I can do that. Which location and time window should I use?", "weather")
    return ("I can do that. Do you mean file, email, trading, calendar, or profile?", "generic")


def _clarify_action_request(text: str, language_code: str | None) -> str:
    response_text, _ = _clarify_action_request_with_kind(text, language_code)
    return response_text


def _looks_like_ambiguous_choice(text: str | None) -> bool:
    normalized = _normalize_user_text(text)
    if not normalized or "?" not in normalized:
        return False
    return " oder " in normalized or " or " in normalized


def _normalize_user_text(text: str | None) -> str:
    if not text:
        return ""
    normalized = " ".join(str(text).lower().split())
    return (
        normalized.replace("ß", "ss")
        .replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ÃƒÅ¸", "ss")
        .replace("ÃƒÂ¤", "ae")
        .replace("ÃƒÂ¶", "oe")
        .replace("ÃƒÂ¼", "ue")
    )
def _last_user_mentions_weather(history: list) -> bool:
    for turn in reversed(history or []):
        text_val = None
        if isinstance(turn, dict):
            for key in ('content', 'text', 'message'):
                if key in turn and turn[key]:
                    text_val = str(turn[key])
                    break
            role = str(turn.get('role')) if turn.get('role') is not None else None
            if role and role.lower() != 'user':
                continue
        elif hasattr(turn, 'content'):
            try:
                text_val = str(getattr(turn, 'content'))
            except Exception:
                text_val = None
        elif isinstance(turn, str):
            text_val = turn
        if text_val is None:
            continue
        return _query_mentions_weather(text_val)
    return False


def _is_followup_query(text: str | None) -> bool:
    if not text:
        return False
    normalized = _normalize_user_text(text)
    if len(normalized.split()) <= 3 and normalized.endswith("?"):
        return True
    starts = ("und", "and", "morgen", "tomorrow", "dann", "danach", "weiter", "was ist", "what about")
    return any(normalized.startswith(prefix) for prefix in starts)


def _should_keep_weather_context(history: list, query: str | None) -> bool:
    if _query_mentions_weather(query):
        return True
    if _is_followup_query(query) and _last_user_mentions_weather(history):
        return True
    return False


def _filter_history_for_query(history: list, query: str | None, allow_weather: bool) -> list:
    if allow_weather:
        return history
    filtered = []
    for turn in history or []:
        text_val = None
        if isinstance(turn, dict):
            for key in ('content', 'text', 'message'):
                if key in turn and turn[key]:
                    text_val = str(turn[key])
                    break
        elif hasattr(turn, 'content'):
            try:
                text_val = str(getattr(turn, 'content'))
            except Exception:
                text_val = None
        elif isinstance(turn, str):
            text_val = turn
        if text_val and (_query_mentions_weather(text_val) or _query_mentions_location(text_val)):
            continue
        filtered.append(turn)
    return filtered


def _world_context_md(session: Session, user: models.User, query_text: str | None = None) -> str | None:
    aggregator = WorldStateAggregator()
    snapshot = (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user.id)
        .order_by(models.WorldStateSnapshot.ts.desc())
        .first()
    )
    if not snapshot:
        snapshot = aggregator.create_snapshot(session, user)
    if not snapshot:
        return None
    lines: list[str] = ["World Model:"]
    include_location = False
    if query_text and (_query_mentions_weather(query_text) or _query_mentions_location(query_text)):
        include_location = True
    if snapshot.location_json and include_location:
        loc = snapshot.location_json
        lines.append(
            f"- location: {loc.get('lat')}, {loc.get('lon')} ({loc.get('source')})"
        )
    if snapshot.next_events_json:
        for item in snapshot.next_events_json[:2]:
            title = item.get("title") or item.get("summary") or "event"
            start = item.get("start") or item.get("start_time")
            lines.append(f"- next_event: {title} at {start}")
    if snapshot.active_tasks_json:
        for item in snapshot.active_tasks_json[:3]:
            lines.append(f"- active_task: {item.get('name')} ({item.get('status')})")
    include_comms = False
    if query_text and _query_mentions_email(query_text):
        include_comms = True
    if snapshot.comms_summary_json and include_comms:
        comms = snapshot.comms_summary_json
        unread_total = comms.get('unread_total')
        if unread_total is not None:
            lines.append(f"- unread_emails: {unread_total}")
        latest = comms.get('latest_unread')
        if isinstance(latest, dict):
            subject = latest.get('subject') or 'email'
            sender = latest.get('from') or 'unknown'
            received = latest.get('received_at')
            lines.append(f"- latest_email: {sender} | {subject} | {received}")
    if snapshot.derived_risks_json:
        lines.append(f"- risks: {', '.join(snapshot.derived_risks_json)}")
    return "\n".join(lines)












