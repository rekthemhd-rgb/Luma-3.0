from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import TaskRunRead

from ..deps import get_db

router = APIRouter(prefix="/task-runs", tags=["task-runs"])


@router.get("", response_model=list[TaskRunRead])
def list_task_runs(session: Session = Depends(get_db)):
    return session.query(models.TaskRun).all()


@router.get("/{run_id}", response_model=TaskRunRead)
def get_task_run(run_id: int, session: Session = Depends(get_db)):
    run = session.get(models.TaskRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Task run not found")
    return run
