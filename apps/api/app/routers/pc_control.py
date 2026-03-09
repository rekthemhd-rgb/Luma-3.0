from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta
import os
import time

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import governance, models
from libs.core.schemas import PcControlActionRequest, PcControlActionResponse, PcControlPlanRequest

from ..deps import enforce_kill_switch, get_current_user, get_db
from ..event_bus import event_bus
from ..pc_control import check_pc_control_agent_health, query_pc_control_state, simulate_pc_control_plan
from .hud import create_hud_card

router = APIRouter(prefix="/pc-control", tags=["pc-control"])
_REQUEST_LOG: dict[int, deque[float]] = {}


def _rate_limit_window_seconds() -> int:
    return max(1, min(3600, int(os.getenv("PC_CONTROL_RATE_LIMIT_WINDOW_SECONDS", "60"))))


def _rate_limit_count() -> int:
    return max(1, min(500, int(os.getenv("PC_CONTROL_RATE_LIMIT_COUNT", "20"))))


def _daily_limit_requests() -> int:
    return max(1, min(5000, int(os.getenv("PC_CONTROL_DAILY_MAX_REQUESTS", "120"))))


def _enforce_pc_control_limits(session: Session, user_id: int, *, action_type: str) -> None:
    now_mono = time.monotonic()
    window = _rate_limit_window_seconds()
    count_limit = _rate_limit_count()
    history = _REQUEST_LOG.setdefault(user_id, deque())
    while history and now_mono - history[0] > window:
        history.popleft()
    if len(history) >= count_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"PC control rate limit exceeded ({count_limit}/{window}s)",
        )
    history.append(now_mono)

    day_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    daily_limit = _daily_limit_requests()
    daily_count = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user_id,
            models.ApprovalRequest.action_type.in_(["pc_control_action", "pc_control_plan"]),
            models.ApprovalRequest.created_at >= day_start,
        )
        .count()
    )
    if daily_count >= daily_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"PC control daily cap reached ({daily_limit}/day)",
        )
    session.add(
        models.AuditLog(
            actor_id=user_id,
            action=f"pc_control_limit_check:{action_type}:ok:{daily_count + 1}/{daily_limit}",
            path="/pc-control",
            method="LIMIT",
        )
    )


@router.post("/request", response_model=PcControlActionResponse)
def request_pc_control_action(
    payload: PcControlActionRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    __: None = Depends(enforce_kill_switch),
):
    _enforce_pc_control_limits(session, user.id, action_type="pc_control_action")
    action = str(payload.action or "").strip().lower() or "unknown"
    summary = (
        payload.summary_md
        or f"Execute PC action '{action}'"
    )
    request = governance.request_action_intent(
        session,
        user.id,
        "pc_control_action",
        {"action": action, "params": payload.params or {}},
        summary,
        expires_at=datetime.utcnow() + timedelta(hours=2),
    )
    create_hud_card(
        session,
        user.id,
        "approval_request",
        {"approval_id": request.id, "summary": summary},
        priority=92,
    )
    event_bus.publish("new_approval", {"approval_id": request.id, "action_type": "pc_control_action"})
    return PcControlActionResponse(status="pending_approval", approval_id=request.id, action_type="pc_control_action")


@router.get("/state")
def get_pc_control_state(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    __: None = Depends(enforce_kill_switch),
):
    return query_pc_control_state(session, user, source="/pc-control/state")


@router.get("/health")
def get_pc_control_health(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    __: None = Depends(enforce_kill_switch),
):
    health = check_pc_control_agent_health()
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"pc_control_health:/pc-control/health:{health.get('status')}",
            path="/pc-control/health",
            method="GET",
        )
    )
    return health


@router.post("/plan/request", response_model=PcControlActionResponse)
def request_pc_control_plan(
    payload: PcControlPlanRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    __: None = Depends(enforce_kill_switch),
):
    _enforce_pc_control_limits(session, user.id, action_type="pc_control_plan")
    steps = payload.steps if isinstance(payload.steps, list) else []
    if not steps:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing plan steps")
    summary = payload.summary_md or f"Execute PC control plan with {len(steps)} steps"
    request = governance.request_action_intent(
        session,
        user.id,
        "pc_control_plan",
        {"steps": steps, "rollback_on_failure": bool(payload.rollback_on_failure)},
        summary,
        expires_at=datetime.utcnow() + timedelta(hours=2),
    )
    create_hud_card(
        session,
        user.id,
        "approval_request",
        {"approval_id": request.id, "summary": summary},
        priority=92,
    )
    event_bus.publish("new_approval", {"approval_id": request.id, "action_type": "pc_control_plan"})
    return PcControlActionResponse(status="pending_approval", approval_id=request.id, action_type="pc_control_plan")


@router.post("/plan/simulate")
def simulate_pc_control_plan_request(
    payload: PcControlPlanRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    __: None = Depends(enforce_kill_switch),
):
    return simulate_pc_control_plan(
        session,
        user,
        {"steps": payload.steps, "rollback_on_failure": bool(payload.rollback_on_failure)},
        source="/pc-control/plan/simulate",
    )
