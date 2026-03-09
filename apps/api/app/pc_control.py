from __future__ import annotations

import os
import time
from typing import Any

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from libs.core import approvals, models


def execute_pc_control_action(
    session: Session,
    user: models.User,
    payload: dict[str, Any],
    *,
    source: str,
) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().lower()
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    if not action:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing action")

    result = _agent_execute(action, params)
    _log_audit(session, user.id, "pc_control_action", {"action": action, "params": params}, source)
    return result if isinstance(result, dict) else {"status": "ok"}


def query_pc_control_state(
    session: Session,
    user: models.User,
    *,
    source: str,
) -> dict[str, Any]:
    result = _agent_get_state()
    _log_audit(session, user.id, "pc_control_state", {"requested": True}, source)
    return result


def check_pc_control_agent_health() -> dict[str, Any]:
    agent_url = str(os.getenv("PC_CONTROL_AGENT_URL", "")).strip().rstrip("/")
    agent_token = str(os.getenv("PC_CONTROL_AGENT_TOKEN", "")).strip()
    configured = bool(agent_url) and bool(agent_token)
    if not configured:
        return {
            "configured": False,
            "reachable": False,
            "status": "missing_config",
            "detail": "PC control agent URL/token not configured",
        }
    try:
        state = _agent_get_state()
        return {
            "configured": True,
            "reachable": True,
            "status": "ok",
            "detail": None,
            "agent_state": state if isinstance(state, dict) else {"status": "ok"},
        }
    except HTTPException as exc:
        return {
            "configured": True,
            "reachable": False,
            "status": "unreachable",
            "detail": str(exc.detail or "PC control agent unreachable"),
        }


def execute_pc_control_plan(
    session: Session,
    user: models.User,
    payload: dict[str, Any],
    *,
    source: str,
) -> dict[str, Any]:
    raw_steps = payload.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing plan steps")
    max_steps = max(1, min(100, int(os.getenv("PC_CONTROL_PLAN_MAX_STEPS", "25"))))
    if len(raw_steps) > max_steps:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Plan exceeds max steps ({max_steps})")

    dry_run = bool(payload.get("dry_run", False))
    rollback_on_failure = bool(payload.get("rollback_on_failure", True))
    allowed = _plan_allowed_actions()

    step_results: list[dict[str, Any]] = []
    rollback_results: list[dict[str, Any]] = []
    had_failure = False
    executed_steps: list[dict[str, Any]] = []
    for index, step in enumerate(raw_steps):
        if not isinstance(step, dict):
            step_results.append({"index": index, "status": "failed", "error": "Invalid step format"})
            had_failure = True
            break
        action = str(step.get("action") or "").strip().lower()
        params = step.get("params") if isinstance(step.get("params"), dict) else {}
        retries = max(0, min(5, int(step.get("retries", 0) or 0)))
        delay_ms = max(0, min(5000, int(step.get("delay_ms", 0) or 0)))
        rollback_step = step.get("rollback") if isinstance(step.get("rollback"), dict) else None
        preconditions = step.get("preconditions") if isinstance(step.get("preconditions"), dict) else {}
        if not action:
            step_results.append({"index": index, "status": "failed", "error": "Missing action"})
            had_failure = True
            break
        if action not in allowed:
            step_results.append(
                {
                    "index": index,
                    "status": "blocked",
                    "action": action,
                    "error": f"Action blocked by plan guardrail: {action}",
                }
            )
            had_failure = True
            break
        precondition_ok, precondition_reason = _evaluate_preconditions(preconditions)
        if not precondition_ok:
            step_results.append(
                {
                    "index": index,
                    "status": "precondition_failed",
                    "action": action,
                    "error": precondition_reason,
                }
            )
            had_failure = True
            break
        if dry_run:
            step_results.append(
                {
                    "index": index,
                    "status": "simulated",
                    "action": action,
                    "retries": retries,
                    "delay_ms": delay_ms,
                    "has_rollback": bool(rollback_step),
                    "preconditions_checked": bool(preconditions),
                }
            )
            continue

        attempt = 0
        last_error = None
        while attempt <= retries:
            attempt += 1
            try:
                result = _agent_execute(action, params)
                step_results.append(
                    {
                        "index": index,
                        "status": "executed",
                        "action": action,
                        "attempt": attempt,
                        "result": result,
                    }
                )
                executed_steps.append({"index": index, "rollback": rollback_step})
                last_error = None
                break
            except HTTPException as exc:
                last_error = str(exc.detail)
                if attempt > retries:
                    break
                time.sleep(0.15)
        if last_error is not None:
            step_results.append(
                {
                    "index": index,
                    "status": "failed",
                    "action": action,
                    "attempt": attempt,
                    "error": last_error,
                }
            )
            had_failure = True
            break
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)

    if had_failure and rollback_on_failure and not dry_run:
        for executed in reversed(executed_steps):
            rollback = executed.get("rollback")
            idx = int(executed.get("index", -1))
            if not isinstance(rollback, dict):
                continue
            rb_action = str(rollback.get("action") or "").strip().lower()
            rb_params = rollback.get("params") if isinstance(rollback.get("params"), dict) else {}
            if not rb_action or rb_action not in allowed:
                rollback_results.append(
                    {
                        "index": idx,
                        "status": "rollback_blocked",
                        "action": rb_action,
                    }
                )
                continue
            try:
                rb_result = _agent_execute(rb_action, rb_params)
                rollback_results.append(
                    {
                        "index": idx,
                        "status": "rollback_executed",
                        "action": rb_action,
                        "result": rb_result,
                    }
                )
            except HTTPException as exc:
                rollback_results.append(
                    {
                        "index": idx,
                        "status": "rollback_failed",
                        "action": rb_action,
                        "error": str(exc.detail),
                    }
                )

    if dry_run:
        status_value = "simulated"
    else:
        status_value = "partial_failed" if had_failure else "executed"
    _log_audit(
        session,
        user.id,
        "pc_control_plan",
        {"status": status_value, "steps": step_results, "rollback": rollback_results},
        source,
    )
    return {
        "status": status_value,
        "steps": step_results,
        "rollback": rollback_results,
        "guardrails": {"allowed_actions": sorted(allowed), "max_steps": max_steps, "rollback_on_failure": rollback_on_failure},
    }


def simulate_pc_control_plan(
    session: Session,
    user: models.User,
    payload: dict[str, Any],
    *,
    source: str,
) -> dict[str, Any]:
    simulation_payload = dict(payload or {})
    simulation_payload["dry_run"] = True
    return execute_pc_control_plan(session, user, simulation_payload, source=source)


def _agent_config() -> tuple[str, str]:
    agent_url = str(os.getenv("PC_CONTROL_AGENT_URL", "")).strip().rstrip("/")
    if not agent_url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="PC control agent URL not configured")
    agent_token = str(os.getenv("PC_CONTROL_AGENT_TOKEN", "")).strip()
    if not agent_token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="PC control agent token not configured")
    return agent_url, agent_token


def _plan_allowed_actions() -> set[str]:
    raw = str(os.getenv("PC_CONTROL_PLAN_ALLOWED_ACTIONS", "open_url,wait,hotkey,move,click,type")).strip()
    values = {item.strip().lower() for item in raw.split(",") if item.strip()}
    return values or {"open_url", "wait"}


def _evaluate_preconditions(preconditions: dict[str, Any]) -> tuple[bool, str | None]:
    if not preconditions:
        return True, None
    state = _agent_get_state()
    if not isinstance(state, dict):
        return False, "Unable to read agent state"

    title_contains = str(preconditions.get("window_title_contains") or "").strip()
    if title_contains:
        title = str(state.get("foreground_window_title") or "")
        if title_contains.lower() not in title.lower():
            return False, f"Foreground window mismatch: expected contains '{title_contains}'"

    pointer_within = preconditions.get("pointer_within")
    if isinstance(pointer_within, dict):
        pointer = state.get("pointer") if isinstance(state.get("pointer"), dict) else {}
        x = int(pointer.get("x", -1))
        y = int(pointer.get("y", -1))
        x_min = int(pointer_within.get("x_min", -10**9))
        x_max = int(pointer_within.get("x_max", 10**9))
        y_min = int(pointer_within.get("y_min", -10**9))
        y_max = int(pointer_within.get("y_max", 10**9))
        if x < x_min or x > x_max or y < y_min or y > y_max:
            return False, "Pointer precondition failed"

    return True, None


def _agent_execute(action: str, params: dict[str, Any]) -> dict[str, Any]:
    agent_url, agent_token = _agent_config()
    headers = {"X-Agent-Token": agent_token}
    body = {"action": action, "params": params}
    try:
        response = httpx.post(f"{agent_url}/execute", headers=headers, json=body, timeout=10.0)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"PC control agent unreachable: {exc}") from exc
    return _validate_agent_response(response)


def _agent_get_state() -> dict[str, Any]:
    agent_url, agent_token = _agent_config()
    headers = {"X-Agent-Token": agent_token}
    try:
        response = httpx.get(f"{agent_url}/state", headers=headers, timeout=5.0)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"PC control agent unreachable: {exc}") from exc
    return _validate_agent_response(response)


def _validate_agent_response(response: httpx.Response) -> dict[str, Any]:
    if response.status_code != 200:
        detail = f"PC control agent error ({response.status_code})"
        try:
            payload_json = response.json()
            if isinstance(payload_json, dict) and payload_json.get("detail"):
                detail = str(payload_json["detail"])
        except Exception:
            pass
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=detail)
    payload = response.json() if response.content else {"status": "ok"}
    return payload if isinstance(payload, dict) else {"status": "ok"}


def _log_audit(session: Session, user_id: int, action: str, payload: dict, source: str) -> None:
    redacted = approvals.redact_payload(payload)
    session.add(
        models.AuditLog(
            actor_id=user_id,
            action=f"{action}:{source}:{redacted}",
            path="pc-control",
            method="ACTION",
        )
    )
