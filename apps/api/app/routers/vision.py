from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models, vision_storage
from libs.core.schemas import (
    ApprovalRequestRead,
    FaceTrackRead,
    FaceTrackUpsertRequest,
    VisionObservationCreate,
    VisionObservationRead,
    VisionSnapshotCreate,
    VisionSnapshotRead,
    VisionSessionRead,
    VisionSessionStartResponse,
    VisionSessionStopRequest,
)

from ..deps import get_current_user, get_db, require_device_scopes
from ..event_bus import event_bus
from .hud import create_hud_card

router = APIRouter(prefix="/vision", tags=["vision"])


def _upsert_setting(session: Session, key: str, value: str) -> None:
    setting = session.query(models.Setting).filter(models.Setting.key == key).first()
    if setting:
        setting.value = value
        session.add(setting)
        return
    session.add(models.Setting(key=key, value=value))


def _resolve_device_user(session: Session, device_token: models.DeviceToken) -> models.User:
    if not device_token.device or not device_token.device.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device is not assigned to a user")
    user = session.get(models.User, device_token.device.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device user not found")
    return user


def _observation_to_read(observation: models.VisionObservation) -> VisionObservationRead:
    return VisionObservationRead(
        session_id=observation.session_id,
        ts=observation.ts,
        ocr_text=observation.ocr_text,
        objects_json=observation.objects_json,
        scene_summary=observation.scene_summary,
    )


@router.post("/session/start", response_model=VisionSessionStartResponse)
def start_session(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = models.VisionSession(
        user_id=user.id,
        started_at=datetime.utcnow(),
        status="active",
    )
    session.add(record)
    session.flush()
    return VisionSessionStartResponse(
        session_id=record.id,
        status=record.status,
        started_at=record.started_at,
    )


@router.post("/device/session/start", response_model=VisionSessionStartResponse)
def start_device_session(
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("vision:write")),
):
    user = _resolve_device_user(session, device_token)
    record = (
        session.query(models.VisionSession)
        .filter(
            models.VisionSession.user_id == user.id,
            models.VisionSession.status == "active",
        )
        .order_by(models.VisionSession.started_at.desc())
        .first()
    )
    if not record:
        record = models.VisionSession(
            user_id=user.id,
            started_at=datetime.utcnow(),
            status="active",
        )
        session.add(record)
        session.flush()
    _upsert_setting(session, "deskcam_active_session_id", str(record.id))
    _upsert_setting(session, "deskcam_active_device_id", str(device_token.device_id))
    return VisionSessionStartResponse(
        session_id=record.id,
        status=record.status,
        started_at=record.started_at,
    )


@router.post("/session/stop", response_model=VisionSessionRead)
def stop_session(
    payload: VisionSessionStopRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = session.get(models.VisionSession, payload.session_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vision session not found")
    record.status = "stopped"
    record.ended_at = datetime.utcnow()
    session.add(record)
    return VisionSessionRead.model_validate(record)


@router.post("/device/session/stop", response_model=VisionSessionRead)
def stop_device_session(
    payload: VisionSessionStopRequest,
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("vision:write")),
):
    user = _resolve_device_user(session, device_token)
    record = session.get(models.VisionSession, payload.session_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vision session not found")
    record.status = "stopped"
    record.ended_at = datetime.utcnow()
    session.add(record)
    setting = session.query(models.Setting).filter(models.Setting.key == "deskcam_active_session_id").first()
    if setting and setting.value == str(record.id):
        setting.value = ""
        session.add(setting)
    return VisionSessionRead.model_validate(record)


@router.get("/device/session/active", response_model=VisionSessionRead)
def active_device_session(
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("vision:write")),
):
    user = _resolve_device_user(session, device_token)
    record = (
        session.query(models.VisionSession)
        .filter(
            models.VisionSession.user_id == user.id,
            models.VisionSession.status == "active",
        )
        .order_by(models.VisionSession.started_at.desc())
        .first()
    )
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vision session not found")
    return VisionSessionRead.model_validate(record)


@router.get("/session/{session_id}/latest", response_model=VisionObservationRead)
def latest_observation(
    session_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = session.get(models.VisionSession, session_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vision session not found")
    observation = (
        session.query(models.VisionObservation)
        .filter(models.VisionObservation.session_id == session_id)
        .order_by(models.VisionObservation.ts.desc())
        .first()
    )
    if not observation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No observations")
    return _observation_to_read(observation)


@router.post("/session/{session_id}/observation", response_model=VisionObservationRead)
def ingest_observation(
    session_id: int,
    payload: VisionObservationCreate,
    session: Session = Depends(get_db),
    _: None = Depends(require_device_scopes("vision:write")),
):
    record = session.get(models.VisionSession, session_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vision session not found")
    observation = models.VisionObservation(
        session_id=session_id,
        ts=payload.ts or datetime.utcnow(),
        ocr_text=payload.ocr_text,
        objects_json=payload.objects_json,
        scene_summary=payload.scene_summary,
    )
    session.add(observation)
    session.flush()
    if observation.scene_summary:
        create_hud_card(
            session,
            record.user_id,
            "overlay_hint",
            {"text": observation.scene_summary, "ttl_ms": 1500, "pinned": False},
            priority=60,
        )
        event_bus.publish("overlay_hint", {"text": observation.scene_summary, "ttl_ms": 1500})
    if observation.ocr_text:
        create_hud_card(
            session,
            record.user_id,
            "ocr_result",
            {"session_id": session_id, "text": observation.ocr_text},
            priority=65,
        )
        event_bus.publish("ocr_result", {"session_id": session_id, "text": observation.ocr_text})
    if observation.objects_json:
        create_hud_card(
            session,
            record.user_id,
            "object_list",
            {"session_id": session_id, "objects": observation.objects_json},
            priority=55,
        )
        event_bus.publish("object_list", {"session_id": session_id, "objects": observation.objects_json})
    return _observation_to_read(observation)


@router.post("/session/{session_id}/faces", response_model=list[FaceTrackRead])
def upsert_face_tracks(
    session_id: int,
    payload: list[FaceTrackUpsertRequest],
    session: Session = Depends(get_db),
    _: None = Depends(require_device_scopes("vision:write")),
):
    record = session.get(models.VisionSession, session_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vision session not found")
    tracks: list[models.FaceTrack] = []
    for item in payload:
        track = (
            session.query(models.FaceTrack)
            .filter(
                models.FaceTrack.session_id == session_id,
                models.FaceTrack.track_id == item.track_id,
            )
            .first()
        )
        if not track:
            track = models.FaceTrack(
                session_id=session_id,
                track_id=item.track_id,
                last_seen_ts=item.last_seen_ts or datetime.utcnow(),
                bbox_json=item.bbox_json,
                embedding_vector=item.embedding_vector,
                person_label_id=item.person_label_id,
            )
        else:
            track.last_seen_ts = item.last_seen_ts or datetime.utcnow()
            track.bbox_json = item.bbox_json
            if item.embedding_vector is not None:
                track.embedding_vector = item.embedding_vector
            if item.person_label_id is not None:
                track.person_label_id = item.person_label_id
        session.add(track)
        tracks.append(track)
        if track.person_label_id:
            label = session.get(models.PersonLabel, track.person_label_id)
            if label:
                bbox = track.bbox_json or {}
                create_hud_card(
                    session,
                    record.user_id,
                    "overlay_label",
                    {
                        "x": bbox.get("x"),
                        "y": bbox.get("y"),
                        "w": bbox.get("w"),
                        "h": bbox.get("h"),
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
                        "x": bbox.get("x"),
                        "y": bbox.get("y"),
                        "w": bbox.get("w"),
                        "h": bbox.get("h"),
                        "text": label.display_name,
                        "priority": 70,
                        "ttl_ms": 1000,
                    },
                )
    return [
        FaceTrackRead(
            session_id=track.session_id,
            track_id=track.track_id,
            last_seen_ts=track.last_seen_ts,
            bbox_json=track.bbox_json,
            person_label_id=track.person_label_id,
        )
        for track in tracks
    ]


@router.post("/session/{session_id}/snapshot/request", response_model=ApprovalRequestRead)
def request_snapshot(
    session_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = session.get(models.VisionSession, session_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vision session not found")
    approval = models.ApprovalRequest(
        user_id=user.id,
        action_type="vision_snapshot",
        action_payload_json={"session_id": session_id},
        summary_md=f"Save snapshot from vision session {session_id}.",
        status=models.ApprovalStatus.PENDING,
        created_at=datetime.utcnow(),
    )
    session.add(approval)
    session.flush()
    event_bus.publish("new_approval", {"approval_id": approval.id, "action_type": "vision_snapshot"})
    return ApprovalRequestRead.model_validate(approval)


@router.get("/device/session/{session_id}/snapshot/approvals", response_model=list[ApprovalRequestRead])
def device_snapshot_approvals(
    session_id: int,
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("vision:write")),
):
    user = _resolve_device_user(session, device_token)
    record = session.get(models.VisionSession, session_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vision session not found")
    approvals_query = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user.id,
            models.ApprovalRequest.action_type == "vision_snapshot",
        )
        .order_by(models.ApprovalRequest.created_at.desc())
    )
    approvals_list = [
        approval
        for approval in approvals_query.all()
        if (approval.action_payload_json or {}).get("session_id") == session_id
    ]
    return [ApprovalRequestRead.model_validate(approval) for approval in approvals_list]


@router.post("/session/{session_id}/snapshot", response_model=VisionSnapshotRead)
def store_snapshot(
    session_id: int,
    payload: VisionSnapshotCreate,
    session: Session = Depends(get_db),
    _: None = Depends(require_device_scopes("vision:write")),
):
    record = session.get(models.VisionSession, session_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vision session not found")
    approval = session.get(models.ApprovalRequest, payload.approval_id)
    if not approval or approval.action_type != "vision_snapshot":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found")
    if approval.status != models.ApprovalStatus.APPROVED:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval not granted")
    if approval.user_id != record.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Approval user mismatch")
    if approval.action_payload_json.get("session_id") != session_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Approval session mismatch")
    ts = payload.ts or datetime.utcnow()
    image_path = vision_storage.write_snapshot(session_id, ts, payload.image_base64)
    snapshot = models.VisionSnapshot(
        session_id=session_id,
        user_id=record.user_id,
        ts=ts,
        image_path=image_path,
    )
    session.add(snapshot)
    session.flush()
    approval.action_payload_json = {
        **(approval.action_payload_json or {}),
        "snapshot_id": snapshot.id,
    }
    session.add(approval)
    return VisionSnapshotRead.model_validate(snapshot)
