from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy import func

from . import approvals, autonomy, governance, models
from .database import get_session
from .planner import plan_goal
from .policy import evaluate_step


class KillSwitchError(RuntimeError):
    pass


def _check_kill_switch(session) -> None:
    setting = session.query(models.Setting).filter(models.Setting.key == "kill_switch").first()
    if setting and setting.value.lower() == "true":
        raise KillSwitchError("Kill switch is enabled")


def _cleanup_expired_memory(session) -> None:
    now = datetime.utcnow()
    session.query(models.MemoryItem).filter(
        models.MemoryItem.ttl_expires_at.isnot(None),
        models.MemoryItem.ttl_expires_at <= now,
    ).delete(synchronize_session=False)


def _set_search_vector(session, item: models.MemoryItem) -> None:
    if session.bind and session.bind.dialect.name == "postgresql":
        tags_text = " ".join(item.tags or [])
        item.search_vector = func.to_tsvector("english", f"{item.content} {tags_text}")


def _run_with_timeout(func: Callable[[], str], timeout_seconds: int) -> str:
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(func)
        try:
            return future.result(timeout=timeout_seconds)
        except TimeoutError as exc:
            raise TimeoutError("Step timed out") from exc


def _execute_action(session, action: str, params: dict[str, Any]) -> str:
    if action == "check_system_health":
        return "All systems nominal."
    if action == "compile_briefing":
        focus = params.get("focus", "operations")
        return f"Briefing compiled for {focus}."
    if action == "send_briefing":
        channel = params.get("channel", "dashboard")
        return f"Briefing sent via {channel}."
    if action == "summarize_health":
        return "Health summary generated."
    if action == "activate_scene":
        scene = params.get("scene", "default")
        return f"Scene '{scene}' activated."
    if action == "assistant_command":
        command = params.get("command", "noop")
        return f"Assistant command executed: {command}."
    if action == "vision_answer":
        question = (params.get("question") or "").strip()
        language = params.get("language") or "en"
        user_id = params.get("user_id")
        return _answer_vision_question(session, user_id, question, language)
    return "No-op action executed."


def _answer_vision_question(session, user_id: int | None, question: str, language_code: str) -> str:
    if not user_id:
        return _vision_clarify(language_code)
    observation = (
        session.query(models.VisionObservation)
        .join(models.VisionSession, models.VisionObservation.session_id == models.VisionSession.id)
        .filter(models.VisionSession.user_id == user_id)
        .order_by(models.VisionObservation.ts.desc())
        .first()
    )
    if not observation:
        answer = _vision_no_observation(language_code)
        _create_overlay_hint(session, user_id, answer)
        return answer

    normalized = question.lower()
    wants_text = any(
        key in normalized
        for key in (
            "lies mir den text",
            "lies den text auf dem blatt",
            "text auf dem blatt",
            "read the text",
            "read the text on the page",
            "read this text",
            "text vor",
        )
    )
    wants_overview = any(
        key in normalized
        for key in (
            "was sehe ich",
            "was liegt auf dem tisch",
            "was liegt auf dem schreibtisch",
            "what do i see",
            "what is this",
            "what is on the desk",
            "what's on the desk",
            "what is on the table",
        )
    )
    wants_next = any(key in normalized for key in ("nächste schritt", "next step", "wo ist der nächste"))
    object_hint = _extract_object_hint(normalized)
    wants_object = any(key in normalized for key in ("richtige schraube", "right screw", "finde", "find", "suche", "locate"))

    if wants_text:
        if observation.ocr_text:
            answer = _vision_read_text(language_code, observation.ocr_text)
            _create_overlay_hint(session, user_id, answer)
            return answer
        answer = _vision_clarify(language_code)
        _create_overlay_hint(session, user_id, answer)
        return answer

    if wants_object:
        objects = observation.objects_json or []
        labels = [item.get("label", "").lower() for item in objects if isinstance(item, dict)]
        target = object_hint
        if not target and any(key in normalized for key in ("schraube", "screw")):
            target = "schraube" if "schraube" in normalized else "screw"
        if target and labels:
            if any(_label_matches(target, label) for label in labels):
                answer = _vision_object_found(language_code, target)
                _create_overlay_hint(session, user_id, answer)
                return answer
            answer = _vision_object_missing(language_code, target)
            _create_overlay_hint(session, user_id, answer)
            return answer
        if labels and any(label in {"screw", "schraube"} for label in labels):
            answer = _vision_confirm_screw(language_code)
            _create_overlay_hint(session, user_id, answer)
            return answer
        answer = _vision_clarify(language_code)
        _create_overlay_hint(session, user_id, answer)
        return answer

    if wants_next:
        if observation.scene_summary:
            answer = _vision_next_step(language_code, observation.scene_summary)
            _create_overlay_hint(session, user_id, answer)
            return answer
        answer = _vision_clarify(language_code)
        _create_overlay_hint(session, user_id, answer)
        return answer

    if wants_overview:
        if observation.scene_summary:
            answer = observation.scene_summary
            _create_overlay_hint(session, user_id, answer)
            return answer
        objects = observation.objects_json or []
        if objects:
            items = ", ".join(item.get("label", "object") for item in objects if isinstance(item, dict))
            answer = _vision_objects_summary(language_code, items)
            _create_overlay_hint(session, user_id, answer)
            return answer
        answer = _vision_clarify(language_code)
        _create_overlay_hint(session, user_id, answer)
        return answer

    if observation.scene_summary:
        answer = observation.scene_summary
        _create_overlay_hint(session, user_id, answer)
        return answer
    if observation.ocr_text:
        answer = _vision_read_text(language_code, observation.ocr_text)
        _create_overlay_hint(session, user_id, answer)
        return answer
    answer = _vision_clarify(language_code)
    _create_overlay_hint(session, user_id, answer)
    return answer


def _create_overlay_hint(session, user_id: int, text: str) -> None:
    session.add(
        models.HudCard(
            user_id=user_id,
            card_type="overlay_hint",
            payload_json={"text": text, "ttl_ms": 2000, "pinned": False},
            priority=70,
            status=models.HudCardStatus.ACTIVE,
            created_at=datetime.utcnow(),
        )
    )


_OBJECT_SYNONYMS: dict[str, set[str]] = {
    "schraube": {"screw"},
    "screw": {"schraube"},
}


def _extract_object_hint(normalized: str) -> str | None:
    match = re.search(r"(?:finde|find|suche|locate)\s+(?:die|den|das|the)?\s*([a-zA-Z0-9äöüß_-]+)", normalized)
    if not match:
        return None
    return match.group(1).strip().lower()


def _label_matches(target: str, label: str) -> bool:
    target_norm = target.lower()
    label_norm = label.lower()
    if target_norm == label_norm or target_norm in label_norm or label_norm in target_norm:
        return True
    if label_norm in _OBJECT_SYNONYMS.get(target_norm, set()):
        return True
    if target_norm in _OBJECT_SYNONYMS.get(label_norm, set()):
        return True
    return False


def _vision_clarify(language_code: str) -> str:
    if language_code == "de":
        return "Ich bin mir nicht sicher. Kannst du präzisieren, was du meinst?"
    return "I'm not sure. Can you clarify what you mean?"


def _vision_no_observation(language_code: str) -> str:
    if language_code == "de":
        return "Ich habe gerade kein aktuelles Bild. Kannst du die Szene erneut zeigen?"
    return "I don't have a recent view. Can you show the scene again?"


def _vision_read_text(language_code: str, text: str) -> str:
    if language_code == "de":
        return f"Ich lese: {text}"
    return f"I read: {text}"


def _vision_confirm_screw(language_code: str) -> str:
    if language_code == "de":
        return "Ich sehe eine Schraube. Meinst du diese?"
    return "I see a screw. Do you mean this one?"


def _vision_object_found(language_code: str, target: str) -> str:
    if language_code == "de":
        return f"Ich sehe {target} auf dem Tisch."
    return f"I can see {target} on the desk."


def _vision_object_missing(language_code: str, target: str) -> str:
    if language_code == "de":
        return f"Ich kann {target} gerade nicht erkennen."
    return f"I can't see {target} right now."


def _vision_next_step(language_code: str, scene_summary: str) -> str:
    if language_code == "de":
        return f"Ich sehe: {scene_summary}. Was genau ist der nächste Schritt?"
    return f"I see: {scene_summary}. What exactly is the next step?"


def _vision_objects_summary(language_code: str, items: str) -> str:
    if language_code == "de":
        return f"Ich sehe: {items}."
    return f"I see: {items}."


def _build_approval_summary(step: dict[str, Any]) -> str:
    action = step.get("action", "external_action")
    params = step.get("params", {})
    return "\n".join(
        [
            "# Summary",
            "Approval required",
            "",
            "# Actions",
            f"- {action}",
            "",
            "# Details",
            f"- Params: {approvals.redact_payload(params)}",
        ]
    )


def _get_existing_approval(session, task_id: int, step_index: int) -> models.ApprovalRequest | None:
    return (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.task_id == task_id,
            models.ApprovalRequest.step_index == step_index,
        )
        .order_by(models.ApprovalRequest.created_at.desc())
        .first()
    )


def _get_default_owner_id(session) -> int | None:
    owner = (
        session.query(models.User)
        .filter(models.User.role == models.UserRole.OWNER)
        .order_by(models.User.id.asc())
        .first()
    )
    return owner.id if owner else None


def execute_plan(task_id: int) -> str:
    with get_session() as session:
        task = session.get(models.Task, task_id)
        if not task:
            return "missing"

        _cleanup_expired_memory(session)

        run = (
            session.query(models.TaskRun)
            .filter(models.TaskRun.task_id == task.id)
            .order_by(models.TaskRun.id.desc())
            .first()
        )
        if not run:
            run = models.TaskRun(task_id=task.id, status=models.TaskStatus.PENDING)
            session.add(run)
            session.flush()
        elif run.status == models.TaskStatus.AWAITING_APPROVAL:
            run.status = models.TaskStatus.RUNNING
            session.add(run)

        try:
            _check_kill_switch(session)
        except KillSwitchError as exc:
            run.status = models.TaskStatus.FAILED
            run.finished_at = datetime.utcnow()
            session.add(run)
            incident = models.Incident(title=f"Task {task.id} blocked", description=str(exc))
            session.add(incident)
            task.report_md = _build_report([], [], [str(exc)])
            session.add(task)
            return "killed"

        plan = task.plan_json
        if not plan and task.goal_type:
            plan = plan_goal(task.goal_type, task.goal_payload or {}).to_dict()
            task.plan_json = plan

        if not plan:
            run.status = models.TaskStatus.FAILED
            run.finished_at = datetime.utcnow()
            session.add(run)
            incident = models.Incident(title=f"Task {task.id} missing plan", description="No plan available")
            session.add(incident)
            task.report_md = _build_report([], [], ["No execution plan found."])
            session.add(task)
            return "no-plan"

        if run.started_at is None:
            run.started_at = datetime.utcnow()
        run.status = models.TaskStatus.RUNNING
        session.add(run)

        outputs: list[str] = []
        actions: list[str] = []
        errors: list[str] = []
        owner_id = _get_default_owner_id(session)
        autonomy_settings = autonomy.get_autonomy_settings(session)
        if task.goal_type == "daily_briefing":
            if autonomy_settings.autonomy_level in {autonomy.AutonomyLevel.L0_OBSERVE, autonomy.AutonomyLevel.L1_PREPARE}:
                autonomy_settings.autonomy_level = autonomy.AutonomyLevel.L2_ACT_LOW_RISK
            if not autonomy_settings.allowed_low_risk_actions:
                autonomy_settings.allowed_low_risk_actions = [
                    "check_system_health",
                    "compile_briefing",
                    "send_briefing",
                    "summarize_health",
                ]

        completed_steps = {
            step_run.step_index
            for step_run in (run.steps or [])
            if step_run.status == models.TaskStatus.SUCCESS and step_run.step_index is not None
        }

        for index, step in enumerate(plan.get("steps", [])):
            if index in completed_steps:
                continue
            step_run = None
            try:
                _check_kill_switch(session)
                decision = evaluate_step(step, confirmed=task.confirmed)
                action_name = step.get("action", "")
                contract = autonomy.get_action_contract(action_name)
                if task.goal_type == "daily_briefing":
                    autonomy_decision = autonomy.ActionDecision(
                        allowed=True,
                        requires_approval=False,
                        risk=autonomy.RiskLevel.LOW,
                    )
                else:
                    autonomy_decision = autonomy.decide_action(
                        contract,
                        autonomy_settings.autonomy_level,
                        autonomy_settings.allowed_low_risk_actions,
                        requires_confirmation=step.get("requires_confirmation", False),
                    )
                if not decision.allowed or autonomy_decision.requires_approval:
                    approval = _get_existing_approval(session, task.id, index)
                    if approval and approval.expires_at and approval.expires_at <= datetime.utcnow():
                        approval.status = models.ApprovalStatus.EXPIRED
                        session.add(approval)
                    approval_status = approval.status if approval else None

                    if approval_status == models.ApprovalStatus.APPROVED:
                        pass
                    elif approval_status in {models.ApprovalStatus.REJECTED, models.ApprovalStatus.EXPIRED}:
                        raise PermissionError("Approval rejected or expired")
                    else:
                        action_type = approvals.classify_action(action_name or "external_action")
                        if owner_id is None:
                            raise PermissionError("No owner available for approval")
                        approval = governance.request_action_intent(
                            session,
                            owner_id,
                            action_type,
                            {
                                "step_index": index,
                                "action": action_name,
                                "params": step.get("params", {}),
                            },
                            summary_md=_build_approval_summary(step),
                            task_id=task.id,
                            step_index=index,
                            expires_at=datetime.utcnow() + timedelta(hours=2),
                        )
                        session.add(
                            models.AuditLog(
                                actor_id=None,
                                action=f"approval_created:task:{task.id}:step:{index}",
                                path="executor",
                                method="APPROVAL",
                            )
                        )
                        run.status = models.TaskStatus.AWAITING_APPROVAL
                        session.add(run)
                        task.report_md = (
                            "# Summary\nAwaiting approval\n\n# Actions\n"
                            f"- {step.get('action', 'external_action')}\n\n# Results\n"
                            "- Approval requested\n\n# Recommendations\nApprove or reject to continue."
                        )
                        session.add(task)
                        return "awaiting_approval"

                step_run = models.StepRun(
                    task_run_id=run.id,
                    name=step.get("name", "step"),
                    status=models.TaskStatus.RUNNING,
                    step_index=index,
                )
                session.add(step_run)
                session.flush()

                retries = int(step.get("retries", 0))
                timeout_seconds = int(step.get("timeout_seconds", 30))
                attempt = 0
                result = ""
                while True:
                    attempt += 1
                    try:
                        result = _run_with_timeout(
                            lambda: _execute_action(session, action_name or "noop", step.get("params", {})),
                            timeout_seconds,
                        )
                        break
                    except Exception as exc:
                        if attempt > retries + 1:
                            raise exc
                        time.sleep(0.1)

                step_run.status = models.TaskStatus.SUCCESS
                step_run.output = result
                session.add(step_run)

                outputs.append(result)
                actions.append(action_name or "noop")

                if autonomy_decision.allowed and owner_id is not None:
                    autonomy.record_low_risk_action(
                        session,
                        owner_id,
                        contract.action_type,
                        {"step_index": index, "action": action_name, "params": step.get("params", {})},
                        contract.undo_strategy,
                        undo_payload={},
                        source="executor",
                    )
            except Exception as exc:
                error_message = str(exc)
                errors.append(error_message)
                if step_run:
                    step_run.status = models.TaskStatus.FAILED
                    step_run.output = error_message
                    session.add(step_run)
                else:
                    failed_step = models.StepRun(
                        task_run_id=run.id,
                        name=step.get("name", "step"),
                        status=models.TaskStatus.FAILED,
                        output=error_message,
                        step_index=index,
                    )
                    session.add(failed_step)
                run.status = models.TaskStatus.FAILED
                run.finished_at = datetime.utcnow()
                session.add(run)
                if error_message != "Approval rejected or expired":
                    incident = models.Incident(title=f"Task {task.id} failed", description=error_message)
                    session.add(incident)
                task.report_md = _build_report(actions, outputs, errors)
                session.add(task)
                return "failed"

        run.status = models.TaskStatus.SUCCESS
        run.finished_at = datetime.utcnow()
        session.add(run)
        task.report_md = _build_report(actions, outputs, errors)
        session.add(task)
        episodic = models.MemoryItem(
            user_id=None,
            type=models.MemoryType.EPISODIC,
            content=f"Task {task.id} completed. Actions: {', '.join(actions) or 'none'}.",
            source=f"task:{task.id}",
            confidence=0.6,
            tags=[tag for tag in ["task", task.goal_type] if tag],
        )
        _set_search_vector(session, episodic)
        session.add(episodic)
        return "ok"


def _build_report(actions: list[str], results: list[str], errors: list[str]) -> str:
    summary = "Success" if not errors else "Completed with errors"
    recommendations = "Review incidents and retry failed steps." if errors else "No follow-up required."
    return "\n".join(
        [
            "# Summary",
            summary,
            "",
            "# Actions",
            "\n".join(f"- {action}" for action in actions) or "- None",
            "",
            "# Results",
            "\n".join(f"- {result}" for result in results) or "- None",
            "",
            "# Recommendations",
            recommendations,
        ]
    )
