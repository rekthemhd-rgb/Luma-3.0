from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import cast, func, or_, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from libs.core import autonomy, models
from libs.core.schemas import MemoryForget, MemoryItemCreate, MemoryItemRead, MemorySearchResult

from ..deps import enforce_kill_switch, get_db, require_roles

router = APIRouter(prefix="/memory", tags=["memory"])

BANNED_KEYWORDS = {"password", "secret", "api_key", "token", "private_key"}


def _reject_secrets(content: str, source: str | None, tags: list[str] | None) -> None:
    haystack = " ".join([content or "", source or "", " ".join(tags or [])]).lower()
    if any(keyword in haystack for keyword in BANNED_KEYWORDS):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Memory content appears to contain secrets",
        )


def _set_search_vector(session: Session, item: models.MemoryItem) -> None:
    if session.bind and session.bind.dialect.name == "postgresql":
        tags_text = " ".join(item.tags or [])
        item.search_vector = func.to_tsvector("english", f"{item.content} {tags_text}")


@router.post("", response_model=MemoryItemRead, status_code=status.HTTP_201_CREATED)
def create_memory(
    payload: MemoryItemCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    _reject_secrets(payload.content, payload.source, payload.tags)
    user_id = payload.user_id if payload.user_id is not None else user.id
    item = models.MemoryItem(
        user_id=user_id,
        type=payload.type,
        content=payload.content,
        source=payload.source,
        confidence=payload.confidence,
        ttl_expires_at=payload.ttl_expires_at,
        tags=payload.tags,
    )
    _set_search_vector(session, item)
    session.add(item)
    session.flush()
    return item


@router.get("/search", response_model=MemorySearchResult)
def search_memory(
    q: str = Query(..., min_length=1),
    memory_type: models.MemoryType | None = Query(None, alias="type"),
    user_id: int | None = None,
    session: Session = Depends(get_db),
):
    query = select(models.MemoryItem)
    if memory_type:
        query = query.where(models.MemoryItem.type == memory_type)
    if user_id:
        query = query.where(models.MemoryItem.user_id == user_id)

    if session.bind and session.bind.dialect.name == "postgresql":
        query = query.where(
            models.MemoryItem.search_vector.op("@@")(func.plainto_tsquery("english", q))
        )
        query = query.order_by(text("ts_rank(search_vector, plainto_tsquery('english', :q)) DESC")).params(
            q=q
        )
    else:
        query = query.where(
            or_(
                models.MemoryItem.content.ilike(f"%{q}%"),
                models.MemoryItem.source.ilike(f"%{q}%"),
            )
        )

    results = session.execute(query.limit(50)).scalars().all()
    return MemorySearchResult(items=results)


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_memory(
    memory_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    item = session.get(models.MemoryItem, memory_id)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found")
    approval = autonomy.ensure_approved_or_request(
        session,
        user.id,
        "delete_data",
        {"kind": "memory_item", "memory_id": memory_id},
        summary_md=f"Delete memory item {memory_id}",
    )
    if approval:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"approval_id": approval.id, "message": "Approval required to delete memory"},
        )
    session.delete(item)
    return None


@router.post("/forget")
def forget_memory(
    payload: MemoryForget,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    query = session.query(models.MemoryItem).filter(models.MemoryItem.user_id == user.id)
    if payload.type:
        query = query.filter(models.MemoryItem.type == payload.type)
    if payload.source:
        query = query.filter(models.MemoryItem.source == payload.source)
    if payload.tag:
        if session.bind and session.bind.dialect.name == "postgresql":
            query = query.filter(cast(models.MemoryItem.tags, JSONB).contains([payload.tag]))
        else:
            query = query.filter(models.MemoryItem.tags.contains([payload.tag]))

    deleted = query.delete(synchronize_session=False)
    return {"deleted": deleted}
