from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from libs.core import learning, learning_loop, models
from libs.core.schemas import (
    DraftDiffCreate,
    DraftDiffRead,
    ImprovementGoalCreate,
    ImprovementGoalRead,
    ImprovementGoalUpdate,
    PreferenceAdjustmentRead,
    PreferenceAdjustmentUpdate,
    UserBehaviorModelRead,
)

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/learning", tags=["learning"])
IMPLICIT_PATTERN_KEY_RE = re.compile(r"^assistant_implicit_pattern:(\d+):([a-z0-9_\-]+)$")
IMPLICIT_POLICY_KEY_RE = re.compile(r"^assistant_implicit_policy:(\d+):([a-z0-9_\-]+)$")
IMPLICIT_POLICY_STATS_KEY_RE = re.compile(r"^assistant_implicit_policy_stats:(\d+):([a-z0-9_\-]+)$")
IMPLICIT_POLICY_DAILY_KEY_RE = re.compile(r"^assistant_implicit_policy_daily:(\d+):([a-z0-9_\-]+)$")
KNOWN_IMPLICIT_PATTERNS = ("implicit_schedule", "implicit_email_reply", "implicit_followup")
ALLOWED_IMPLICIT_POLICIES = {"auto", "ask", "off"}


class ImplicitPatternPolicyUpdate(BaseModel):
    policy: str


@router.get("/preference-adjustments", response_model=list[PreferenceAdjustmentRead])
def list_preference_adjustments(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    adjustments = (
        session.query(models.PreferenceAdjustment)
        .filter(models.PreferenceAdjustment.user_id == user.id)
        .order_by(models.PreferenceAdjustment.updated_at.desc())
        .all()
    )
    return [PreferenceAdjustmentRead.model_validate(adj) for adj in adjustments]


@router.get("/items")
def list_learning_items(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    items = (
        session.query(models.LearningItem)
        .filter(models.LearningItem.user_id == user.id)
        .order_by(models.LearningItem.id.desc())
        .limit(200)
        .all()
    )
    return [
        {
            "id": item.id,
            "type": item.type.value if hasattr(item.type, "value") else str(item.type),
            "context": item.context_json or {},
            "evidence": item.evidence_json or {},
            "created_at": item.created_at.isoformat() + "Z",
        }
        for item in items
    ]


@router.get("/adjustments")
def list_learning_adjustments(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    adjustments = (
        session.query(models.LearningAdjustment)
        .filter(models.LearningAdjustment.user_id == user.id)
        .order_by(models.LearningAdjustment.id.desc())
        .limit(200)
        .all()
    )
    return [
        {
            "id": adj.id,
            "learning_item_id": adj.learning_item_id,
            "proposal_json": adj.proposal_json or {},
            "status": adj.status.value if hasattr(adj.status, "value") else str(adj.status),
            "applied_at": adj.applied_at.isoformat() + "Z" if adj.applied_at else None,
            "rollback_ref": adj.rollback_ref,
            "created_at": adj.created_at.isoformat() + "Z",
        }
        for adj in adjustments
    ]


@router.get("/behavior", response_model=UserBehaviorModelRead)
def get_behavior_model(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    model = learning.ensure_behavior_model(session, user.id)
    return UserBehaviorModelRead.model_validate(model)


@router.post("/behavior/reset", response_model=UserBehaviorModelRead)
def reset_behavior_model(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    model = learning.reset_behavior_model(session, user.id)
    return UserBehaviorModelRead.model_validate(model)


@router.get("/goals", response_model=list[ImprovementGoalRead])
def list_improvement_goals(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    goals = (
        session.query(models.ImprovementGoal)
        .filter(models.ImprovementGoal.user_id == user.id)
        .order_by(models.ImprovementGoal.updated_at.desc())
        .all()
    )
    return [ImprovementGoalRead.model_validate(goal) for goal in goals]


@router.post("/goals", response_model=ImprovementGoalRead, status_code=status.HTTP_201_CREATED)
def create_improvement_goal(
    payload: ImprovementGoalCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    goal = models.ImprovementGoal(
        user_id=user.id,
        direction=payload.direction,
        description=payload.description,
        context=payload.context,
        active=True,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(goal)
    session.flush()
    return ImprovementGoalRead.model_validate(goal)


@router.patch("/goals/{goal_id}", response_model=ImprovementGoalRead)
def update_improvement_goal(
    goal_id: int,
    payload: ImprovementGoalUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    goal = session.get(models.ImprovementGoal, goal_id)
    if not goal or goal.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Goal not found")
    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(goal, key, value)
    goal.updated_at = datetime.utcnow()
    session.add(goal)
    return ImprovementGoalRead.model_validate(goal)


@router.post("/draft-diffs", response_model=DraftDiffRead, status_code=status.HTTP_201_CREATED)
def create_draft_diff(
    payload: DraftDiffCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    diff, tags = learning.record_draft_diff(
        session=session,
        user_id=user.id,
        source=payload.source,
        before_text=payload.before_text,
        after_text=payload.after_text,
        change_tags=payload.change_tags,
        draft_id=payload.draft_id,
    )
    learning.propose_profile_update(session, user.id, tags)
    return DraftDiffRead(
        id=diff.id,
        source=diff.source,
        draft_id=diff.draft_id,
        before_text=diff.before_text,
        after_text=diff.after_text,
        change_tags=diff.change_tags_json,
        created_at=diff.created_at,
    )


@router.patch("/adjustments/{adjustment_id}", response_model=PreferenceAdjustmentRead)
def update_adjustment(
    adjustment_id: int,
    payload: PreferenceAdjustmentUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    adjustment = session.get(models.PreferenceAdjustment, adjustment_id)
    if not adjustment or adjustment.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Adjustment not found")
    adjustment.status = payload.status
    adjustment.updated_at = datetime.utcnow()
    session.add(adjustment)
    return PreferenceAdjustmentRead.model_validate(adjustment)


@router.post("/adjustments/{adjustment_id}/apply")
def apply_learning_adjustment(
    adjustment_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    adjustment = session.get(models.LearningAdjustment, adjustment_id)
    if not adjustment or adjustment.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Adjustment not found")
    try:
        learning_loop.apply_adjustment(session, user, adjustment, require_approval=True)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return {
        "id": adjustment.id,
        "status": adjustment.status.value,
        "applied_at": adjustment.applied_at.isoformat() + "Z" if adjustment.applied_at else None,
        "rollback_ref": adjustment.rollback_ref,
    }


@router.post("/adjustments/{adjustment_id}/rollback")
def rollback_learning_adjustment(
    adjustment_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    adjustment = session.get(models.LearningAdjustment, adjustment_id)
    if not adjustment or adjustment.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Adjustment not found")
    learning_loop.rollback_adjustment(session, adjustment)
    return {
        "id": adjustment.id,
        "status": adjustment.status.value,
        "rollback_ref": adjustment.rollback_ref,
    }


@router.get("/implicit-patterns")
def list_implicit_patterns(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    stat_rows = (
        session.query(models.Setting)
        .filter(models.Setting.key.like(f"assistant_implicit_pattern:{user.id}:%"))
        .all()
    )
    policy_rows = (
        session.query(models.Setting)
        .filter(models.Setting.key.like(f"assistant_implicit_policy:{user.id}:%"))
        .all()
    )
    policy_stats_rows = (
        session.query(models.Setting)
        .filter(models.Setting.key.like(f"assistant_implicit_policy_stats:{user.id}:%"))
        .all()
    )
    policy_daily_rows = (
        session.query(models.Setting)
        .filter(models.Setting.key.like(f"assistant_implicit_policy_daily:{user.id}:%"))
        .all()
    )
    entries: dict[str, dict] = {
        pattern: {
            "pattern": pattern,
            "success": 0,
            "failure": 0,
            "score": 0,
            "bias": 0.0,
            "policy": "auto",
            "ask_forced": 0,
            "off_blocked": 0,
            "policy_trend": [],
            "trend_scale_max": 1,
        }
        for pattern in KNOWN_IMPLICIT_PATTERNS
    }
    for row in stat_rows:
        match = IMPLICIT_PATTERN_KEY_RE.match(row.key or "")
        if not match:
            continue
        pattern_user_id = int(match.group(1))
        pattern_name = match.group(2)
        if pattern_user_id != user.id:
            continue
        success = 0
        failure = 0
        if row.value:
            try:
                payload = json.loads(row.value)
                if isinstance(payload, dict):
                    success = int(payload.get("success", 0) or 0)
                    failure = int(payload.get("failure", 0) or 0)
            except Exception:
                success = 0
                failure = 0
        entry = entries.get(pattern_name)
        if not entry:
            entry = {
                "pattern": pattern_name,
                "success": 0,
                "failure": 0,
                "score": 0,
                "bias": 0.0,
                "policy": "auto",
                "ask_forced": 0,
                "off_blocked": 0,
                "policy_trend": [],
                "trend_scale_max": 1,
            }
            entries[pattern_name] = entry
        entry["success"] = success
        entry["failure"] = failure
        score = success - failure
        entry["score"] = score
        entry["bias"] = round(max(-0.15, min(0.18, 0.03 * score)), 4)
    for row in policy_rows:
        match = IMPLICIT_POLICY_KEY_RE.match(row.key or "")
        if not match:
            continue
        pattern_user_id = int(match.group(1))
        pattern_name = match.group(2)
        if pattern_user_id != user.id:
            continue
        policy = str(row.value or "").strip().lower()
        if policy not in ALLOWED_IMPLICIT_POLICIES:
            policy = "auto"
        entry = entries.get(pattern_name)
        if not entry:
            entry = {
                "pattern": pattern_name,
                "success": 0,
                "failure": 0,
                "score": 0,
                "bias": 0.0,
                "policy": "auto",
                "ask_forced": 0,
                "off_blocked": 0,
                "policy_trend": [],
                "trend_scale_max": 1,
            }
            entries[pattern_name] = entry
        entry["policy"] = policy
    for row in policy_stats_rows:
        match = IMPLICIT_POLICY_STATS_KEY_RE.match(row.key or "")
        if not match:
            continue
        pattern_user_id = int(match.group(1))
        pattern_name = match.group(2)
        if pattern_user_id != user.id:
            continue
        ask_forced = 0
        off_blocked = 0
        if row.value:
            try:
                payload = json.loads(row.value)
                if isinstance(payload, dict):
                    ask_forced = int(payload.get("ask_forced", 0) or 0)
                    off_blocked = int(payload.get("off_blocked", 0) or 0)
            except Exception:
                ask_forced = 0
                off_blocked = 0
        entry = entries.get(pattern_name)
        if not entry:
            entry = {
                "pattern": pattern_name,
                "success": 0,
                "failure": 0,
                "score": 0,
                "bias": 0.0,
                "policy": "auto",
                "ask_forced": 0,
                "off_blocked": 0,
                "policy_trend": [],
                "trend_scale_max": 1,
            }
            entries[pattern_name] = entry
        entry["ask_forced"] = ask_forced
        entry["off_blocked"] = off_blocked
    today = datetime.utcnow().date()
    recent_days = [(today - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]
    for row in policy_daily_rows:
        match = IMPLICIT_POLICY_DAILY_KEY_RE.match(row.key or "")
        if not match:
            continue
        pattern_user_id = int(match.group(1))
        pattern_name = match.group(2)
        if pattern_user_id != user.id:
            continue
        parsed_daily: dict[str, dict[str, int]] = {}
        if row.value:
            try:
                payload = json.loads(row.value)
                if isinstance(payload, dict):
                    for date_key, counts in payload.items():
                        if not isinstance(counts, dict):
                            continue
                        parsed_daily[str(date_key)] = {
                            "ask_forced": int(counts.get("ask_forced", 0) or 0),
                            "off_blocked": int(counts.get("off_blocked", 0) or 0),
                        }
            except Exception:
                parsed_daily = {}
        entry = entries.get(pattern_name)
        if not entry:
            entry = {
                "pattern": pattern_name,
                "success": 0,
                "failure": 0,
                "score": 0,
                "bias": 0.0,
                "policy": "auto",
                "ask_forced": 0,
                "off_blocked": 0,
                "policy_trend": [],
                "trend_scale_max": 1,
            }
            entries[pattern_name] = entry
        trend = []
        trend_values: list[int] = []
        for day in recent_days:
            counts = parsed_daily.get(day, {})
            ask_count = int(counts.get("ask_forced", 0) or 0)
            off_count = int(counts.get("off_blocked", 0) or 0)
            trend_values.extend([ask_count, off_count])
            trend.append(
                {
                    "date": day,
                    "ask_forced": ask_count,
                    "off_blocked": off_count,
                }
            )
        entry["policy_trend"] = trend
        entry["trend_scale_max"] = max([1] + trend_values)
    items = list(entries.values())
    items.sort(key=lambda item: (item["score"], item["success"]), reverse=True)
    return items


@router.post("/implicit-patterns/{pattern}/reset")
def reset_implicit_pattern(
    pattern: str,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    safe_pattern = re.sub(r"[^a-z0-9_\-]", "_", (pattern or "").strip().lower())
    if not safe_pattern:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid pattern")
    key = f"assistant_implicit_pattern:{user.id}:{safe_pattern}"
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row:
        return {"pattern": safe_pattern, "status": "not_found"}
    session.delete(row)
    return {"pattern": safe_pattern, "status": "reset"}


@router.post("/implicit-patterns/{pattern}/reset-policy-stats")
def reset_implicit_pattern_policy_stats(
    pattern: str,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    safe_pattern = re.sub(r"[^a-z0-9_\-]", "_", (pattern or "").strip().lower())
    if not safe_pattern:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid pattern")
    stats_key = f"assistant_implicit_policy_stats:{user.id}:{safe_pattern}"
    daily_key = f"assistant_implicit_policy_daily:{user.id}:{safe_pattern}"
    stats_row = session.query(models.Setting).filter(models.Setting.key == stats_key).first()
    daily_row = session.query(models.Setting).filter(models.Setting.key == daily_key).first()
    removed = False
    if stats_row:
        session.delete(stats_row)
        removed = True
    if daily_row:
        session.delete(daily_row)
        removed = True
    return {"pattern": safe_pattern, "status": "reset" if removed else "not_found"}


@router.post("/implicit-patterns/reset-policy-stats-all")
def reset_all_implicit_pattern_policy_stats(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    rows = (
        session.query(models.Setting)
        .filter(
            (models.Setting.key.like(f"assistant_implicit_policy_stats:{user.id}:%"))
            | (models.Setting.key.like(f"assistant_implicit_policy_daily:{user.id}:%"))
        )
        .all()
    )
    removed = 0
    for row in rows:
        session.delete(row)
        removed += 1
    return {"status": "reset", "removed": removed}


@router.post("/implicit-patterns/reset-all")
def reset_all_implicit_pattern_data(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    rows = (
        session.query(models.Setting)
        .filter(
            (models.Setting.key.like(f"assistant_implicit_pattern:{user.id}:%"))
            | (models.Setting.key.like(f"assistant_implicit_policy:{user.id}:%"))
            | (models.Setting.key.like(f"assistant_implicit_policy_stats:{user.id}:%"))
            | (models.Setting.key.like(f"assistant_implicit_policy_daily:{user.id}:%"))
        )
        .all()
    )
    removed = 0
    for row in rows:
        session.delete(row)
        removed += 1
    return {"status": "reset", "removed": removed}


@router.post("/implicit-patterns/{pattern}/policy")
def set_implicit_pattern_policy(
    pattern: str,
    payload: ImplicitPatternPolicyUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    safe_pattern = re.sub(r"[^a-z0-9_\-]", "_", (pattern or "").strip().lower())
    if not safe_pattern:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid pattern")
    policy = str(payload.policy or "").strip().lower()
    if policy not in ALLOWED_IMPLICIT_POLICIES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid policy")
    key = f"assistant_implicit_policy:{user.id}:{safe_pattern}"
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if policy == "auto":
        if row:
            session.delete(row)
        return {"pattern": safe_pattern, "policy": "auto", "status": "updated"}
    if row:
        row.value = policy
        session.add(row)
    else:
        session.add(models.Setting(key=key, value=policy))
    return {"pattern": safe_pattern, "policy": policy, "status": "updated"}
