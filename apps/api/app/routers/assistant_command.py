from __future__ import annotations

import os
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models, style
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
from ..scheduling import handle_scheduling_intent
from .calendar import get_calendar_client_for_user, get_calendar_client_optional
from .hud import create_hud_card

router = APIRouter(prefix="/assistant-command", tags=["assistant-command"])
device_router = APIRouter(prefix="/assistant-device", tags=["assistant-command"])

BANNED_KEYWORDS = {"password", "secret", "api_key", "token", "private_key"}
CONFIDENCE_THRESHOLD = 0.6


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
    if not text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing text")

    intent = match_intent(text)
    audit = models.AuditLog(
        actor_id=user.id,
        action=f"intent_match:{intent.intent if intent else 'unknown'}",
        path="/assistant-command",
        method="INTENT",
    )
    session.add(audit)

    if not intent:
        task = models.Task(
            name="assistant_command",
            description="Needs clarification",
            goal_type="assistant_command",
            goal_payload={"text": text},
            report_md="# Summary\nNeeds human input\n\n# Actions\n- None\n\n# Results\n- Unable to match intent\n\n# Recommendations\nPlease clarify the request.",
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

    if intent.confidence < CONFIDENCE_THRESHOLD:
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
        return task

    if intent.intent == "firetv_command":
        command_request = FireTvCommandRequest(
            command=intent.payload.get("command", ""),
            parameters=intent.payload.get("parameters") or {},
            delay_minutes=intent.payload.get("delay_minutes"),
            activity=intent.payload.get("activity"),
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

    if intent.intent == "cognitive_mirror":
        report = generate_weekly_report(session, user.id)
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

    if intent.intent in {"write_memory", "forget_memory"}:
        if intent.intent == "write_memory":
            if any(keyword in text.lower() for keyword in BANNED_KEYWORDS):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Memory content appears to contain secrets",
                )
            memory = models.MemoryItem(
                user_id=user.id,
                type=models.MemoryType.SEMANTIC,
                content=intent.payload.get("content", text),
                source="assistant_command",
                tags=["assistant_command"],
            )
            session.add(memory)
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
        open_followups = (
            session.query(models.FollowUp)
            .filter(
                models.FollowUp.user_id == user.id,
                models.FollowUp.status == models.FollowUpStatus.OPEN,
            )
            .order_by(models.FollowUp.due_at.asc())
            .all()
        )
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
        follow_up = create_follow_up(
            session,
            user,
            source="voice",
            due_at=due_at,
            suggested_action=f"Erinnere mich an {name}.",
            contact=None,
        )
        task = models.Task(
            name="assistant_command",
            description="Follow-up reminder",
            goal_type="assistant_command",
            goal_payload={"follow_up_id": follow_up.id},
            report_md=(
                "# Summary\nFollow-up reminder created\n\n# Actions\n- create_followup\n\n# Results\n"
                f"- Reminder set for {due_at.date()}\n\n# Recommendations\nNone"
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

    if intent.intent == "update_work_style":
        profile = get_or_create_work_style(session, user.id)
        updates = intent.payload
        apply_updates(profile, updates)
        session.add(profile)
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
        return task

    if intent.intent in {"update_contact_profile", "update_contact_tone"}:
        name = intent.payload.get("name", "Kontakt")
        tone_key = intent.payload.get("tone")
        relationship_type = intent.payload.get("relationship_type")
        communication_style = intent.payload.get("communication_style")
        if tone_key == "formal_client":
            rules = {
                "formality": 90,
                "warmth": 40,
                "brevity": 50,
                "directness": 60,
                "greeting_templates": ["Sehr geehrte(r) {name},", "Guten Tag {name},"],
                "closing_templates": ["Mit freundlichen Grüßen,"],
                "forbidden_phrases": ["ASAP", "Hey"],
                "signature_template": "Mit freundlichen Grüßen,\nAtlas",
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
                "signature_template": "Thanks,\nAtlas",
            }
            tone = style.get_or_create_tone_profile(session, user.id, "direct_brief", rules)
        else:
            tone = style.ensure_default_tone_profile(session, user.id)

        upsert_contact_from_name(
            session,
            user,
            name=name,
            relationship_type=relationship_type,
            tone_profile_id=tone.id if tone_key else None,
            communication_style=communication_style,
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

    if run_status == models.TaskStatus.PENDING and os.getenv("ATLAS_DISABLE_CELERY", "false").lower() != "true":
        celery_app.send_task("worker.execute_plan", args=[task.id])

    return task


def _resolve_device_user(session: Session, device_token: models.DeviceToken) -> models.User:
    if not device_token.device or not device_token.device.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device is not assigned to a user")
    user = session.get(models.User, device_token.device.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device user not found")
    return user


def build_assistant_text(task: models.Task) -> str:
    if not task.report_md:
        return task.description or "Done."
    lines = [line.strip() for line in task.report_md.splitlines()]
    summary_line = None
    if "# Summary" in lines:
        start = lines.index("# Summary") + 1
        for line in lines[start:]:
            if line:
                summary_line = line
                break
    if summary_line and summary_line.lower() in {"success", "done", "erledigt"} and "# Results" in lines:
        results_start = lines.index("# Results") + 1
        for line in lines[results_start:]:
            if not line or line.startswith("#"):
                continue
            return line.removeprefix("- ").strip() or summary_line
    if summary_line:
        return summary_line
    return lines[0] if lines else (task.description or "Done.")


def _maybe_attach_smalltalk(session: Session, user: models.User, payload: dict, task: models.Task) -> None:
    mode = payload.get("mode", "normal")
    user_pref = (
        session.query(models.Setting)
        .filter(models.Setting.key == "smalltalk_enabled")
        .first()
    )
    pref_enabled = user_pref.value.lower() == "true" if user_pref else True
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
    response = generate_smalltalk(decision, mode)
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
