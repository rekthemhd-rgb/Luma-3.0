from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.improvement_loop import build_patch_plan, seed_ticket_from_request

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/improvements", tags=["improvements"])


class ImprovementCreate(BaseModel):
    text: str = Field(..., min_length=1)


class ClarifyRequest(BaseModel):
    title: str | None = None
    acceptance_criteria_md: str | None = None


class PatchSetCreate(BaseModel):
    diff: str
    test_results_json: dict[str, Any] | None = None


@router.post("", status_code=status.HTTP_201_CREATED)
def create_improvement(
    payload: ImprovementCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    improvement = models.ImprovementRequest(
        user_id=user.id,
        text=payload.text.strip(),
        status=models.ImprovementRequestStatus.CAPTURED,
    )
    session.add(improvement)
    session.flush()
    return improvement


@router.get("")
def list_improvements(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return (
        session.query(models.ImprovementRequest)
        .filter(models.ImprovementRequest.user_id == user.id)
        .order_by(models.ImprovementRequest.created_at.desc())
        .all()
    )


@router.post("/{improvement_id}/clarify", status_code=status.HTTP_201_CREATED)
def clarify_improvement(
    improvement_id: int,
    payload: ClarifyRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    improvement = (
        session.query(models.ImprovementRequest)
        .filter(
            models.ImprovementRequest.id == improvement_id,
            models.ImprovementRequest.user_id == user.id,
        )
        .first()
    )
    if not improvement:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Improvement request not found")
    ticket = seed_ticket_from_request(
        session,
        improvement,
        title=payload.title,
        acceptance_criteria_md=payload.acceptance_criteria_md,
    )
    session.flush()
    return ticket


@router.get("/{improvement_id}/tickets")
def list_tickets(
    improvement_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    improvement = (
        session.query(models.ImprovementRequest)
        .filter(
            models.ImprovementRequest.id == improvement_id,
            models.ImprovementRequest.user_id == user.id,
        )
        .first()
    )
    if not improvement:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Improvement request not found")
    return (
        session.query(models.DevTicket)
        .filter(models.DevTicket.improvement_id == improvement_id)
        .order_by(models.DevTicket.created_at.desc())
        .all()
    )


@router.get("/tickets")
def list_all_tickets(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return (
        session.query(models.DevTicket)
        .join(models.ImprovementRequest, models.DevTicket.improvement_id == models.ImprovementRequest.id)
        .filter(models.ImprovementRequest.user_id == user.id)
        .order_by(models.DevTicket.created_at.desc())
        .all()
    )


@router.post("/tickets/{ticket_id}/plan")
def plan_ticket(
    ticket_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    ticket = (
        session.query(models.DevTicket)
        .join(models.ImprovementRequest, models.DevTicket.improvement_id == models.ImprovementRequest.id)
        .filter(models.DevTicket.id == ticket_id, models.ImprovementRequest.user_id == user.id)
        .first()
    )
    if not ticket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    ticket.plan_json = build_patch_plan(ticket.title)
    ticket.status = models.DevTicketStatus.PLANNED
    ticket.updated_at = datetime.utcnow()
    session.add(ticket)
    session.flush()
    return ticket


@router.post("/tickets/{ticket_id}/patches", status_code=status.HTTP_201_CREATED)
def create_patch_set(
    ticket_id: int,
    payload: PatchSetCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    ticket = (
        session.query(models.DevTicket)
        .join(models.ImprovementRequest, models.DevTicket.improvement_id == models.ImprovementRequest.id)
        .filter(models.DevTicket.id == ticket_id, models.ImprovementRequest.user_id == user.id)
        .first()
    )
    if not ticket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    patch_set = models.PatchSet(
        ticket_id=ticket.id,
        diff=payload.diff,
        test_results_json=payload.test_results_json,
        status=models.PatchSetStatus.REVIEW,
    )
    session.add(patch_set)
    ticket.status = models.DevTicketStatus.IN_PROGRESS
    ticket.updated_at = datetime.utcnow()
    session.add(ticket)
    session.flush()
    return patch_set


@router.get("/patches/{patch_id}")
def get_patch_set(
    patch_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    patch_set = (
        session.query(models.PatchSet)
        .join(models.DevTicket, models.PatchSet.ticket_id == models.DevTicket.id)
        .join(models.ImprovementRequest, models.DevTicket.improvement_id == models.ImprovementRequest.id)
        .filter(models.PatchSet.id == patch_id, models.ImprovementRequest.user_id == user.id)
        .first()
    )
    if not patch_set:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patch set not found")
    return patch_set
