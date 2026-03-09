from __future__ import annotations

import os
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import autonomy, models
from libs.core.schemas import TaskCreate, TaskRead, TaskRunRead

from ..celery_app import celery_app
from ..deps import enforce_kill_switch, get_db, require_roles

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("", response_model=list[TaskRead])
def list_tasks(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    return session.query(models.Task).all()


@router.post("", response_model=TaskRead, status_code=status.HTTP_201_CREATED)
def create_task(
    payload: TaskCreate,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    task = models.Task(name=payload.name, description=payload.description)
    session.add(task)
    session.flush()
    return task


@router.get("/{task_id}", response_model=TaskRead)
def get_task(
    task_id: int,
    session: Session = Depends(get_db),
):
    task = session.get(models.Task, task_id)
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return task


@router.put("/{task_id}", response_model=TaskRead)
def update_task(
    task_id: int,
    payload: TaskCreate,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    task = session.get(models.Task, task_id)
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    task.name = payload.name
    task.description = payload.description
    session.add(task)
    return task


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(
    task_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    task = session.get(models.Task, task_id)
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    approval = autonomy.ensure_approved_or_request(
        session,
        user.id,
        "delete_data",
        {"kind": "task", "task_id": task_id},
        summary_md=f"Delete task {task_id}",
    )
    if approval:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"approval_id": approval.id, "message": "Approval required to delete task"},
        )
    session.delete(task)
    return None


@router.post("/{task_id}/run", response_model=TaskRunRead, status_code=status.HTTP_201_CREATED)
def run_task(
    task_id: int,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    task = session.get(models.Task, task_id)
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    run = models.TaskRun(task_id=task.id, status=models.TaskStatus.PENDING)
    session.add(run)
    session.flush()
    if os.getenv("JARVIS_DISABLE_CELERY", "false").lower() != "true":
        celery_app.send_task("worker.execute_plan", args=[task.id])
    return run


@router.post("/{task_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
def cancel_task(
    task_id: int,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    task = session.get(models.Task, task_id)
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    run = (
        session.query(models.TaskRun)
        .filter(models.TaskRun.task_id == task.id)
        .order_by(models.TaskRun.id.desc())
        .first()
    )
    if not run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task run not found")
    run.status = models.TaskStatus.FAILED
    run.finished_at = datetime.utcnow()
    session.add(run)
    task.report_md = "# Summary\nCancelled\n\n# Actions\n- Cancel task\n\n# Results\n- Task run cancelled\n\n# Recommendations\nReview task inputs before retrying."
    session.add(task)
    return {"status": "cancelled"}

