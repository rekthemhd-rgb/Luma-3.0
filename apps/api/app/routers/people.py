from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import autonomy, models
from libs.core.schemas import (
    ApprovalRequestRead,
    PersonAssignCurrentFaceRequest,
    PersonAssignRequest,
    PersonForgetResponse,
    PersonLabelCreate,
    PersonLabelRead,
    PersonPersistLabelRequest,
)

from ..deps import get_current_user, get_db
from ..event_bus import event_bus
from .hud import create_hud_card

router = APIRouter(prefix="/people", tags=["people"])


@router.get("/labels", response_model=list[PersonLabelRead])
def list_labels(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    labels = (
        session.query(models.PersonLabel)
        .filter(models.PersonLabel.user_id == user.id)
        .order_by(models.PersonLabel.display_name.asc())
        .all()
    )
    return [PersonLabelRead.model_validate(label) for label in labels]


@router.post("/labels", response_model=PersonLabelRead, status_code=status.HTTP_201_CREATED)
def create_label(
    payload: PersonLabelCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    label = models.PersonLabel(
        user_id=user.id,
        display_name=payload.display_name,
    )
    session.add(label)
    session.flush()
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"person_label_created:{label.id}",
            path="/people/labels",
            method="POST",
        )
    )
    return PersonLabelRead.model_validate(label)


@router.post("/assign", response_model=PersonLabelRead)
def assign_label(
    payload: PersonAssignRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    label = session.get(models.PersonLabel, payload.person_label_id)
    if not label or label.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Person label not found")
    asset = session.get(models.FileAsset, payload.asset_id)
    if not asset or asset.owner_user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
    face = (
        session.query(models.FaceInstance)
        .filter(
            models.FaceInstance.asset_id == payload.asset_id,
            models.FaceInstance.face_id == payload.face_id,
        )
        .first()
    )
    if not face:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Face instance not found")
    face.person_label_id = label.id
    session.add(face)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"person_label_assigned:{label.id}:asset:{asset.id}:face:{face.face_id}",
            path="/people/assign",
            method="POST",
        )
    )
    return PersonLabelRead.model_validate(label)


@router.post("/assign_current_face", response_model=PersonLabelRead)
def assign_current_face(
    payload: PersonAssignCurrentFaceRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    vision_session = session.get(models.VisionSession, payload.session_id)
    if not vision_session or vision_session.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vision session not found")
    track = (
        session.query(models.FaceTrack)
        .filter(models.FaceTrack.session_id == payload.session_id)
        .order_by(models.FaceTrack.last_seen_ts.desc())
        .first()
    )
    if not track:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Face track not found")
    label = None
    if payload.person_label_id:
        label = session.get(models.PersonLabel, payload.person_label_id)
    elif payload.display_name:
        label = (
            session.query(models.PersonLabel)
            .filter(
                models.PersonLabel.user_id == user.id,
                models.PersonLabel.display_name.ilike(payload.display_name),
            )
            .first()
        )
        if not label:
            label = models.PersonLabel(user_id=user.id, display_name=payload.display_name)
            session.add(label)
            session.flush()
    if not label or label.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Person label not found")
    track.person_label_id = label.id
    session.add(track)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"person_label_assigned_face_track:{label.id}:session:{payload.session_id}:track:{track.track_id}",
            path="/people/assign_current_face",
            method="POST",
        )
    )
    create_hud_card(
        session,
        user.id,
        "overlay_label",
        {
            "x": track.bbox_json.get("x"),
            "y": track.bbox_json.get("y"),
            "w": track.bbox_json.get("w"),
            "h": track.bbox_json.get("h"),
            "text": label.display_name,
            "priority": 70,
            "ttl_ms": 1000,
            "pinned": False,
        },
        priority=70,
    )
    event_bus.publish(
        "overlay_label",
        {
            "x": track.bbox_json.get("x"),
            "y": track.bbox_json.get("y"),
            "w": track.bbox_json.get("w"),
            "h": track.bbox_json.get("h"),
            "text": label.display_name,
            "priority": 70,
            "ttl_ms": 1000,
        },
    )
    return PersonLabelRead.model_validate(label)


@router.post("/persist_label", response_model=ApprovalRequestRead)
def persist_label(
    payload: PersonPersistLabelRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    label = session.get(models.PersonLabel, payload.person_label_id)
    if not label or label.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Person label not found")
    approval = models.ApprovalRequest(
        user_id=user.id,
        action_type="persist_person_label",
        action_payload_json={"person_label_id": label.id},
        summary_md=f"Persist face embedding for {label.display_name}.",
        status=models.ApprovalStatus.PENDING,
        created_at=datetime.utcnow(),
    )
    session.add(approval)
    session.flush()
    event_bus.publish("new_approval", {"approval_id": approval.id, "action_type": "persist_person_label"})
    return ApprovalRequestRead.model_validate(approval)


@router.post("/labels/{label_id}/forget", response_model=PersonForgetResponse)
def forget_person(
    label_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    label = session.get(models.PersonLabel, label_id)
    if not label or label.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Person label not found")
    approval = autonomy.ensure_approved_or_request(
        session,
        user.id,
        "delete_data",
        {"kind": "person_label_forget", "label_id": label_id},
        summary_md=f"Forget person label {label_id}",
    )
    if approval:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"approval_id": approval.id, "message": "Approval required to forget person"},
        )
    deleted = (
        session.query(models.FaceEmbedding)
        .filter(models.FaceEmbedding.person_label_id == label.id)
        .delete(synchronize_session=False)
    )
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"person_label_forget:{label.id}:embeddings:{deleted}",
            path=f"/people/labels/{label_id}/forget",
            method="POST",
        )
    )
    return PersonForgetResponse(deleted_embeddings=deleted)
