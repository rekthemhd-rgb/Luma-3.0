from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models, second_brain
from libs.core.planner import plan_goal
from libs.core.schemas import GoalCreate, TaskRead

from ..celery_app import celery_app
from ..deps import enforce_kill_switch, get_db, require_roles

router = APIRouter(prefix="/goals", tags=["goals"])


@router.post("", response_model=TaskRead, status_code=status.HTTP_201_CREATED)
def create_goal(
    payload: GoalCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    goal_type = payload.goal_type.value
    memory_query = payload.payload.get("memory_query")
    if memory_query:
        _, _, memory_context = second_brain.retrieve_context(
            session,
            user.id,
            memory_query,
            limit=3,
        )
        if memory_context:
            payload.payload["memory_context"] = memory_context
    try:
        plan = plan_goal(goal_type, payload.payload).to_dict()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    task = models.Task(
        name=goal_type,
        description=payload.payload.get("description"),
        goal_type=goal_type,
        goal_payload=payload.payload,
        plan_json=plan,
        confirmed=payload.confirmed,
    )
    session.add(task)
    session.flush()

    run = models.TaskRun(task_id=task.id, status=models.TaskStatus.PENDING)
    session.add(run)
    session.flush()

    if os.getenv("ATLAS_DISABLE_CELERY", "false").lower() != "true":
        celery_app.send_task("worker.execute_plan", args=[task.id])

    return task
