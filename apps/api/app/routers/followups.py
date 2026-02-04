from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import FollowUpRead, FollowUpUpdate

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/follow-ups", tags=["follow-ups"])


@router.get("", response_model=list[FollowUpRead])
def list_follow_ups(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    follow_ups = (
        session.query(models.FollowUp)
        .filter(models.FollowUp.user_id == user.id)
        .order_by(models.FollowUp.due_at.asc())
        .all()
    )
    return [FollowUpRead.model_validate(item) for item in follow_ups]


@router.get("/open", response_model=list[FollowUpRead])
def list_open_follow_ups(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    follow_ups = (
        session.query(models.FollowUp)
        .filter(models.FollowUp.user_id == user.id, models.FollowUp.status == models.FollowUpStatus.OPEN)
        .order_by(models.FollowUp.due_at.asc())
        .all()
    )
    return [FollowUpRead.model_validate(item) for item in follow_ups]


@router.patch("/{follow_up_id}", response_model=FollowUpRead)
def update_follow_up(
    follow_up_id: int,
    payload: FollowUpUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    follow_up = session.get(models.FollowUp, follow_up_id)
    if not follow_up or follow_up.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Follow-up not found")

    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(follow_up, key, value)
    follow_up.updated_at = datetime.utcnow()
    session.add(follow_up)
    return FollowUpRead.model_validate(follow_up)
