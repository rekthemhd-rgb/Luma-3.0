from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from libs.core import approvals, data_access, models
from libs.core.schemas import (
    DataExportRequest,
    DataExportResponse,
    DataItemRead,
    DataQueryRequest,
    DataQueryResponse,
    DataQueryResult,
)

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/data", tags=["data"])

SENSITIVE_COLLECTIONS = {"memory", "conversation", "vault"}


@router.post("/query", response_model=DataQueryResponse)
def query_data(
    payload: DataQueryRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    query_text = payload.q.strip()
    if not query_text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Query cannot be empty")

    filters = payload.filters or None
    collections = filters.collections if filters else None
    limit = filters.limit if filters else 20
    if not collections:
        collections = ["memory", "conversation", "vault", "project", "ticket"]

    if user.role != models.UserRole.OWNER:
        blocked = SENSITIVE_COLLECTIONS.intersection(collections)
        if blocked:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner role required")

    results: list[DataQueryResult] = []
    for collection in collections:
        if collection == "memory":
            results.extend(_query_memory(session, user.id, query_text, limit))
        elif collection == "conversation":
            results.extend(_query_conversations(session, user.id, query_text, limit))
        elif collection == "vault":
            results.extend(_query_vault(session, user.id, query_text, limit))
        elif collection == "project":
            results.extend(_query_projects(session, user.id, query_text, limit))
        elif collection == "ticket":
            results.extend(_query_tickets(session, user.id, query_text, limit))

    return DataQueryResponse(results=results[:limit])


@router.get("/item/{result_id}", response_model=DataItemRead)
def get_data_item(
    result_id: str,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    try:
        collection, item_id = data_access.parse_result_id(result_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if user.role != models.UserRole.OWNER and collection in SENSITIVE_COLLECTIONS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner role required")

    if collection == "memory":
        memory = (
            session.query(models.MemoryItem)
            .filter(models.MemoryItem.user_id == user.id)
            .filter(models.MemoryItem.id == item_id)
            .first()
        )
        if not memory:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
        return DataItemRead(
            id=result_id,
            collection=collection,
            title=f"Memory {memory.id}",
            content=memory.content,
            metadata={"tags": memory.tags or [], "source": memory.source, "created_at": memory.created_at},
        )

    if collection == "conversation":
        summary = (
            session.query(models.ConversationSummary)
            .join(models.ConversationSession, models.ConversationSummary.session_id == models.ConversationSession.id)
            .filter(models.ConversationSession.user_id == user.id)
            .filter(models.ConversationSummary.id == item_id)
            .first()
        )
        if not summary:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
        return DataItemRead(
            id=result_id,
            collection=collection,
            title=f"Conversation Summary {summary.id}",
            content=summary.summary_md,
            metadata={
                "decisions": summary.decisions_json,
                "actions": summary.actions_json,
                "follow_ups": summary.follow_ups_json,
            },
        )

    if collection == "vault":
        asset = (
            session.query(models.FileAsset)
            .filter(models.FileAsset.owner_user_id == user.id)
            .filter(models.FileAsset.id == item_id)
            .first()
        )
        if not asset:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
        return DataItemRead(
            id=result_id,
            collection=collection,
            title=Path(asset.original_path).name,
            content=asset.original_path,
            metadata={"mime": asset.mime, "size": asset.size, "stored_path": asset.stored_path},
        )

    if collection == "project":
        project = (
            session.query(models.ProjectContext)
            .filter(models.ProjectContext.user_id == user.id)
            .filter(models.ProjectContext.id == item_id)
            .first()
        )
        if not project:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
        return DataItemRead(
            id=result_id,
            collection=collection,
            title=project.name,
            content=project.summary,
            metadata={
                "stakeholders": project.stakeholders_json,
                "commitments": project.commitments_json,
                "open_questions": project.open_questions_json,
                "next_actions": project.next_actions_json,
            },
        )

    if collection == "ticket":
        ticket = (
            session.query(models.DevTicket)
            .join(models.ImprovementRequest, models.DevTicket.improvement_id == models.ImprovementRequest.id)
            .filter(models.ImprovementRequest.user_id == user.id)
            .filter(models.DevTicket.id == item_id)
            .first()
        )
        if not ticket:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
        return DataItemRead(
            id=result_id,
            collection=collection,
            title=ticket.title,
            content=ticket.acceptance_criteria_md,
            metadata={"status": ticket.status.value, "dod": ticket.dod_checklist_md},
        )

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not supported")


@router.post("/export", response_model=DataExportResponse)
def export_data(
    payload: DataExportRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if user.role != models.UserRole.OWNER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner role required")
    if not payload.result_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing result ids")
    if _requires_export_approval(payload.mode):
        approval = models.ApprovalRequest(
            user_id=user.id,
            action_type="data_export",
            action_payload_json=approvals.redact_payload(payload.model_dump()),
            summary_md=f"Data export ({payload.mode}) to {payload.target_path}.",
        )
        session.add(approval)
        session.flush()
        raise HTTPException(
            status_code=409,
            detail={"approval_id": approval.id, "message": "Approval required for export"},
        )
    try:
        results = data_access.export_results(
            session,
            user,
            payload.result_ids,
            payload.target_path,
            payload.mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return DataExportResponse(
        results=[
            {"result_id": result.result_id, "target_path": result.target_path, "mode": result.mode}
            for result in results
        ]
    )


def _requires_export_approval(mode: str) -> bool:
    return mode in {"move", "delete"}


def _make_snippet(text: str, max_len: int = 160) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_len:
        return cleaned
    return f"{cleaned[:max_len]}..."


def _query_memory(session: Session, user_id: int, query: str, limit: int) -> list[DataQueryResult]:
    memories = (
        session.query(models.MemoryItem)
        .filter(models.MemoryItem.user_id == user_id)
        .filter(models.MemoryItem.content.ilike(f"%{query}%"))
        .order_by(models.MemoryItem.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        DataQueryResult(
            id=f"memory:{memory.id}",
            collection="memory",
            title=f"Memory {memory.id}",
            snippet=_make_snippet(memory.content),
            created_at=memory.created_at,
            metadata={"tags": memory.tags or []},
        )
        for memory in memories
    ]


def _query_conversations(session: Session, user_id: int, query: str, limit: int) -> list[DataQueryResult]:
    summaries = (
        session.query(models.ConversationSummary)
        .join(models.ConversationSession, models.ConversationSummary.session_id == models.ConversationSession.id)
        .filter(models.ConversationSession.user_id == user_id)
        .filter(models.ConversationSummary.summary_md.ilike(f"%{query}%"))
        .order_by(models.ConversationSummary.id.desc())
        .limit(limit)
        .all()
    )
    return [
        DataQueryResult(
            id=f"conversation:{summary.id}",
            collection="conversation",
            title=f"Conversation {summary.id}",
            snippet=_make_snippet(summary.summary_md),
            created_at=None,
            metadata={"decisions": summary.decisions_json, "actions": summary.actions_json},
        )
        for summary in summaries
    ]


def _query_vault(session: Session, user_id: int, query: str, limit: int) -> list[DataQueryResult]:
    assets = (
        session.query(models.FileAsset)
        .outerjoin(models.AssetText, models.AssetText.asset_id == models.FileAsset.id)
        .filter(models.FileAsset.owner_user_id == user_id)
        .filter(
            or_(
                models.FileAsset.original_path.ilike(f"%{query}%"),
                models.AssetText.text.ilike(f"%{query}%"),
            )
        )
        .order_by(models.FileAsset.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        DataQueryResult(
            id=f"vault:{asset.id}",
            collection="vault",
            title=Path(asset.original_path).name,
            snippet=_make_snippet(asset.original_path),
            created_at=asset.created_at,
            metadata={"mime": asset.mime, "size": asset.size},
        )
        for asset in assets
    ]


def _query_projects(session: Session, user_id: int, query: str, limit: int) -> list[DataQueryResult]:
    projects = (
        session.query(models.ProjectContext)
        .filter(models.ProjectContext.user_id == user_id)
        .filter(
            or_(
                models.ProjectContext.name.ilike(f"%{query}%"),
                models.ProjectContext.summary.ilike(f"%{query}%"),
            )
        )
        .order_by(models.ProjectContext.updated_at.desc())
        .limit(limit)
        .all()
    )
    return [
        DataQueryResult(
            id=f"project:{project.id}",
            collection="project",
            title=project.name,
            snippet=_make_snippet(project.summary),
            created_at=project.updated_at,
            metadata={"project_key": project.project_key},
        )
        for project in projects
    ]


def _query_tickets(session: Session, user_id: int, query: str, limit: int) -> list[DataQueryResult]:
    tickets = (
        session.query(models.DevTicket)
        .join(models.ImprovementRequest, models.DevTicket.improvement_id == models.ImprovementRequest.id)
        .filter(models.ImprovementRequest.user_id == user_id)
        .filter(
            or_(
                models.DevTicket.title.ilike(f"%{query}%"),
                models.DevTicket.acceptance_criteria_md.ilike(f"%{query}%"),
                models.DevTicket.dod_checklist_md.ilike(f"%{query}%"),
            )
        )
        .order_by(models.DevTicket.updated_at.desc())
        .limit(limit)
        .all()
    )
    return [
        DataQueryResult(
            id=f"ticket:{ticket.id}",
            collection="ticket",
            title=ticket.title,
            snippet=_make_snippet(ticket.acceptance_criteria_md),
            created_at=ticket.updated_at,
            metadata={"status": ticket.status.value},
        )
        for ticket in tickets
    ]
