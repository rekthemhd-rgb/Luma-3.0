from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import learning, models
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


@router.get("/adjustments", response_model=list[PreferenceAdjustmentRead])
def list_adjustments(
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
