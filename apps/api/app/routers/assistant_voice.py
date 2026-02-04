from __future__ import annotations

import hashlib

import os
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import approvals, capture, language, models, transcript_buffer, vision_storage
from libs.core.improvement_loop import build_patch_plan, seed_ticket_from_request
from libs.core.device_driver import simulate_action
from libs.core.calendar_tools import CalendarTool
from libs.core.executor import execute_plan
from libs.core.planner import plan_goal
from libs.core.intent import match_intent
from libs.core.schemas import (
    AssistantCommandRequest,
    AssistantResponse,
    FireTvCommandRequest,
    WakewordEventRequest,
    WakewordEventResponse,
)

from ..deps import (
    enforce_kill_switch,
    get_current_user_optional,
    get_db,
    get_device_token_optional,
)
from ..celery_app import celery_app
from ..firetv_control import execute_firetv_command
from ..calendar_actions import apply_calendar_action
from ..followup_intelligence import create_follow_up
from ..scheduling import handle_scheduling_intent
from libs.core.cognitive_mirror import generate_weekly_report
from libs.core import second_brain
from .assistant_command import build_assistant_text, _run_assistant_command
from .calendar import get_calendar_client_optional
from .hud import create_hud_card
from ..event_bus import event_bus
from ..diagnostics import build_diagnostics, summarize_diagnostics
from .. import wakeword

router = APIRouter(prefix="/assistant", tags=["assistant"])
CONFIDENCE_THRESHOLD = 0.6
VOICE_SCENE_ACTIONS = {
    "focus_mode": {"light": {"level": 70}, "climate": {"mode": "cool", "temp": 21}},
    "night_mode": {"light": {"level": 20}, "lock": {"locked": True}, "alarm": {"armed": True}},
    "away_mode": {"light": {"level": 0}, "lock": {"locked": True}, "alarm": {"armed": True}},
}


def _has_granted_consent(session: Session, session_id: int) -> bool:
    return (
        session.query(models.ConsentRecord)
        .filter(
            models.ConsentRecord.session_id == session_id,
            models.ConsentRecord.outcome == "granted",
        )
        .count()
        > 0
    )


def _purge_conversation_artifacts(session: Session, session_id: int) -> None:
    session.query(models.TranscriptSegment).filter(models.TranscriptSegment.session_id == session_id).delete()
    session.query(models.ConversationSummary).filter(models.ConversationSummary.session_id == session_id).delete()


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


def _resolve_voice_identity(
    session: Session,
    user: models.User | None,
    device_token: models.DeviceToken | None,
    payload_device_id: int | None,
) -> tuple[models.User, int | None]:
    resolved_user = user
    resolved_device_id = None
    if device_token:
        device = session.get(models.Device, device_token.device_id)
        if not device:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device not found")
        if resolved_user and device.user_id != resolved_user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device does not belong to user")
        if not resolved_user:
            resolved_user = session.get(models.User, device.user_id)
        resolved_device_id = device.id
    elif payload_device_id is not None:
        if not resolved_user:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")
        device = (
            session.query(models.Device)
            .filter(models.Device.id == payload_device_id, models.Device.user_id == resolved_user.id)
            .first()
        )
        if not device:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device not found")
        resolved_device_id = device.id

    if not resolved_user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")
    return resolved_user, resolved_device_id


@router.post("/wake", response_model=WakewordEventResponse)
def assistant_wake(
    payload: WakewordEventRequest,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    user, device_id = _resolve_voice_identity(session, user, device_token, payload.device_id)
    if payload.session_id is None and device_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing device context")
    window = wakeword.open_wake_window(
        session,
        user_id=user.id,
        device_id=device_id,
        session_id=payload.session_id,
    )
    return WakewordEventResponse(expires_at=window.expires_at)


@router.post("/cancel")
def assistant_cancel(
    payload: WakewordEventRequest,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    user, device_id = _resolve_voice_identity(session, user, device_token, payload.device_id)
    window = wakeword.cancel_window(
        session,
        user_id=user.id,
        device_id=device_id,
        session_id=payload.session_id,
    )
    return {"canceled": window is not None}


@router.post("/command", response_model=AssistantResponse)
def assistant_voice_command(
    payload: AssistantCommandRequest,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
    tool: CalendarTool | None = Depends(get_calendar_client_optional),
    __: None = Depends(enforce_kill_switch),
):
    user, device_id = _resolve_voice_identity(session, user, device_token, payload.device_id)
    if not payload.text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing text")
    if payload.channel not in {"voice", "alexa"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported channel")
    if payload.channel == "voice" and not payload.push_to_talk:
        window = wakeword.find_active_wake_window(
            session,
            user_id=user.id,
            device_id=device_id,
            session_id=payload.session_id,
        )
        if not window:
            raise HTTPException(
                status_code=status.HTTP_428_PRECONDITION_REQUIRED,
                detail="Wakeword or push-to-talk required",
            )
        wakeword.register_command(session, window)

    session_record = None
    if payload.session_id:
        session_record = session.get(models.VoiceSession, payload.session_id)
    fallback_language = session_record.language if session_record and session_record.user_id == user.id else None
    response_language, is_uncertain = language.resolve_language(payload.text, fallback=fallback_language)
    if session_record and session_record.user_id == user.id:
        session_record.language = response_language
        session.add(session_record)

    approval_response = _handle_voice_approval(payload.text, session, user, response_language)
    if approval_response:
        response_text = approval_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(
            text=response_text,
            cards=approval_response.cards,
            language=response_language,
        )

    personalization_response = _handle_personalization_feedback(payload.text, session, user, response_language)
    if personalization_response:
        response_text = personalization_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(
            text=response_text,
            cards=personalization_response.cards,
            language=response_language,
        )

    mode_response = _handle_voice_modes(payload.text, session, user, response_language)
    if mode_response:
        response_text = mode_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=mode_response.cards, language=response_language)

    short_response_toggle = _handle_short_response_toggle(payload.text, session, user, response_language)
    if short_response_toggle:
        response_text = short_response_toggle.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=short_response_toggle.cards, language=response_language)

    devmode_response = _handle_dev_mode_request(payload.text, session, user, response_language)
    if devmode_response:
        response_text = devmode_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=devmode_response.cards, language=response_language)

    improvement_response = _handle_improvement_request(payload.text, session, user, response_language)
    if improvement_response:
        response_text = improvement_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=improvement_response.cards, language=response_language)

    system_status_response = _handle_system_status(payload.text, session, user, response_language)
    if system_status_response:
        response_text = system_status_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=system_status_response.cards, language=response_language)

    call_response = _handle_call_screening(payload.text, session, user, response_language)
    if call_response:
        response_text = call_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=call_response.cards, language=response_language)

    truth_response = _handle_truth_consent(payload.text, session, user, response_language)
    if truth_response:
        response_text = truth_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=truth_response.cards, language=response_language)

    vision_privacy_response = _handle_vision_privacy_commands(payload.text, session, user, response_language)
    if vision_privacy_response:
        response_text = vision_privacy_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=vision_privacy_response.cards, language=response_language)

    capture_always_on_response = _handle_always_on_capture_commands(
        payload.text,
        session,
        user,
        response_language,
    )
    if capture_always_on_response:
        response_text = capture_always_on_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=capture_always_on_response.cards, language=response_language)

    capture_response = _handle_conversation_capture(payload.text, session, user, response_language)
    if capture_response:
        response_text = capture_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=capture_response.cards, language=response_language)

    snapshot_response = _handle_snapshot_command(payload.text, session, user, response_language)
    if snapshot_response:
        response_text = snapshot_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=snapshot_response.cards, language=response_language)

    vision_response = _handle_vision_question(payload.text, session, user, response_language)
    if vision_response:
        response_text = vision_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=vision_response.cards, language=response_language)

    intent = match_intent(payload.text)
    if intent and intent.confidence < CONFIDENCE_THRESHOLD:
        response_text = _localized_text("clarify", response_language)
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(
            text=response_text,
            cards=[],
            language=response_language,
        )
    if intent and intent.intent == "firetv_command":
        command_request = FireTvCommandRequest(
            command=intent.payload.get("command", ""),
            parameters=intent.payload.get("parameters") or {},
            delay_minutes=intent.payload.get("delay_minutes"),
            activity=intent.payload.get("activity"),
        )
        result = execute_firetv_command(session, user, command_request, source="assistant_voice")
        response_text = _localized_text(
            "firetv_scheduled" if result["status"] == "scheduled" else "firetv_executed",
            response_language,
        )
        if command_request.delay_minutes:
            response_text = response_text.format(minutes=command_request.delay_minutes)
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=[], language=response_language)
    if intent and intent.intent == "cognitive_mirror":
        report = generate_weekly_report(session, user.id)
        gated = _gate_truth_feedback(session, user, report, response_language)
        if gated:
            response_text = gated
        else:
            highlights = _extract_highlights(report.summary_md, max_items=3)
            intro = _localized_text("mirror_intro", response_language)
            response_text = "\n".join([intro, *highlights]).strip()
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=[], language=response_language)
    idea_response = _handle_idea_workflow(payload.text, session, user, response_language)
    if idea_response:
        response_text = idea_response.text
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=idea_response.cards, language=response_language)
    if intent and intent.intent == "memory_retrieve":
        query_text = intent.payload.get("query", "")
        _, _, context_md = second_brain.retrieve_context(session, user.id, query_text, limit=3)
        response_text = _localized_text("memory_intro", response_language)
        if context_md:
            response_text = f"{response_text}\n{_summarize_context(context_md)}"
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=[], language=response_language)
    if intent and intent.intent in {"schedule_meeting", "reschedule_meeting", "propose_times"}:
        task, cards = handle_scheduling_intent(intent, session, user, tool)
        response_text = _ensure_response_language(build_assistant_text(task), response_language)
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=cards, language=response_language)
    if intent and intent.intent == "query_followups":
        open_followups = (
            session.query(models.FollowUp)
            .filter(
                models.FollowUp.user_id == user.id,
                models.FollowUp.status == models.FollowUpStatus.OPEN,
            )
            .order_by(models.FollowUp.due_at.asc())
            .all()
        )
        if not open_followups:
            response_text = _localized_text("no_followups", response_language)
            if is_uncertain:
                response_text = _append_uncertainty_prompt(response_text, response_language)
            return AssistantResponse(text=response_text, cards=[], language=response_language)
        summary = ", ".join(
            _format_followup_entry(item.suggested_action, item.due_at.date(), response_language)
            for item in open_followups[:3]
        )
        response_text = _localized_text("followups_summary", response_language).format(summary=summary)
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=[], language=response_language)
    if intent and intent.intent == "create_followup":
        days = int(intent.payload.get("days", 5))
        due_at = datetime.utcnow() + timedelta(days=days)
        name = intent.payload.get("name") or ("contact" if response_language == "en" else "Kontakt")
        action_text = (
            f"Remind me about {name}."
            if response_language == "en"
            else f"Erinnere mich an {name}."
        )
        create_follow_up(
            session,
            user,
            source="voice",
            due_at=due_at,
            suggested_action=action_text,
            contact=None,
        )
        response_text = _localized_text("followup_created", response_language).format(name=name, days=days)
        if is_uncertain:
            response_text = _append_uncertainty_prompt(response_text, response_language)
        return AssistantResponse(text=response_text, cards=[], language=response_language)

    task = _run_assistant_command(payload.model_dump(), session, user, tool)

    transcript_hash = hashlib.sha256(payload.text.encode("utf-8")).hexdigest()
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"voice_command:{transcript_hash}:session:{payload.session_id}:channel:{payload.channel}",
            path="/assistant/command",
            method="VOICE",
        )
    )

    response_text = _ensure_response_language(build_assistant_text(task), response_language)
    if is_uncertain:
        response_text = _append_uncertainty_prompt(response_text, response_language)
    return AssistantResponse(text=response_text, cards=[], language=response_language)


def _handle_conversation_capture(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    prompt = (
        "Ich möchte dieses Gespräch mitschreiben. Sind alle Beteiligten einverstanden? "
        "Bitte antworte mit 'Ja'."
        if response_language == "de"
        else "I'd like to capture this conversation. Do all participants consent? Please say 'Yes'."
    )
    if "nur notizen" in normalized or "notes only" in normalized:
        convo = models.ConversationSession(
            user_id=user.id,
            channel="voice",
            status=models.ConversationStatus.REQUEST_CONSENT,
            started_at=datetime.utcnow(),
            audio_enabled=False,
        )
        session.add(convo)
        session.flush()
        _set_listening_indicator(session, user.id, True)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action=f"conversation_request_consent_notes_only:{convo.id}",
                path="/assistant/command",
                method="VOICE",
            )
        )
        response = (
            "Ich mache Notizen. Sind alle einverstanden?"
            if response_language == "de"
            else "I'll take notes. Do all participants consent?"
        )
        return AssistantResponse(text=response, cards=[])
    if "mitschreiben" in normalized or "capture this conversation" in normalized:
        convo = models.ConversationSession(
            user_id=user.id,
            channel="voice",
            status=models.ConversationStatus.REQUEST_CONSENT,
            started_at=datetime.utcnow(),
            audio_enabled=False,
        )
        session.add(convo)
        session.flush()
        _set_listening_indicator(session, user.id, True)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action=f"conversation_request_consent:{convo.id}",
                path="/assistant/command",
                method="VOICE",
            )
        )
        return AssistantResponse(text=prompt, cards=[])

    pending = (
        session.query(models.ConversationSession)
        .filter(
            models.ConversationSession.user_id == user.id,
            models.ConversationSession.status == models.ConversationStatus.REQUEST_CONSENT,
        )
        .order_by(models.ConversationSession.started_at.desc())
        .first()
    )
    if pending and normalized in {"ja", "yes"}:
        record = models.ConsentRecord(
            session_id=pending.id,
            consent_text=prompt,
            given_by="user",
            channel="voice",
            outcome="granted",
            scope="conversation_capture",
            ts=datetime.utcnow(),
        )
        session.add(record)
        transcript_buffer.persist_buffer(session, pending.id, user.id)
        pending.status = models.ConversationStatus.CAPTURING
        session.add(pending)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action=f"conversation_consent_granted:{pending.id}",
                path="/assistant/command",
                method="VOICE",
            )
        )
        response = "Danke. Ich schreibe mit." if response_language == "de" else "Thanks. Capturing now."
        return AssistantResponse(text=response, cards=[])
    if pending and normalized in {"nein", "no"}:
        record = models.ConsentRecord(
            session_id=pending.id,
            consent_text=None,
            given_by=None,
            channel="voice",
            outcome="denied",
            scope=None,
            ts=datetime.utcnow(),
        )
        session.add(record)
        _purge_conversation_artifacts(session, pending.id)
        transcript_buffer.purge_buffer(pending.id)
        _set_listening_indicator(session, user.id, False)
        pending.status = models.ConversationStatus.CONSENT_DENIED
        pending.ended_at = datetime.utcnow()
        session.add(pending)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action=f"conversation_consent_denied:{pending.id}",
                path="/assistant/command",
                method="VOICE",
            )
        )
        response = "Verstanden. Ich zeichne nichts auf." if response_language == "de" else "Understood. I won't capture."
        return AssistantResponse(text=response, cards=[])

    if normalized in {"speichern", "save"}:
        active = (
            session.query(models.ConversationSession)
            .filter(
                models.ConversationSession.user_id == user.id,
                models.ConversationSession.status.in_(
                    [
                        models.ConversationStatus.REQUEST_CONSENT,
                        models.ConversationStatus.CAPTURING,
                        models.ConversationStatus.WRAP_UP,
                    ]
                ),
            )
            .order_by(models.ConversationSession.started_at.desc())
            .first()
        )
        if active:
            if active.channel in {"call", "meeting"} and not _has_granted_consent(session, active.id):
                response = (
                    "Bitte erst die Zustimmung aller Beteiligten einholen."
                    if response_language == "de"
                    else "Please obtain consent from all participants first."
                )
                return AssistantResponse(text=response, cards=[])
            summary = (
                session.query(models.ConversationSummary)
                .filter(models.ConversationSummary.session_id == active.id)
                .first()
            )
            if not summary:
                summary = models.ConversationSummary(
                    session_id=active.id,
                    summary_md="Conversation saved.",
                    decisions_json=[],
                    actions_json=[],
                    follow_ups_json=[],
                    entities_json=[],
                    quotes_json=[],
                )
                session.add(summary)
            active.status = models.ConversationStatus.SAVE
            active.ended_at = datetime.utcnow()
            session.add(active)
            transcript_buffer.persist_buffer(session, active.id, user.id)
            _set_listening_indicator(session, user.id, False)
            create_hud_card(
                session,
                user.id,
                "overlay_hint",
                {"text": "Saving...", "ttl_ms": 2000, "pinned": False},
                priority=80,
            )
            response = "Gespräch gespeichert." if response_language == "de" else "Conversation saved."
            return AssistantResponse(text=response, cards=[])
    wrap_up = (
        session.query(models.ConversationSession)
        .filter(
            models.ConversationSession.user_id == user.id,
            models.ConversationSession.status == models.ConversationStatus.WRAP_UP,
        )
        .order_by(models.ConversationSession.started_at.desc())
        .first()
    )
    if wrap_up and normalized in {"verwerfen", "discard"}:
        _discard_conversation(session, wrap_up)
        response = "Gespräch verworfen." if response_language == "de" else "Conversation discarded."
        return AssistantResponse(text=response, cards=[])
    if normalized in {"verwerfen", "discard"}:
        active = (
            session.query(models.ConversationSession)
            .filter(
                models.ConversationSession.user_id == user.id,
                models.ConversationSession.status.in_(
                    [
                        models.ConversationStatus.REQUEST_CONSENT,
                        models.ConversationStatus.CAPTURING,
                        models.ConversationStatus.WRAP_UP,
                    ]
                ),
            )
            .order_by(models.ConversationSession.started_at.desc())
            .first()
        )
        if active:
            _discard_conversation(session, active)
            response = "Gespräch verworfen." if response_language == "de" else "Conversation discarded."
            return AssistantResponse(text=response, cards=[])
    return None


def _active_conversation_exists(session: Session, user_id: int) -> bool:
    return (
        session.query(models.ConversationSession)
        .filter(
            models.ConversationSession.user_id == user_id,
            models.ConversationSession.status.in_(
                [
                    models.ConversationStatus.REQUEST_CONSENT,
                    models.ConversationStatus.CAPTURING,
                    models.ConversationStatus.WRAP_UP,
                ]
            ),
        )
        .count()
        > 0
    )


def _handle_always_on_capture_commands(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    if _active_conversation_exists(session, user.id):
        return None
    state = capture.get_state(session, user.id)
    if "bestätigen" in normalized or "confirm" in normalized:
        mode = capture.confirm_unlock(state)
        if not mode:
            return None
        if len(state.buffer) == 0:
            response = (
                "Keine Notizen zum Speichern gefunden."
                if response_language == "de"
                else "No notes to store."
            )
            return AssistantResponse(text=response, cards=[])
        session_record, summary, entries = capture.persist(session, user.id, mode)
        digest = capture.buffer_hash(entries)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action=f"capture_persist_confirmed:mode:{mode}:entries:{len(entries)}:hash:{digest}",
                path="/assistant/command",
                method="VOICE",
            )
        )
        create_hud_card(
            session,
            user.id,
            "overlay_hint",
            {"text": "Stored.", "ttl_ms": 2000, "pinned": False},
            priority=70,
        )
        response = (
            "Gespeichert." if response_language == "de" else "Stored."
        )
        return AssistantResponse(text=response, cards=[])
    if "verwerfen" in normalized:
        entries = capture.wipe(session, user.id, state)
        digest = capture.buffer_hash(entries)
        _set_listening_indicator(session, user.id, False)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action=f"capture_wipe:entries:{len(entries)}:hash:{digest}",
                path="/assistant/command",
                method="VOICE",
            )
        )
        response = (
            "Alles verworfen." if response_language == "de" else "Discarded everything."
        )
        return AssistantResponse(text=response, cards=[])
    mode = None
    if "to-dos speichern" in normalized or "todos speichern" in normalized:
        mode = "todos"
    elif "notiz speichern" in normalized:
        mode = "summary"
    elif "speichern" in normalized or "save" in normalized:
        mode = "full_summary"
    if not mode:
        return None
    if len(state.buffer) == 0:
        response = (
            "Keine Notizen zum Speichern gefunden."
            if response_language == "de"
            else "No notes to store."
        )
        return AssistantResponse(text=response, cards=[])
    if not capture.request_unlock(state, mode):
        response = (
            "Mehrere Sprecher erkannt. Bitte bestätige mit 'Atlas, bestätigen'."
            if response_language == "de"
            else "Multiple speakers detected. Please confirm with 'Atlas, confirm'."
        )
        return AssistantResponse(text=response, cards=[])
    session_record, summary, entries = capture.persist(session, user.id, mode)
    digest = capture.buffer_hash(entries)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"capture_persist:mode:{mode}:entries:{len(entries)}:hash:{digest}",
            path="/assistant/command",
            method="VOICE",
        )
    )
    create_hud_card(
        session,
        user.id,
        "overlay_hint",
        {"text": "Stored.", "ttl_ms": 2000, "pinned": False},
        priority=70,
    )
    response = (
        "Gespeichert." if response_language == "de" else "Stored."
    )
    return AssistantResponse(text=response, cards=[])


def _purge_vision_session(session: Session, record: models.VisionSession) -> None:
    snapshots = (
        session.query(models.VisionSnapshot)
        .filter(models.VisionSnapshot.session_id == record.id)
        .all()
    )
    for snapshot in snapshots:
        vision_storage.delete_snapshot(snapshot.image_path)
    session.query(models.VisionSnapshot).filter(models.VisionSnapshot.session_id == record.id).delete()
    session.query(models.VisionObservation).filter(models.VisionObservation.session_id == record.id).delete()
    record.status = "stopped"
    record.ended_at = datetime.utcnow()
    session.add(record)


def _handle_vision_privacy_commands(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    if "alles verwerfen" in normalized or "discard everything" in normalized:
        vision_session = (
            session.query(models.VisionSession)
            .filter(models.VisionSession.user_id == user.id)
            .order_by(models.VisionSession.started_at.desc())
            .first()
        )
        if not vision_session:
            response = (
                "Keine Vision-Daten zum Verwerfen gefunden."
                if response_language == "de"
                else "No vision data to discard."
            )
            return AssistantResponse(text=response, cards=[])
        _purge_vision_session(session, vision_session)
        response = (
            "Alle Vision-Beobachtungen wurden verworfen."
            if response_language == "de"
            else "All vision observations were discarded."
        )
        return AssistantResponse(text=response, cards=[])
    return None


def _get_setting(session: Session, key: str) -> str | None:
    setting = session.query(models.Setting).filter(models.Setting.key == key).first()
    return setting.value if setting else None


def _active_vision_session(session: Session, user_id: int) -> models.VisionSession | None:
    setting_value = _get_setting(session, "deskcam_active_session_id")
    if setting_value and setting_value.isdigit():
        record = session.get(models.VisionSession, int(setting_value))
        if record and record.user_id == user_id and record.status == "active":
            return record
    return (
        session.query(models.VisionSession)
        .filter(
            models.VisionSession.user_id == user_id,
            models.VisionSession.status == "active",
        )
        .order_by(models.VisionSession.started_at.desc())
        .first()
    )


def _handle_snapshot_command(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    wants_snapshot = (
        any(keyword in normalized for keyword in ("snapshot", "schnappschuss"))
        and any(keyword in normalized for keyword in ("speicher", "save", "sicher"))
    )
    if not wants_snapshot:
        return None
    record = _active_vision_session(session, user.id)
    if not record:
        return AssistantResponse(
            text=_localized_text("no_active_vision_session", response_language),
            cards=[],
            language=response_language,
        )
    existing_pending = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user.id,
            models.ApprovalRequest.action_type == "vision_snapshot",
            models.ApprovalRequest.status == models.ApprovalStatus.PENDING,
        )
        .order_by(models.ApprovalRequest.created_at.desc())
        .all()
    )
    for approval in existing_pending:
        if (approval.action_payload_json or {}).get("session_id") == record.id:
            return AssistantResponse(
                text=_localized_text("approval_already_pending", response_language),
                cards=[],
                language=response_language,
            )
    approval = models.ApprovalRequest(
        user_id=user.id,
        action_type="vision_snapshot",
        action_payload_json={"session_id": record.id},
        summary_md=f"Save snapshot from vision session {record.id}.",
        status=models.ApprovalStatus.PENDING,
        created_at=datetime.utcnow(),
    )
    session.add(approval)
    session.flush()
    event_bus.publish("new_approval", {"approval_id": approval.id, "action_type": "vision_snapshot"})
    return AssistantResponse(
        text=_localized_text("approval_draft_ready", response_language),
        cards=[],
        language=response_language,
    )


def _handle_vision_question(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    triggers = (
        "was sehe ich",
        "was liegt auf dem tisch",
        "was liegt auf dem schreibtisch",
        "lies mir den text",
        "lies den text auf dem blatt",
        "text auf dem blatt",
        "wo ist der nächste schritt",
        "ist das die richtige schraube",
        "finde die schraube",
        "finde das teil",
        "what do i see",
        "what is on the desk",
        "what's on the desk",
        "read the text",
        "read the text on the page",
        "next step",
        "right screw",
        "find the screw",
        "find the part",
    )
    if not any(trigger in normalized for trigger in triggers):
        return None
    task = models.Task(
        name="vision_question",
        description="Vision question",
        goal_type="vision_question",
        goal_payload={"question": text, "language": response_language, "user_id": user.id},
        plan_json=plan_goal("vision_question", {"question": text, "language": response_language, "user_id": user.id}).to_dict(),
        confirmed=True,
    )
    session.add(task)
    session.flush()
    session.commit()
    execute_plan(task.id)
    session.refresh(task)
    response_text = build_assistant_text(task)
    return AssistantResponse(text=response_text, cards=[], language=response_language)


def _upsert_setting(session: Session, key: str, value: str) -> None:
    setting = session.query(models.Setting).filter(models.Setting.key == key).first()
    if setting:
        setting.value = value
        session.add(setting)
        return
    session.add(models.Setting(key=key, value=value))


def _handle_voice_modes(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    mode_map = {
        "focus": "focus_mode",
        "fokus": "focus_mode",
        "night": "night_mode",
        "nacht": "night_mode",
        "away": "away_mode",
        "abwesend": "away_mode",
    }
    if re.search(r"\b(normal|standard)\b", normalized):
        _upsert_setting(session, "scene_mode", "normal")
        response = (
            "Normalmodus aktiviert."
            if response_language == "de"
            else "Normal mode enabled."
        )
        return AssistantResponse(text=response, cards=[], language=response_language)
    scene_key = None
    for trigger, scene in mode_map.items():
        if trigger in normalized:
            scene_key = scene
            break
    if not scene_key:
        return None

    approval = models.ApprovalRequest(
        user_id=user.id,
        action_type="activate_scene",
        action_payload_json={"scene": scene_key},
        summary_md=f"Activate scene: {scene_key}",
        status=models.ApprovalStatus.PENDING,
        created_at=datetime.utcnow(),
    )
    session.add(approval)
    session.flush()
    event_bus.publish("new_approval", {"approval_id": approval.id, "action_type": "activate_scene"})
    return AssistantResponse(
        text=_localized_text("approval_draft_ready", response_language),
        cards=[],
        language=response_language,
    )

def _handle_system_status(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    if not (
        "systemstatus" in normalized
        or "system status" in normalized
        or "systemstatusbericht" in normalized
        or "statusbericht" in normalized
    ):
        return None
    report = build_diagnostics(session, user)
    summary = summarize_diagnostics(report, response_language)
    return AssistantResponse(text=summary, cards=[], language=response_language)


def _handle_improvement_request(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    triggers = ("improve atlas", "improvement", "feature request", "verbessere atlas", "verbesserung", "feature-wunsch")
    if not any(trigger in normalized for trigger in triggers):
        return None
    improvement_text = text.strip()
    if len(improvement_text) < 5:
        return None
    request = models.ImprovementRequest(
        user_id=user.id,
        text=improvement_text,
        status=models.ImprovementRequestStatus.CAPTURED,
    )
    session.add(request)
    session.flush()
    response = (
        "Verbesserung erfasst. Ich habe sie in den Improvement-Posteingang gelegt."
        if response_language == "de"
        else "Improvement captured. I've added it to the improvement inbox."
    )
    return AssistantResponse(text=response, cards=[], language=response_language)


def _handle_dev_mode_request(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    setting = session.query(models.Setting).filter(models.Setting.key == "devmode_enabled").first()
    if not setting or setting.value.lower() != "true":
        return None
    normalized = text.strip()
    if "implement:" not in normalized.lower():
        return None
    request_text = normalized.split("implement:", 1)[1].strip()
    if not request_text:
        return None

    improvement = models.ImprovementRequest(
        user_id=user.id,
        text=request_text,
        status=models.ImprovementRequestStatus.CAPTURED,
    )
    session.add(improvement)
    session.flush()

    ticket = seed_ticket_from_request(session, improvement, title=request_text)
    ticket.plan_json = build_patch_plan(ticket.title)
    session.add(ticket)
    session.flush()

    patch_set = models.PatchSet(
        ticket_id=ticket.id,
        diff="",
        test_results_json=None,
        status=models.PatchSetStatus.REVIEW,
    )
    session.add(patch_set)
    session.flush()

    questions = _devmode_clarify_questions(request_text)
    test_plan = "pytest"
    risks = [
        "Diff is currently empty and may require manual review.",
        "Tests may fail due to missing dependencies in local environments.",
    ]
    summary_lines = [
        f"DevMode request captured: {request_text}",
        f"Ticket #{ticket.id} plan generated.",
        f"Patch set #{patch_set.id} ready for review.",
        "Diff summary: no changes captured yet.",
    ]
    if questions:
        summary_lines.append("Clarifying questions:")
        summary_lines.extend([f"- {question}" for question in questions])
    summary_lines.append("Proposed test plan:")
    summary_lines.append(f"- {test_plan}")
    summary_lines.append("Risks:")
    summary_lines.extend([f"- {risk}" for risk in risks])

    approval = models.ApprovalRequest(
        user_id=user.id,
        action_type="devmode_apply_patch",
        action_payload_json={
            "patch_id": f"patchset:{patch_set.id}",
            "run_tests": True,
            "test_selector": None,
            "restart_services": True,
        },
        summary_md=f"Apply DevMode patchset {patch_set.id}",
        status=models.ApprovalStatus.PENDING,
        created_at=datetime.utcnow(),
    )
    session.add(approval)
    session.flush()
    event_bus.publish("new_approval", {"approval_id": approval.id, "action_type": "devmode_apply_patch"})

    response_text = "\n".join(summary_lines)
    response_text += f"\n\nApproval required. Approval ID: {approval.id}."
    return AssistantResponse(text=response_text, cards=[], language=response_language)


def _devmode_clarify_questions(request_text: str) -> list[str]:
    words = request_text.split()
    if len(words) >= 6:
        return []
    return [
        "What is the primary outcome you want?",
        "Which parts of the system should change?",
        "How should we validate success?",
    ]


def _handle_short_response_toggle(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    if any(
        phrase in normalized
        for phrase in (
            "nur kurze antworten",
            "kurze antworten",
            "kurz antworten",
            "antworte kurz",
            "short responses",
        )
    ):
        _upsert_setting(session, "short_responses", "true")
        response = "Alles klar. Ich antworte künftig kurz." if response_language == "de" else "Got it. I'll keep responses short."
        return AssistantResponse(text=response, cards=[], language=response_language)
    if any(
        phrase in normalized
        for phrase in (
            "normale antworten",
            "lange antworten",
            "ausführliche antworten",
            "ausfuehrliche antworten",
            "detailed responses",
            "normal responses",
        )
    ):
        _upsert_setting(session, "short_responses", "false")
        response = "Verstanden. Ich antworte wieder ausführlicher." if response_language == "de" else "Understood. I'll answer in more detail."
        return AssistantResponse(text=response, cards=[], language=response_language)
    return None


def _discard_conversation(session: Session, convo: models.ConversationSession) -> None:
    session.query(models.TranscriptSegment).filter(models.TranscriptSegment.session_id == convo.id).delete()
    session.query(models.ConversationSummary).filter(models.ConversationSummary.session_id == convo.id).delete()
    session.query(models.ConsentRecord).filter(models.ConsentRecord.session_id == convo.id).delete()
    transcript_buffer.purge_buffer(convo.id)
    _set_listening_indicator(session, convo.user_id, False)
    convo.status = models.ConversationStatus.DISCARD
    convo.ended_at = datetime.utcnow()
    session.add(convo)


def _handle_voice_approval(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    match = re.search(r"(\d+)", normalized)
    approval_id = int(match.group(1)) if match else None
    number_match = re.search(r"(nummer|number)\s*(\d+)", normalized)
    index = int(number_match.group(2)) - 1 if number_match else None
    option_match = re.search(r"option\s*(\d+)", normalized)
    option_index = int(option_match.group(1)) - 1 if option_match else None
    event = None

    def _get_request() -> models.ApprovalRequest | None:
        if index is not None:
            pending = (
                session.query(models.ApprovalRequest)
                .filter(
                    models.ApprovalRequest.user_id == user.id,
                    models.ApprovalRequest.status == models.ApprovalStatus.PENDING,
                )
                .order_by(models.ApprovalRequest.created_at.asc())
                .all()
            )
            return pending[index] if 0 <= index < len(pending) else None
        if approval_id is not None and not number_match:
            request = session.get(models.ApprovalRequest, approval_id)
            if request and request.user_id == user.id:
                return request
            return None
        return (
            session.query(models.ApprovalRequest)
            .filter(
                models.ApprovalRequest.user_id == user.id,
                models.ApprovalRequest.status == models.ApprovalStatus.PENDING,
            )
            .order_by(models.ApprovalRequest.created_at.asc())
            .first()
        )

    if "details" in normalized or "zeig details" in normalized or "show details" in normalized:
        request = _get_request()
        if not request:
            return AssistantResponse(
                text=_localized_text("no_pending_approval", response_language),
                cards=[],
                language=response_language,
            )
        details = _localized_text("approval_details", response_language).format(
            approval_id=request.id,
            action_type=request.action_type,
            summary=request.summary_md,
        )
        return AssistantResponse(text=details, cards=[], language=response_language)

    if any(term in normalized for term in ("genehmigen", "genehmige", "approve")):
        request = _get_request()
        if not request:
            return AssistantResponse(
                text=_localized_text("no_pending_approval", response_language),
                cards=[],
                language=response_language,
            )
        if request.action_type in {"schedule_event", "update_event"}:
            event = apply_calendar_action(session, user, request, option_index)
            if event:
                request.action_payload_json["selected_option"] = option_index or 0
        request.status = models.ApprovalStatus.APPROVED
        request.approved_at = datetime.utcnow()
        session.add(request)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action=f"voice_approval:approved:{request.id}",
                path="/assistant/command",
                method="VOICE",
            )
        )
        if request.task_id and os.getenv("ATLAS_DISABLE_CELERY", "false").lower() != "true":
            celery_app.send_task("worker.execute_plan", args=[request.task_id])
        if request.action_type == "activate_scene":
            applied = _apply_scene_from_approval(session, request)
            if applied:
                return AssistantResponse(
                    text=_localized_text("mode_applied", response_language),
                    cards=[],
                    language=response_language,
                )
        if request.action_type in {"schedule_event", "update_event"} and event:
            return AssistantResponse(
                text=_localized_text("meeting_confirmed", response_language).format(
                    title=event.title,
                    start=event.start,
                ),
                cards=[],
                language=response_language,
            )
        return AssistantResponse(
            text=_localized_text("approval_granted", response_language).format(approval_id=request.id),
            cards=[],
            language=response_language,
        )

    if "ablehnen" in normalized or "reject" in normalized:
        request = _get_request()
        if not request:
            return AssistantResponse(
                text=_localized_text("no_pending_approval", response_language),
                cards=[],
                language=response_language,
            )
        request.status = models.ApprovalStatus.REJECTED
        request.rejected_at = datetime.utcnow()
        session.add(request)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action=f"voice_approval:rejected:{request.id}",
                path="/assistant/command",
                method="VOICE",
            )
        )
        return AssistantResponse(
            text=_localized_text("approval_rejected", response_language).format(approval_id=request.id),
            cards=[],
            language=response_language,
        )

    if normalized.startswith("ändern"):
        request = _get_request()
        if not request:
            return AssistantResponse(
                text=_localized_text("no_pending_approval", response_language),
                cards=[],
                language=response_language,
            )
        default_reason = _localized_text("change_requested", response_language)
        reason = text.split(":", 1)[1].strip() if ":" in text else default_reason
        request.status = models.ApprovalStatus.REJECTED
        request.rejected_at = datetime.utcnow()
        session.add(request)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action=f"voice_approval:change:{request.id}:{approvals.redact_payload({'reason': reason})}",
                path="/assistant/command",
                method="VOICE",
            )
        )
        return AssistantResponse(
            text=_localized_text("approval_change", response_language).format(approval_id=request.id),
            cards=[],
            language=response_language,
        )

    return None


def _apply_scene_from_approval(session: Session, request: models.ApprovalRequest) -> bool:
    scene = request.action_payload_json.get("scene")
    if scene not in VOICE_SCENE_ACTIONS:
        return False
    devices = session.query(models.Device).all()
    for device in devices:
        state = device.state or {}
        for capability, cap_state in VOICE_SCENE_ACTIONS[scene].items():
            if device.capabilities and capability not in device.capabilities:
                continue
            try:
                state = simulate_action(device, capability, cap_state)
            except Exception:
                return False
        device.state = state
        session.add(device)
    _upsert_setting(session, "scene_mode", scene)
    return True


def _handle_personalization_feedback(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    if not any(keyword in normalized for keyword in ("künftig", "in zukunft", "future", "from now")):
        return None
    goals: list[models.ImprovementGoal] = []
    context = None
    if "kunden" in normalized or "clients" in normalized:
        context = "customers"
    if "zu hart" in normalized or "harsh" in normalized or "zu direkt" in normalized:
        goals.append(
            models.ImprovementGoal(
                user_id=user.id,
                direction=models.ImprovementGoalDirection.NEGATIVE,
                description="Avoid harsh tone in replies.",
                context=context,
                active=True,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
        )
    if "sachlicher" in normalized or "matter-of-fact" in normalized or "factual" in normalized:
        goals.append(
            models.ImprovementGoal(
                user_id=user.id,
                direction=models.ImprovementGoalDirection.POSITIVE,
                description="Use a factual tone in replies.",
                context=context,
                active=True,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
        )
    if "kürzer" in normalized or "kuerzer" in normalized or "shorter" in normalized:
        goals.append(
            models.ImprovementGoal(
                user_id=user.id,
                direction=models.ImprovementGoalDirection.POSITIVE,
                description="Keep responses more concise.",
                context=context,
                active=True,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
        )
    if not goals:
        return None
    for goal in goals:
        session.add(goal)
    return AssistantResponse(
        text=_localized_text("goal_recorded", response_language),
        cards=[],
        language=response_language,
    )


def _handle_call_screening(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    if not any(keyword in normalized for keyword in ("durchstellen", "ablehnen", "lass atlas übernehmen")):
        return None


def _handle_truth_consent(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip().lower()
    decision = None
    if normalized in {"ja, sag's.", "ja, sag’s", "ja sags", "ja, sag's", "ja sag's"}:
        decision = "yes"
    elif normalized in {"nicht jetzt.", "nicht jetzt", "no not now"}:
        decision = "no"
    elif normalized in {"nur wenn es wichtig ist.", "nur wenn es wichtig ist"}:
        decision = "important"
    if not decision:
        return None

    request = (
        session.query(models.TruthGateRequest)
        .filter(
            models.TruthGateRequest.user_id == user.id,
            models.TruthGateRequest.status == models.TruthGateStatus.PENDING,
        )
        .order_by(models.TruthGateRequest.created_at.desc())
        .first()
    )
    if not request:
        return None

    preference = _get_truth_preference(session, user.id, request.category)
    if decision == "important":
        preference.mode = models.TruthConsentMode.ASK_IF_SEVERE
        preference.updated_at = datetime.utcnow()
        session.add(preference)
        request.status = models.TruthGateStatus.DECLINED
        request.resolved_at = datetime.utcnow()
        session.add(request)
        return AssistantResponse(
            text=_localized_text("truth_pref_updated", response_language),
            cards=[],
            language=response_language,
        )
    if decision == "no":
        request.status = models.TruthGateStatus.DECLINED
        request.resolved_at = datetime.utcnow()
        session.add(request)
        response_text = _localized_text("truth_gentle", response_language)
        return AssistantResponse(text=response_text, cards=[], language=response_language)

    request.status = models.TruthGateStatus.APPROVED
    request.resolved_at = datetime.utcnow()
    session.add(request)
    payload = request.payload_json or {}
    highlights = payload.get("highlights") or []
    intro = _localized_text("mirror_intro", response_language)
    response_text = "\n".join([intro, *highlights]).strip()
    return AssistantResponse(text=response_text, cards=[], language=response_language)


def _gate_truth_feedback(
    session: Session,
    user: models.User,
    report,
    response_language: str,
) -> str | None:
    severity, category = _assess_mirror_severity(report)
    if severity <= 0:
        return None
    preference = _get_truth_preference(session, user.id, category)
    if preference.mode == models.TruthConsentMode.NEVER:
        return None
    if preference.mode == models.TruthConsentMode.ASK_IF_SEVERE and severity < 3:
        return None
    pending = (
        session.query(models.TruthGateRequest)
        .filter(
            models.TruthGateRequest.user_id == user.id,
            models.TruthGateRequest.status == models.TruthGateStatus.PENDING,
        )
        .all()
    )
    for item in pending:
        item.status = models.TruthGateStatus.SUPERSEDED
        item.resolved_at = datetime.utcnow()
        session.add(item)
    highlights = _extract_highlights(report.summary_md, max_items=3)
    gate_request = models.TruthGateRequest(
        user_id=user.id,
        category=category,
        payload_json={"highlights": highlights, "summary_md": report.summary_md},
        severity=severity,
        status=models.TruthGateStatus.PENDING,
        created_at=datetime.utcnow(),
    )
    session.add(gate_request)
    return _localized_text("truth_prompt", response_language)


def _get_truth_preference(session: Session, user_id: int, category: str) -> models.TruthConsentPreference:
    preference = (
        session.query(models.TruthConsentPreference)
        .filter(
            models.TruthConsentPreference.user_id == user_id,
            models.TruthConsentPreference.category == category,
        )
        .first()
    )
    if preference:
        return preference
    preference = models.TruthConsentPreference(
        user_id=user_id,
        category=category,
        mode=models.TruthConsentMode.ALWAYS_ASK,
        updated_at=datetime.utcnow(),
    )
    session.add(preference)
    session.flush()
    return preference


def _assess_mirror_severity(report) -> tuple[int, str]:
    category = "productivity"
    total = 0
    for metric in report.metrics:
        total += metric.value
        if metric.label in {"rushed_messages", "rejected_drafts", "emotional_language_flags"}:
            category = "communication"
        if metric.label == "overtrading_tendencies":
            category = "trading"
    return total, category


def _handle_idea_workflow(
    text: str,
    session: Session,
    user: models.User,
    response_language: str,
) -> AssistantResponse | None:
    normalized = text.strip()
    if normalized.lower().startswith("atlas, neue idee:"):
        content = normalized.split(":", 1)[1].strip()
        title = content.split(".")[0] if content else "New idea"
        idea = models.Idea(
            user_id=user.id,
            title=title[:255],
            description=content or title,
            source="voice",
            status=models.IdeaStatus.CAPTURED,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        session.add(idea)
        session.flush()
        return AssistantResponse(
            text=_localized_text("idea_captured", response_language),
            cards=[],
            language=response_language,
        )

    if normalized.lower().startswith("atlas, bewerte das gnadenlos"):
        idea = _latest_idea(session, user.id)
        if not idea:
            return AssistantResponse(
                text=_localized_text("idea_missing", response_language),
                cards=[],
                language=response_language,
            )
        evaluation = _default_evaluation(idea)
        idea.evaluation_json = evaluation
        idea.status = models.IdeaStatus.EVALUATED
        idea.updated_at = datetime.utcnow()
        session.add(idea)
        response_text = _localized_text("idea_evaluated", response_language).format(title=idea.title)
        return AssistantResponse(text=response_text, cards=[], language=response_language)

    if normalized.lower().startswith("atlas, mach daraus ein projektplan"):
        idea = _latest_idea(session, user.id)
        if not idea:
            return AssistantResponse(
                text=_localized_text("idea_missing", response_language),
                cards=[],
                language=response_language,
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
        plan = models.DevPlan(
            project_id=project.id,
            architecture_md=f"# Plan for {idea.title}\n- Draft architecture\n- Identify milestones",
            tickets_json=[{"id": "DEV-1", "title": idea.title, "status": "proposed"}],
            created_at=datetime.utcnow(),
        )
        session.add(project)
        session.flush()
        plan.project_id = project.id
        session.add(plan)
        idea.status = models.IdeaStatus.CONVERTED
        idea.updated_at = datetime.utcnow()
        session.add(idea)
        return AssistantResponse(
            text=_localized_text("idea_converted", response_language),
            cards=[],
            language=response_language,
        )
    return None


def _latest_idea(session: Session, user_id: int) -> models.Idea | None:
    return (
        session.query(models.Idea)
        .filter(models.Idea.user_id == user_id)
        .order_by(models.Idea.created_at.desc())
        .first()
    )


def _default_evaluation(idea: models.Idea) -> dict:
    return {
        "value": "Potentially high if it reduces toil or creates new leverage.",
        "feasibility": "Feasible with a small spike and clear scope.",
        "risk": "Moderate risk without clear owner or timeline.",
        "next_steps": [
            f"Define success criteria for {idea.title}.",
            "Draft an MVP scope.",
            "Identify dependencies and stakeholders.",
        ],
    }
    record = (
        session.query(models.CallRecord)
        .filter(
            models.CallRecord.user_id == user.id,
            models.CallRecord.status.in_(["screening", "ringing"]),
        )
        .order_by(models.CallRecord.created_at.desc())
        .first()
    )
    if not record:
        return AssistantResponse(
            text=_localized_text("no_pending_call", response_language),
            cards=[],
            language=response_language,
        )
    if "durchstellen" in normalized:
        record.status = "routed"
        record.routing_action = "forward"
        action_text = _localized_text("call_forwarded", response_language)
    elif "ablehnen" in normalized:
        record.status = "rejected"
        record.routing_action = "rejected"
        action_text = _localized_text("call_rejected", response_language)
    else:
        record.status = "assistant"
        record.routing_action = "assistant"
        action_text = _localized_text("call_assistant", response_language)
    record.updated_at = datetime.utcnow()
    session.add(record)
    create_hud_card(
        session,
        user.id,
        "call_route_decision",
        {"call_id": record.id, "action": record.routing_action},
        priority=70,
    )
    return AssistantResponse(text=action_text, cards=[], language=response_language)


def _localized_text(key: str, language_code: str) -> str:
    translations = {
        "clarify": {
            "de": "Ich bin mir nicht sicher, kannst du das bitte genauer erklären?",
            "en": "I'm not sure — could you clarify?",
        },
        "no_followups": {
            "de": "Keine offenen Follow-ups.",
            "en": "No open follow-ups.",
        },
        "followups_summary": {
            "de": "Offene Follow-ups: {summary}",
            "en": "Open follow-ups: {summary}",
        },
        "followup_created": {
            "de": "Erinnerung gesetzt für {name} in {days} Tagen.",
            "en": "Reminder set for {name} in {days} days.",
        },
        "no_pending_approval": {
            "de": "Keine ausstehende Genehmigung gefunden.",
            "en": "No pending approval found.",
        },
        "no_active_vision_session": {
            "de": "Keine aktive Kamerasitzung gefunden.",
            "en": "No active camera session found.",
        },
        "approval_already_pending": {
            "de": "Eine passende Genehmigung ist bereits offen.",
            "en": "A matching approval is already pending.",
        },
        "meeting_confirmed": {
            "de": "Termin bestätigt: {title} um {start}.",
            "en": "Meeting confirmed: {title} at {start}.",
        },
        "approval_granted": {
            "de": "Genehmigung {approval_id} erteilt.",
            "en": "Approval {approval_id} granted.",
        },
        "approval_rejected": {
            "de": "Genehmigung {approval_id} abgelehnt.",
            "en": "Approval {approval_id} rejected.",
        },
        "approval_change": {
            "de": "Änderung vermerkt für Genehmigung {approval_id}.",
            "en": "Change noted for approval {approval_id}.",
        },
        "approval_details": {
            "de": "Details zu Genehmigung {approval_id}: {summary}",
            "en": "Approval {approval_id} details: {summary}",
        },
        "approval_draft_ready": {
            "de": "Verstanden. Entwurf erstellt. Genehmigen?",
            "en": "Understood. Draft created. Approve?",
        },
        "mode_applied": {
            "de": "Modus aktiviert.",
            "en": "Mode activated.",
        },
        "no_pending_call": {
            "de": "Keine ausstehende Weiterleitung gefunden.",
            "en": "No pending call found.",
        },
        "call_forwarded": {
            "de": "Ich stelle den Anruf jetzt durch.",
            "en": "Forwarding the call now.",
        },
        "call_rejected": {
            "de": "Anruf abgelehnt.",
            "en": "Call declined.",
        },
        "call_assistant": {
            "de": "Atlas übernimmt den Anruf.",
            "en": "Atlas will handle the call.",
        },
        "change_requested": {
            "de": "Änderungen angefordert",
            "en": "Changes requested",
        },
        "goal_recorded": {
            "de": "Verstanden. Ich passe meinen Stil künftig an.",
            "en": "Understood. I'll adjust my style going forward.",
        },
        "firetv_executed": {
            "de": "Fire TV Befehl ausgeführt.",
            "en": "Fire TV command executed.",
        },
        "firetv_scheduled": {
            "de": "Fire TV Befehl in {minutes} Minuten geplant.",
            "en": "Fire TV command scheduled in {minutes} minutes.",
        },
        "mirror_intro": {
            "de": "Hier ist eine neutrale Wochenreflexion:",
            "en": "Here is a neutral weekly reflection:",
        },
        "truth_prompt": {
            "de": "Willst du die direkte Wahrheit hören?",
            "en": "Do you want the direct truth?",
        },
        "truth_gentle": {
            "de": "Alles klar. Ich lasse es dabei und kann später eine sanfte Zusammenfassung geben.",
            "en": "Understood. I’ll leave it for now and can offer a gentler summary later.",
        },
        "truth_pref_updated": {
            "de": "Verstanden. Ich frage nur, wenn es wirklich wichtig ist.",
            "en": "Got it. I’ll ask only when it’s important.",
        },
        "idea_captured": {
            "de": "Idee gespeichert.",
            "en": "Idea captured.",
        },
        "idea_missing": {
            "de": "Keine Idee gefunden, die ich bewerten kann.",
            "en": "No idea found to evaluate.",
        },
        "idea_evaluated": {
            "de": "Bewertung abgeschlossen für: {title}.",
            "en": "Evaluation complete for: {title}.",
        },
        "idea_converted": {
            "de": "Idee in Projektplan umgewandelt.",
            "en": "Idea converted into a project plan.",
        },
        "memory_intro": {
            "de": "Hier ist, was ich gefunden habe:",
            "en": "Here is what I found:",
        },
        "done": {
            "de": "Erledigt.",
            "en": "Done.",
        },
        "uncertain_prompt": {
            "de": "Soll ich auf Deutsch oder Englisch antworten?",
            "en": "Should I reply in English or German?",
        },
    }
    return translations.get(key, {}).get(language_code, translations.get(key, {}).get("en", ""))


def _ensure_response_language(text: str, language_code: str) -> str:
    detected = language.detect_language(text).language
    if detected != language_code:
        return _localized_text("done", language_code)
    return text


def _append_uncertainty_prompt(text: str, language_code: str) -> str:
    prompt = _localized_text("uncertain_prompt", language_code)
    return f"{text}\n\n{prompt}"


def _format_followup_entry(action: str, due_date, language_code: str) -> str:
    connector = "by" if language_code == "en" else "bis"
    return f"{action} {connector} {due_date}"


def _extract_highlights(summary_md: str, max_items: int = 3) -> list[str]:
    lines = [line.strip() for line in summary_md.splitlines()]
    highlights: list[str] = []
    capture = False
    for line in lines:
        if line.startswith("## Highlights"):
            capture = True
            continue
        if capture and line.startswith("## "):
            break
        if capture and line.startswith("- "):
            highlights.append(line)
        if len(highlights) >= max_items:
            break
    return highlights


def _summarize_context(context_md: str, max_items: int = 3) -> str:
    lines = [line.strip() for line in context_md.splitlines() if line.strip()]
    bullet_lines = [line for line in lines if line.startswith("- ")]
    if bullet_lines:
        return "\n".join(bullet_lines[:max_items])
    return "\n".join(lines[:max_items])
