from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from libs.core import autonomy, models
from libs.core.schemas import MemoryItemCreate, MemoryItemRead

from ..deps import enforce_kill_switch, get_db, require_roles

router = APIRouter(prefix="/memory-items", tags=["memory-items"])

BANNED_KEYWORDS = {"password", "secret", "api_key", "token", "private_key"}


def _reject_secrets(content: str, source: str | None, tags: list[str] | None) -> None:
    haystack = " ".join([content or "", source or "", " ".join(tags or [])]).lower()
    if any(keyword in haystack for keyword in BANNED_KEYWORDS):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Memory content appears to contain secrets",
        )


@router.get("", response_model=list[MemoryItemRead])
def list_items(session: Session = Depends(get_db)):
    return session.query(models.MemoryItem).all()


@router.post("", response_model=MemoryItemRead, status_code=status.HTTP_201_CREATED)
def create_item(
    payload: MemoryItemCreate,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    _reject_secrets(payload.content, payload.source, payload.tags)
    item = models.MemoryItem(
        user_id=payload.user_id,
        type=payload.type,
        content=payload.content,
        source=payload.source,
        confidence=payload.confidence,
        ttl_expires_at=payload.ttl_expires_at,
        tags=payload.tags,
    )
    if session.bind and session.bind.dialect.name == "postgresql":
        tags_text = " ".join(payload.tags or [])
        item.search_vector = func.to_tsvector("english", f"{payload.content} {tags_text}")
    session.add(item)
    session.flush()
    return item


@router.get("/{item_id}", response_model=MemoryItemRead)
def get_item(item_id: int, session: Session = Depends(get_db)):
    item = session.get(models.MemoryItem, item_id)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory item not found")
    return item


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(
    item_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    item = session.get(models.MemoryItem, item_id)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory item not found")
    approval = autonomy.ensure_approved_or_request(
        session,
        user.id,
        "delete_data",
        {"kind": "memory_item", "memory_id": item_id},
        summary_md=f"Delete memory item {item_id}",
    )
    if approval:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"approval_id": approval.id, "message": "Approval required to delete memory"},
        )
    session.delete(item)
    return None
