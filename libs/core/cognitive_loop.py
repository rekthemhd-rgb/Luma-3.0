from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy.orm import Session

from . import governance, intent_action_engine, learning_loop, models, research_engine

ProgressCallback = Callable[[dict[str, Any]], None]


@dataclass
class Goal:
    id: str
    title: str
    success_criteria: str
    constraints: dict[str, Any]
    status: str


@dataclass
class PlanStep:
    id: str
    tool: str
    args: dict[str, Any]
    expected_outcome: str
    risk_tier: int
    requires_approval: bool


@dataclass
class Plan:
    id: str
    goal_id: str
    steps: list[PlanStep]


@dataclass
class StepRunResult:
    id: str
    step_id: str
    status: str
    output: dict[str, Any] | None
    errors: list[str]


@dataclass
class ExecutionRun:
    id: str
    goal_id: str
    plan_id: str
    step_runs: list[StepRunResult]
    status: str
    failure_reason: str | None = None
    clarification_question: str | None = None


def build_goal(request_text: str, action_spec: dict[str, Any]) -> Goal:
    domain = str(action_spec.get("domain") or "task").strip()
    action = str(action_spec.get("action") or "execute").strip()
    title = f"{domain}.{action}: {request_text[:120]}" if request_text else f"{domain}.{action}"
    success = f"Action {domain}.{action} completes with status ok or queued."
    constraints = {
        "single_user": True,
        "max_steps": 12,
        "risk_enforced": True,
    }
    return Goal(
        id=str(uuid4()),
        title=title,
        success_criteria=success,
        constraints=constraints,
        status="pending",
    )


def build_plan(
    request_text: str,
    context_bundle: dict[str, Any] | None,
    user_profile: dict[str, Any] | None,
    action_spec: dict[str, Any],
    risk_tier: int,
) -> Plan:
    context_bundle = context_bundle or {}
    user_profile = user_profile or {}
    goal_id = str(uuid4())
    primary_domain = str(action_spec.get("domain") or "system").lower()
    primary_action = str(action_spec.get("action") or "status").lower()
    primary_tool = f"{primary_domain}.{primary_action}"
    needs_research = research_engine.should_trigger_research(
        request_text,
        intent_confidence=_safe_float(action_spec.get("intent_confidence")),
        has_evidence=bool(action_spec.get("has_evidence")),
    )

    steps = [
        PlanStep(
            id=str(uuid4()),
            tool="context.bundle",
            args={
                "request": request_text,
                "recent_queries": (context_bundle.get("session_context") or {}).get("recent_queries", [])[-3:],
                "risk_profile": context_bundle.get("user_profile_risk_profile")
                or user_profile.get("risk_profile_json")
                or {},
            },
            expected_outcome="Context prepared for execution.",
            risk_tier=0,
            requires_approval=False,
        )
    ]
    if needs_research:
        steps.append(
            PlanStep(
                id=str(uuid4()),
                tool="research.web",
                args={"query": request_text},
                expected_outcome="Research summary with citations stored for factual grounding.",
                risk_tier=0,
                requires_approval=False,
            )
        )

    steps.extend(
        [
            PlanStep(
                id=str(uuid4()),
                tool=primary_tool,
                args=dict(action_spec.get("args") or {}),
                expected_outcome=f"Primary action {primary_tool} executed.",
                risk_tier=int(risk_tier),
                requires_approval=int(risk_tier) >= 2,
            ),
            PlanStep(
                id=str(uuid4()),
                tool="verify.success",
                args={
                    "success_criteria": f"status in ['ok','queued'] for {primary_tool}",
                    "request": request_text,
                },
                expected_outcome="Deterministic verification completed.",
                risk_tier=0,
                requires_approval=False,
            ),
            PlanStep(
                id=str(uuid4()),
                tool="fallback.clarify_or_retry",
                args={"reason": "external_dependency_or_missing_data", "tool": primary_tool},
                expected_outcome="If execution fails, provide one recovery path.",
                risk_tier=0,
                requires_approval=False,
            ),
        ]
    )

    return Plan(id=str(uuid4()), goal_id=goal_id, steps=steps)


def run_for_action(
    session: Session,
    user: models.User,
    request_text: str,
    action_spec: dict[str, Any],
    context_bundle: dict[str, Any] | None,
    risk_tier: int,
    progress_cb: ProgressCallback | None = None,
    research_provider: research_engine.SearchProvider | None = None,
) -> models.Task:
    goal = build_goal(request_text, action_spec)
    user_profile = (context_bundle or {}).get("user_profile_summary") or {}
    plan = build_plan(request_text, context_bundle, user_profile, action_spec, risk_tier)

    task = models.Task(
        name="assistant_command",
        description="Cognitive loop execution",
        goal_type="assistant_command",
        goal_payload={
            "text": request_text,
            "action_spec": action_spec,
            "cognitive_goal": asdict(goal),
        },
        plan_json={"goal": asdict(goal), "plan": _plan_to_dict(plan)},
        confirmed=True,
    )
    session.add(task)
    session.flush()

    run = models.TaskRun(
        task_id=task.id,
        status=models.TaskStatus.RUNNING,
        started_at=datetime.utcnow(),
    )
    session.add(run)
    session.flush()

    _progress(progress_cb, "planning", "Planning", 0, len(plan.steps), "running", task.id)

    execution = ExecutionRun(
        id=str(uuid4()),
        goal_id=goal.id,
        plan_id=plan.id,
        step_runs=[],
        status="running",
    )

    primary_result: dict[str, Any] | None = None
    research_result: research_engine.ResearchOutcome | None = None
    fallback_used = False
    needs_citations = any(step.tool == "research.web" for step in plan.steps)

    for idx, step in enumerate(plan.steps[:12], start=1):
        if step.tool == "fallback.clarify_or_retry":
            if primary_result and str(primary_result.get("status") or "").lower() in {"ok", "queued"}:
                continue
            fallback_used = True

        _progress(
            progress_cb,
            "executing",
            f"Executing step {idx}/{len(plan.steps)}",
            idx,
            len(plan.steps),
            "running",
            task.id,
        )

        step_run = models.StepRun(
            task_run_id=run.id,
            name=step.tool,
            status=models.TaskStatus.RUNNING,
            step_index=idx,
        )
        session.add(step_run)
        session.flush()

        result_payload: dict[str, Any] | None = None
        errors: list[str] = []

        try:
            if step.tool == "context.bundle":
                result_payload = {"ok": True, "context_keys": sorted(list((context_bundle or {}).keys()))[:8]}
            elif step.tool == "research.web":
                query = str(step.args.get("query") or request_text).strip() or request_text
                research_result = research_engine.run_research_and_store(
                    session,
                    user.id,
                    task.id,
                    query,
                    provider=research_provider,
                )
                result_payload = {
                    "status": research_result.status,
                    "report_id": research_result.report_id,
                    "reused": research_result.reused,
                    "citations_count": len(research_result.citations or []),
                }
                if research_result.status == "research_unavailable":
                    errors.append("research_unavailable")
            elif step.tool == "verify.success":
                verify = _verify_primary_success(
                    primary_result,
                    needs_citations=needs_citations,
                    citations=(research_result.citations if research_result else []),
                )
                result_payload = verify
                if not verify.get("ok"):
                    errors.append(str(verify.get("reason") or "verification_failed"))
            elif step.tool == "fallback.clarify_or_retry":
                result_payload = {
                    "ok": True,
                    "recovery": "clarification",
                    "question": _build_clarification_question(action_spec),
                }
            else:
                if int(risk_tier) >= 3:
                    raise PermissionError("risk_tier_3_blocked")
                if int(risk_tier) >= 2:
                    approval = governance.request_action_intent(
                        session,
                        user.id,
                        intent_action_engine.action_type_for(action_spec),
                        {
                            "id": action_spec.get("id"),
                            "domain": action_spec.get("domain"),
                            "action": action_spec.get("action"),
                            "args": action_spec.get("args") or {},
                            "risk_tier": risk_tier,
                            "created_at": action_spec.get("created_at"),
                        },
                        summary_md=f"Cognitive loop approval: {step.tool}",
                        task_id=task.id,
                        step_index=idx,
                    )
                    result_payload = {"status": "awaiting_approval", "approval_id": approval.id}
                    step_run.status = models.TaskStatus.AWAITING_APPROVAL
                    step_run.output = json.dumps(result_payload, ensure_ascii=True)
                    session.add(step_run)
                    execution.step_runs.append(
                        StepRunResult(
                            id=str(uuid4()),
                            step_id=step.id,
                            status="awaiting_approval",
                            output=result_payload,
                            errors=[],
                        )
                    )
                    execution.status = "awaiting_approval"
                    execution.failure_reason = "approval_required"
                    run.status = models.TaskStatus.AWAITING_APPROVAL
                    run.finished_at = datetime.utcnow()
                    task.report_md = (
                        "# Summary\nBlocked: needs approval\n\n# Actions\n- planning\n- execution\n\n"
                        "# Results\n- Approval requested\n\n# Recommendations\nApprove to continue."
                    )
                    task.goal_payload = {
                        **(task.goal_payload or {}),
                        "execution_run": _execution_to_dict(execution),
                    }
                    _progress(progress_cb, "blocked", "Blocked: needs approval", idx, len(plan.steps), "blocked", task.id)
                    session.add(run)
                    session.add(task)
                    return task

                result_payload = intent_action_engine.execute_action_spec(session, user, action_spec)
                primary_result = result_payload
                status_text = str((result_payload or {}).get("status") or "").lower()
                if status_text in {"blocked", "invalid", "not_found", "exists", "error"}:
                    errors.append(status_text)

            step_run.status = models.TaskStatus.FAILED if errors else models.TaskStatus.SUCCESS
            step_run.output = json.dumps({"output": result_payload, "errors": errors}, ensure_ascii=True)
            session.add(step_run)

            execution.step_runs.append(
                StepRunResult(
                    id=str(uuid4()),
                    step_id=step.id,
                    status=step_run.status.value.lower(),
                    output=result_payload,
                    errors=errors,
                )
            )

            if step.tool == "verify.success" and errors:
                execution.status = "needs_input"
                execution.failure_reason = "verify_failed"
                learning_loop.create_from_failure(
                    session,
                    user,
                    action_spec,
                    "verify_failed",
                    evidence={"verify": result_payload or {}, "query": request_text},
                    item_type=models.LearningItemType.FACT_ERROR.value,
                )
                if (
                    result_payload
                    and str(result_payload.get("reason") or "") == "missing_citations"
                    and research_result
                    and research_result.setup_message
                ):
                    execution.clarification_question = research_result.setup_message
                else:
                    execution.clarification_question = _build_clarification_question(action_spec)

        except Exception as exc:  # pragma: no cover
            step_run.status = models.TaskStatus.FAILED
            step_run.output = json.dumps({"output": None, "errors": [str(exc)]}, ensure_ascii=True)
            session.add(step_run)
            learning_loop.create_from_failure(
                session,
                user,
                action_spec,
                str(exc),
                evidence={"step_tool": step.tool, "step_index": idx},
                item_type=models.LearningItemType.EXECUTION_FAILURE.value,
            )
            execution.step_runs.append(
                StepRunResult(
                    id=str(uuid4()),
                    step_id=step.id,
                    status="failed",
                    output=None,
                    errors=[str(exc)],
                )
            )
            execution.status = "failed"
            execution.failure_reason = str(exc)

    if execution.status == "running":
        verify = _verify_primary_success(
            primary_result,
            needs_citations=needs_citations,
            citations=(research_result.citations if research_result else []),
        )
        if verify.get("ok"):
            execution.status = "success"
            run.status = models.TaskStatus.SUCCESS
            report = (
                "# Summary\nCognitive loop completed\n\n# Actions\n- planning\n- execution\n- verify\n\n"
                f"# Results\n- {json.dumps(primary_result or {}, ensure_ascii=True)}\n\n# Recommendations\nNone"
            )
        else:
            execution.status = "needs_input"
            execution.failure_reason = str(verify.get("reason") or "verify_failed")
            if (
                str(verify.get("reason") or "") == "missing_citations"
                and research_result
                and research_result.setup_message
            ):
                execution.clarification_question = research_result.setup_message
            else:
                execution.clarification_question = _build_clarification_question(action_spec)
            run.status = models.TaskStatus.NEEDS_HUMAN
            report = (
                "# Summary\nVerify failed\n\n# Actions\n- planning\n- execution\n- fallback\n\n"
                f"# Results\n- reason: {execution.failure_reason}\n\n"
                f"# Recommendations\n{execution.clarification_question}"
            )
            if fallback_used:
                _progress(progress_cb, "fallback", "Recovery path attempted", len(plan.steps), len(plan.steps), "running", task.id)

        task.report_md = report
        run.finished_at = datetime.utcnow()

    task.goal_payload = {
        **(task.goal_payload or {}),
        "execution": primary_result,
        "research": (
            {
                "status": research_result.status,
                "report_id": research_result.report_id,
                "citations": research_result.citations,
                "reused": research_result.reused,
                "summary_md": research_result.summary_md,
            }
            if research_result
            else None
        ),
        "execution_run": _execution_to_dict(execution),
    }
    session.add(run)
    session.add(task)
    if run.status == models.TaskStatus.SUCCESS:
        _progress(progress_cb, "completed", "Cognitive loop completed", len(plan.steps), len(plan.steps), "success", task.id)
    elif run.status == models.TaskStatus.NEEDS_HUMAN:
        _progress(progress_cb, "blocked", "Blocked: needs clarification", len(plan.steps), len(plan.steps), "needs_human", task.id)
    return task


def _verify_primary_success(
    primary_result: dict[str, Any] | None,
    *,
    needs_citations: bool = False,
    citations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if needs_citations and not (citations or []):
        return {"ok": False, "reason": "missing_citations"}
    if not primary_result:
        return {"ok": False, "reason": "missing_primary_result"}
    status_value = str(primary_result.get("status") or "").lower()
    if status_value in {"ok", "queued"}:
        payload = primary_result.get("result") if isinstance(primary_result.get("result"), dict) else {}
        if isinstance(payload, dict) and payload.get("needs_disambiguation"):
            return {"ok": False, "reason": "needs_disambiguation"}
        return {"ok": True, "status": status_value}
    return {"ok": False, "reason": status_value or "unknown_status"}


def _build_clarification_question(action_spec: dict[str, Any]) -> str:
    missing = intent_action_engine.missing_required_args(action_spec)
    if missing:
        return f"Ich brauche noch: {', '.join(missing)}."
    domain = str(action_spec.get("domain") or "Aktion")
    action = str(action_spec.get("action") or "ausfuehren")
    return f"Ich brauche eine Praezisierung fuer {domain}.{action}."


def _plan_to_dict(plan: Plan) -> dict[str, Any]:
    return {
        "id": plan.id,
        "goal_id": plan.goal_id,
        "steps": [asdict(step) for step in plan.steps],
    }


def _execution_to_dict(execution: ExecutionRun) -> dict[str, Any]:
    return {
        "id": execution.id,
        "goal_id": execution.goal_id,
        "plan_id": execution.plan_id,
        "step_runs": [asdict(step) for step in execution.step_runs],
        "status": execution.status,
        "failure_reason": execution.failure_reason,
        "clarification_question": execution.clarification_question,
    }


def _progress(
    progress_cb: ProgressCallback | None,
    stage: str,
    message: str,
    step_index: int,
    total_steps: int,
    status: str,
    task_id: int,
) -> None:
    if not progress_cb:
        return
    progress_cb(
        {
            "stage": stage,
            "message": message,
            "step_index": step_index,
            "total_steps": total_steps,
            "status": status,
            "task_id": task_id,
        }
    )


def _safe_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None
