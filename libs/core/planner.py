from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class PlanStep:
    name: str
    action: str
    params: dict[str, Any]
    retries: int = 0
    timeout_seconds: int = 30
    requires_confirmation: bool = False


@dataclass
class ExecutionPlan:
    steps: list[PlanStep]

    def to_dict(self) -> dict[str, Any]:
        return {
            "steps": [
                {
                    "name": step.name,
                    "action": step.action,
                    "params": step.params,
                    "retries": step.retries,
                    "timeout_seconds": step.timeout_seconds,
                    "requires_confirmation": step.requires_confirmation,
                }
                for step in self.steps
            ]
        }


GOAL_TYPES = {
    "daily_briefing",
    "research_brief",
    "system_health_check",
    "activate_scene",
    "assistant_command",
    "vision_question",
    "schedule_meeting",
    "reschedule_meeting",
    "propose_times",
    "prepare_email_reply",
    "improve_jarvis",
}


def plan_goal(goal_type: str, payload: dict[str, Any]) -> ExecutionPlan:
    if goal_type not in GOAL_TYPES:
        raise ValueError("Unsupported goal type")

    if goal_type == "daily_briefing":
        steps = [
            PlanStep(name="system-health", action="check_system_health", params={"scope": "all"}),
            PlanStep(name="compile-briefing", action="compile_briefing", params=payload),
            PlanStep(name="send-briefing", action="send_briefing", params={"channel": "dashboard"}),
        ]
    elif goal_type == "research_brief":
        steps = [
            PlanStep(name="search-sources", action="research_search", params=payload),
            PlanStep(name="open-sources", action="research_open", params=payload),
            PlanStep(name="extract-notes", action="research_extract", params=payload),
            PlanStep(name="summarize", action="research_summarize", params=payload),
            PlanStep(name="report", action="research_report", params=payload),
        ]
    elif goal_type == "system_health_check":
        steps = [
            PlanStep(name="system-health", action="check_system_health", params=payload),
            PlanStep(name="summarize-health", action="summarize_health", params={}),
        ]
    elif goal_type == "activate_scene":
        steps = [
            PlanStep(
                name="activate-scene",
                action="activate_scene",
                params=payload,
                requires_confirmation=True,
            )
        ]
    elif goal_type in {"schedule_meeting", "reschedule_meeting", "propose_times"}:
        params = dict(payload)
        work_style = params.get("work_style", {})
        if work_style.get("meeting_density_preference") == "no_morning" and not params.get("preference"):
            params["preference"] = "afternoon"
        if work_style.get("meeting_density_preference") == "no_afternoon" and not params.get("preference"):
            params["preference"] = "morning"
        steps = [
            PlanStep(
                name="propose-times",
                action="calendar_propose_times",
                params=params,
                requires_confirmation=True,
            )
        ]
    elif goal_type == "vision_question":
        steps = [
            PlanStep(
                name="vision-answer",
                action="vision_answer",
                params=payload,
            )
        ]
    elif goal_type == "prepare_email_reply":
        steps = [
            PlanStep(
                name="prepare-email-reply",
                action="send_email",
                params=payload,
                requires_confirmation=True,
            )
        ]
    elif goal_type == "improve_jarvis":
        steps = [
            PlanStep(
                name="capture-request",
                action="improvement_capture",
                params=payload,
            ),
            PlanStep(
                name="clarify",
                action="improvement_clarify",
                params=payload,
            ),
            PlanStep(
                name="create-ticket",
                action="improvement_ticket",
                params=payload,
            ),
            PlanStep(
                name="plan-patch",
                action="improvement_plan",
                params=payload,
            ),
            PlanStep(
                name="review-patch",
                action="improvement_patch",
                params=payload,
                requires_confirmation=True,
            ),
        ]
    else:
        steps = [
            PlanStep(
                name="assistant-command",
                action="assistant_command",
                params=payload,
                requires_confirmation=True,
            )
        ]

    return ExecutionPlan(steps=steps)

