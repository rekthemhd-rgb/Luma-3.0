from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from libs.core import models, second_brain
from libs.core.schemas import (
    MemoryLinkCreate,
    MemoryLinkRead,
    MemoryNodeCreate,
    MemoryNodeRead,
    MemoryRetrieveRequest,
    MemoryRetrieveResponse,
)

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/second-brain", tags=["second-brain"])

_CATEGORIES = {"inbox", "notes", "decisions", "projects", "lessons"}


def _validate_category(category: str) -> None:
    if category not in _CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported category: {category}",
        )


@router.post("/nodes", response_model=MemoryNodeRead, status_code=status.HTTP_201_CREATED)
def create_node(
    payload: MemoryNodeCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    _validate_category(payload.category)
    node = second_brain.create_node(
        session,
        user.id,
        payload.category,
        payload.content,
        title=payload.title,
        tags=payload.tags,
    )
    return MemoryNodeRead.model_validate(node)


@router.get("/nodes", response_model=list[MemoryNodeRead])
def list_nodes(
    category: str | None = Query(None),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    query = session.query(models.MemoryNode).filter(models.MemoryNode.user_id == user.id)
    if category:
        _validate_category(category)
        query = query.filter(models.MemoryNode.category == category)
    nodes = query.order_by(models.MemoryNode.updated_at.desc()).limit(50).all()
    return [MemoryNodeRead.model_validate(node) for node in nodes]


@router.post("/links", response_model=MemoryLinkRead, status_code=status.HTTP_201_CREATED)
def create_link(
    payload: MemoryLinkCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    source = session.get(models.MemoryNode, payload.source_node_id)
    target = session.get(models.MemoryNode, payload.target_node_id)
    if not source or not target or source.user_id != user.id or target.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory node not found")
    link = second_brain.create_link(
        session,
        user.id,
        payload.source_node_id,
        payload.target_node_id,
        payload.relation,
    )
    return MemoryLinkRead.model_validate(link)


@router.post("/retrieve", response_model=MemoryRetrieveResponse)
def retrieve_memory(
    payload: MemoryRetrieveRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    nodes, links, context_md = second_brain.retrieve_context(
        session,
        user.id,
        payload.query,
        categories=payload.categories,
        limit=payload.limit,
    )
    return MemoryRetrieveResponse(
        nodes=[MemoryNodeRead.model_validate(node) for node in nodes],
        links=[MemoryLinkRead.model_validate(link) for link in links],
        context_md=context_md,
    )
