from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import approvals, autonomy, models, privacy, transcript_buffer
from libs.core.conversation_entities import extract_entities
from libs.core.schemas import (
    ConversationConsentRequest,
    ConversationDiscardRequest,
    ConversationEntityDecisionRequest,
    ConversationSaveRequest,
    ConversationSegmentCreate,
    ConversationSessionRead,
    ConversationStartRequest,
    ConversationStartResponse,
    ConversationStopRequest,
)

from ..deps import get_current_user, get_db
from .hud import create_hud_card

router = APIRouter(prefix="/conversations", tags=["conversations"])

DEFAULT_CONSENT_PROMPT = (
    "Ich möchte dieses Gespräch mitschreiben. Sind alle Beteiligten einverstanden? "
    "Bitte antworte mit 'Ja'."
)


def _log_audit(session: Session, user_id: int, action: str, payload: dict, path: str) -> None:
    redacted = approvals.redact_payload(payload)
    session.add(
        models.AuditLog(
            actor_id=user_id,
            action=f"{action}:{redacted}",
            path=path,
            method="POST",
        )
    )


def _purge_conversation_data(session: Session, session_id: int, keep_consent: bool = False) -> None:
    session.query(models.TranscriptSegment).filter(models.TranscriptSegment.session_id == session_id).delete()
    session.query(models.ConversationSummary).filter(models.ConversationSummary.session_id == session_id).delete()
    if not keep_consent:
        session.query(models.ConsentRecord).filter(models.ConsentRecord.session_id == session_id).delete()


def _set_listening_indicator(session: Session, user_id: int, active: bool) -> None:
    if active:
        create_hud_card(
            session,
            user_id,
            "overlay_hint",
            {"text": "Listening...", "pinned": True},
            priority=80,
        )
        return
    cards = (
        session.query(models.HudCard)
        .filter(
            models.HudCard.user_id == user_id,
            models.HudCard.card_type == "overlay_hint",
            models.HudCard.status == models.HudCardStatus.ACTIVE,
        )
        .all()
    )
    now = datetime.utcnow()
    for card in cards:
        payload = card.payload_json or {}
        if payload.get("text") == "Listening...":
            card.status = models.HudCardStatus.ACKED
            card.acknowledged_at = now
            session.add(card)


@router.post("/start", response_model=ConversationStartResponse)
def start_conversation(
    payload: ConversationStartRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    convo = models.ConversationSession(
        user_id=user.id,
        channel=payload.channel,
        status=models.ConversationStatus.REQUEST_CONSENT,
        started_at=datetime.utcnow(),
        audio_enabled=False,
    )
    session.add(convo)
    session.flush()
    _log_audit(
        session,
        user.id,
        "conversation_start",
        {"session_id": convo.id, "channel": payload.channel},
        "/conversations/start",
    )
    _set_listening_indicator(session, user.id, True)
    return ConversationStartResponse(
        session_id=convo.id,
        status=convo.status,
        prompt_text=DEFAULT_CONSENT_PROMPT,
    )


@router.post("/consent", response_model=ConversationSessionRead)
def capture_consent(
    payload: ConversationConsentRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    convo = session.get(models.ConversationSession, payload.session_id)
    if not convo or convo.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    if convo.status != models.ConversationStatus.REQUEST_CONSENT:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Consent not expected")

    consent_text = payload.consent_text or DEFAULT_CONSENT_PROMPT
    if payload.granted:
        record = models.ConsentRecord(
            session_id=convo.id,
            consent_text=consent_text,
            given_by=payload.given_by,
            channel=payload.channel,
            outcome="granted",
            scope=payload.scope,
            ts=datetime.utcnow(),
        )
        session.add(record)
        transcript_buffer.persist_buffer(session, convo.id, user.id)
        convo.status = models.ConversationStatus.CAPTURING
        session.add(convo)
        _log_audit(
            session,
            user.id,
            "conversation_consent_granted",
            {"session_id": convo.id, "channel": payload.channel, "scope": payload.scope},
            "/conversations/consent",
        )
    else:
        record = models.ConsentRecord(
            session_id=convo.id,
            consent_text=None,
            given_by=None,
            channel=payload.channel,
            outcome="denied",
            scope=None,
            ts=datetime.utcnow(),
        )
        session.add(record)
        _purge_conversation_data(session, convo.id, keep_consent=True)
        transcript_buffer.purge_buffer(convo.id)
        _set_listening_indicator(session, user.id, False)
        convo.status = models.ConversationStatus.CONSENT_DENIED
        convo.ended_at = datetime.utcnow()
        session.add(convo)
        _log_audit(
            session,
            user.id,
            "conversation_consent_denied",
            {"session_id": convo.id, "channel": payload.channel},
            "/conversations/consent",
        )

    return _build_session_read(session, convo)


@router.post("/segment", response_model=ConversationSessionRead)
def add_segment(
    payload: ConversationSegmentCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    convo = session.get(models.ConversationSession, payload.session_id)
    if not convo or convo.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    if convo.status not in {
        models.ConversationStatus.REQUEST_CONSENT,
        models.ConversationStatus.CAPTURING,
    }:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Conversation not capturing")
    transcript_buffer.buffer_segment(
        session,
        convo.id,
        user.id,
        payload.t_start,
        payload.t_end,
        payload.text,
    )
    return _build_session_read(session, convo)


@router.post("/stop", response_model=ConversationSessionRead)
def stop_conversation(
    payload: ConversationStopRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    convo = session.get(models.ConversationSession, payload.session_id)
    if not convo or convo.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    if convo.status != models.ConversationStatus.CAPTURING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Conversation not capturing")
    convo.status = models.ConversationStatus.WRAP_UP
    convo.ended_at = datetime.utcnow()
    session.add(convo)
    _set_listening_indicator(session, user.id, False)
    summary = (
        session.query(models.ConversationSummary)
        .filter(models.ConversationSummary.session_id == convo.id)
        .first()
    )
    if not summary:
        summary = models.ConversationSummary(
            session_id=convo.id,
            summary_md="Conversation captured. Awaiting confirmation.",
            decisions_json=[],
            actions_json=[],
            follow_ups_json=[],
            entities_json=[],
            quotes_json=[],
        )
        session.add(summary)
    if not summary.entities_json:
        candidates = extract_entities(_build_extraction_text(session, convo))
        summary.entities_json = candidates
        session.add(summary)
        if candidates:
            create_hud_card(
                session,
                user.id,
                "conversation_entities",
                {"session_id": convo.id, "entities": candidates},
                priority=80,
            )
    _log_audit(
        session,
        user.id,
        "conversation_stop",
        {"session_id": convo.id},
        "/conversations/stop",
    )
    return _build_session_read(session, convo)


@router.post("/save", response_model=ConversationSessionRead)
def save_conversation(
    payload: ConversationSaveRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    convo = session.get(models.ConversationSession, payload.session_id)
    if not convo or convo.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    if convo.status != models.ConversationStatus.WRAP_UP:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Conversation not in wrap-up")
    if not payload.confirm:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Confirmation required")
    summary = (
        session.query(models.ConversationSummary)
        .filter(models.ConversationSummary.session_id == convo.id)
        .first()
    )
    if not summary:
        summary = models.ConversationSummary(
            session_id=convo.id,
            summary_md=payload.summary_md or "Conversation saved.",
            decisions_json=payload.decisions,
            actions_json=payload.action_items,
            follow_ups_json=payload.follow_ups,
            entities_json=payload.entities if payload.confirm_entities else [],
            quotes_json=[],
        )
        session.add(summary)
    else:
        if payload.summary_md:
            summary.summary_md = payload.summary_md
        summary.decisions_json = payload.decisions
        summary.actions_json = payload.action_items
        summary.follow_ups_json = payload.follow_ups
        summary.entities_json = payload.entities if payload.confirm_entities else summary.entities_json
        session.add(summary)
    convo.status = models.ConversationStatus.SAVE
    session.add(convo)
    transcript_buffer.persist_buffer(session, convo.id, user.id)
    create_hud_card(
        session,
        user.id,
        "overlay_hint",
        {"text": "Saving...", "ttl_ms": 2000, "pinned": False},
        priority=80,
    )
    _log_audit(
        session,
        user.id,
        "conversation_save",
        {"session_id": convo.id},
        "/conversations/save",
    )
    return _build_session_read(session, convo)


@router.post("/discard", response_model=ConversationSessionRead)
def discard_conversation(
    payload: ConversationDiscardRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    convo = session.get(models.ConversationSession, payload.session_id)
    if not convo or convo.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    approval = autonomy.ensure_approved_or_request(
        session,
        user.id,
        "delete_data",
        {"kind": "conversation_discard", "session_id": convo.id},
        summary_md=f"Discard conversation {convo.id}",
    )
    if approval:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"approval_id": approval.id, "message": "Approval required to discard conversation"},
        )
    _purge_conversation_data(session, convo.id)
    transcript_buffer.purge_buffer(convo.id)
    _set_listening_indicator(session, user.id, False)
    convo.status = models.ConversationStatus.DISCARD
    convo.ended_at = datetime.utcnow()
    session.add(convo)
    _log_audit(
        session,
        user.id,
        "conversation_discard",
        {"session_id": convo.id},
        "/conversations/discard",
    )
    return _build_session_read(session, convo)


@router.post("/{session_id}/entities/decide", response_model=ConversationSessionRead)
def decide_entities(
    session_id: int,
    payload: ConversationEntityDecisionRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    convo = session.get(models.ConversationSession, session_id)
    if not convo or convo.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    summary = (
        session.query(models.ConversationSummary)
        .filter(models.ConversationSummary.session_id == convo.id)
        .first()
    )
    if not summary:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Summary not found")

    decisions = summary.entities_json or []
    updated = []
    for entity in decisions:
        entity_id = entity.get("id")
        if entity_id in payload.accepted_ids:
            entity["status"] = "accepted"
        elif entity_id in payload.rejected_ids:
            entity["status"] = "rejected"
        updated.append(entity)
        if entity.get("status") == "accepted":
            _apply_entity(session, user.id, convo.id, entity)
    summary.entities_json = updated
    session.add(summary)
    _log_audit(
        session,
        user.id,
        "conversation_entities_decided",
        {"session_id": convo.id, "accepted": payload.accepted_ids, "rejected": payload.rejected_ids},
        f"/conversations/{session_id}/entities/decide",
    )
    return _build_session_read(session, convo)


@router.get("", response_model=list[ConversationSessionRead])
def list_conversations(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    records = (
        session.query(models.ConversationSession)
        .filter(models.ConversationSession.user_id == user.id)
        .order_by(models.ConversationSession.started_at.desc())
        .all()
    )
    return [_build_session_read(session, record) for record in records]


@router.get("/{session_id}", response_model=ConversationSessionRead)
def get_conversation(
    session_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    convo = session.get(models.ConversationSession, session_id)
    if not convo or convo.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return _build_session_read(session, convo)


def _build_session_read(session: Session, convo: models.ConversationSession) -> ConversationSessionRead:
    consent_records = (
        session.query(models.ConsentRecord)
        .filter(models.ConsentRecord.session_id == convo.id)
        .order_by(models.ConsentRecord.ts.asc())
        .all()
    )
    segments = (
        session.query(models.TranscriptSegment)
        .filter(models.TranscriptSegment.session_id == convo.id)
        .order_by(models.TranscriptSegment.t_start.asc())
        .all()
    )
    summary = (
        session.query(models.ConversationSummary)
        .filter(models.ConversationSummary.session_id == convo.id)
        .first()
    )
    return ConversationSessionRead(
        id=convo.id,
        channel=convo.channel,
        status=convo.status,
        started_at=convo.started_at,
        ended_at=convo.ended_at,
        audio_enabled=convo.audio_enabled,
        multi_speaker_detected=convo.multi_speaker_detected,
        persistence_locked=convo.persistence_locked,
        persistence_unlocked_at=convo.persistence_unlocked_at,
        consent_records=consent_records,
        transcript_segments=segments,
        summary=summary,
    )


def _apply_entity(
    session: Session,
    user_id: int,
    conversation_id: int,
    entity: dict,
) -> None:
    entity_type = entity.get("type")
    if entity_type == "ProjectTag":
        name = entity.get("name") or "Conversation Project"
        project = (
            session.query(models.ProjectContext)
            .filter(models.ProjectContext.user_id == user_id, models.ProjectContext.project_key == name)
            .first()
        )
        if not project:
            project = models.ProjectContext(
                user_id=user_id,
                project_key=name,
                name=name,
                summary=f"Project tag from conversation {conversation_id}.",
                stakeholders_json=[],
                commitments_json=[],
                open_questions_json=[],
                next_actions_json=[],
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            session.add(project)
            session.flush()
        capsule = models.ContextCapsule(
            user_id=user_id,
            project_id=project.id,
            capsule=f"Linked conversation {conversation_id} to project {name}.",
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        session.add(capsule)
    if entity_type == "Person":
        name = entity.get("name")
        if not name:
            return
        contact = (
            session.query(models.Contact)
            .filter(models.Contact.user_id == user_id, models.Contact.name == name)
            .first()
        )
        if not contact:
            contact = models.Contact(
                user_id=user_id,
                name=name,
                relationship_type="unknown",
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            session.add(contact)
        capsule = models.ContextCapsule(
            user_id=user_id,
            project_id=None,
            capsule=f"Person mentioned: {name} (conversation {conversation_id}).",
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        session.add(capsule)
    if entity_type in {"Decision", "Task", "DocumentReference"}:
        label = entity.get("name") or entity.get("title") or entity_type
        capsule = models.ContextCapsule(
            user_id=user_id,
            project_id=None,
            capsule=f"{entity_type}: {label} (conversation {conversation_id}).",
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        session.add(capsule)


def _build_extraction_text(session: Session, convo: models.ConversationSession) -> str:
    summary = (
        session.query(models.ConversationSummary)
        .filter(models.ConversationSummary.session_id == convo.id)
        .first()
    )
    segments = (
        session.query(models.TranscriptSegment)
        .filter(models.TranscriptSegment.session_id == convo.id)
        .order_by(models.TranscriptSegment.t_start.asc())
        .all()
    )
    transcript_text = "\n".join(segment.text for segment in segments)
    summary_text = summary.summary_md if summary else ""
    return f"{summary_text}\n{transcript_text}".strip()
