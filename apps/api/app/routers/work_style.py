from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import WorkStyleRead, WorkStyleUpdate
from libs.core.workstyle import apply_updates, get_or_create_work_style

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/work-style", tags=["work-style"])


@router.get("", response_model=WorkStyleRead)
def read_work_style(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    profile = get_or_create_work_style(session, user.id)
    return WorkStyleRead.model_validate(profile)


@router.patch("", response_model=WorkStyleRead)
def update_work_style(
    payload: WorkStyleUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    profile = get_or_create_work_style(session, user.id)
    updates = payload.model_dump(exclude_unset=True)
    apply_updates(profile, updates)
    session.add(profile)
    return WorkStyleRead.model_validate(profile)
