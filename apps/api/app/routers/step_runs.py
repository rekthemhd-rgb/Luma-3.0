from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import StepRunRead

from ..deps import get_db

router = APIRouter(prefix="/step-runs", tags=["step-runs"])


@router.get("", response_model=list[StepRunRead])
def list_step_runs(session: Session = Depends(get_db)):
    return session.query(models.StepRun).all()


@router.get("/{step_id}", response_model=StepRunRead)
def get_step_run(step_id: int, session: Session = Depends(get_db)):
    step = session.get(models.StepRun, step_id)
    if not step:
        raise HTTPException(status_code=404, detail="Step run not found")
    return step
