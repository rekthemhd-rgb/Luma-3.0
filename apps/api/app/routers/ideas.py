from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import (
    DecisionLogCreate,
    DecisionLogRead,
    IdeaCreate,
    IdeaEvaluation,
    IdeaRead,
)

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/ideas", tags=["ideas"])


@router.post("", response_model=IdeaRead, status_code=status.HTTP_201_CREATED)
def create_idea(
    payload: IdeaCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    idea = models.Idea(
        user_id=user.id,
        title=payload.title,
        description=payload.description,
        source=payload.source or "text",
        status=models.IdeaStatus.CAPTURED,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(idea)
    session.flush()
    return IdeaRead.model_validate(idea)


@router.get("", response_model=list[IdeaRead])
def list_ideas(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    ideas = (
        session.query(models.Idea)
        .filter(models.Idea.user_id == user.id)
        .order_by(models.Idea.created_at.desc())
        .all()
    )
    return [IdeaRead.model_validate(idea) for idea in ideas]


@router.post("/{idea_id}/evaluate", response_model=IdeaRead)
def evaluate_idea(
    idea_id: int,
    payload: IdeaEvaluation,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    idea = session.get(models.Idea, idea_id)
    if not idea or idea.user_id != user.id:
        raise HTTPException(status_code=404, detail="Idea not found")
    idea.evaluation_json = payload.model_dump()
    idea.status = models.IdeaStatus.EVALUATED
    idea.updated_at = datetime.utcnow()
    session.add(idea)
    return IdeaRead.model_validate(idea)


@router.post("/{idea_id}/decision", response_model=DecisionLogRead)
def log_decision(
    idea_id: int,
    payload: DecisionLogCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    idea = session.get(models.Idea, idea_id)
    if not idea or idea.user_id != user.id:
        raise HTTPException(status_code=404, detail="Idea not found")
    decision = models.DecisionLog(
        user_id=user.id,
        idea_id=idea.id,
        decision=payload.decision,
        rationale=payload.rationale,
        alternatives_json=payload.alternatives,
        decided_at=datetime.utcnow(),
    )
    idea.status = models.IdeaStatus.DECIDED
    idea.updated_at = datetime.utcnow()
    session.add(decision)
    session.add(idea)
    session.flush()
    return DecisionLogRead.model_validate(decision)


@router.post("/{idea_id}/convert")
def convert_idea(
    idea_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    idea = session.get(models.Idea, idea_id)
    if not idea or idea.user_id != user.id:
        raise HTTPException(status_code=404, detail="Idea not found")
    task = models.Task(
        name=idea.title,
        description=idea.description,
        goal_type="idea",
        goal_payload={"idea_id": idea.id},
        created_at=datetime.utcnow(),
    )
    project = models.DevProject(
        name=idea.title,
        repo_url_or_path=idea.description[:255],
        stack=None,
        goals=[idea.title],
        tasks=[{"title": "Initial spike", "status": "proposed"}],
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(task)
    session.add(project)
    idea.status = models.IdeaStatus.CONVERTED
    idea.updated_at = datetime.utcnow()
    session.add(idea)
    session.flush()
    return {"idea_id": idea.id, "task_id": task.id, "project_id": project.id}
