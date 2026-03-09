from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import learning, models, style
from libs.core.workstyle import get_or_create_work_style
from libs.core.call_tools import CallTool
from libs.core.crypto import decrypt, encrypt
from libs.core.intent import IntentMatch
from libs.core.schemas import (
    CallFollowUpRead,
    CallPolicyRead,
    CallPolicyUpdate,
    CallRecordRead,
    CallResolveRequest,
    CallStartRequest,
    CallStartResponse,
    CallStatusRead,
    CallSummaryRead,
    CallTranscriptRead,
)
from libs.core.twilio_client import TwilioClient

from ..deps import get_current_user, get_db, require_roles
from ..event_bus import event_bus
from .hud import create_hud_card
from ..followup_intelligence import detect_follow_up_from_call, ensure_follow_up
from ..scheduling import handle_scheduling_intent
from .calendar import get_calendar_client

router = APIRouter(prefix="/calls", tags=["calls"])

ALLOWED_ACTIONS = {
    "forward",
    "voicemail",
    "callback",
    "schedule",
    "assistant",
    "blocked",
    "rejected",
}


def get_twilio_client() -> CallTool:
    return TwilioClient()


def _consent_note(record: models.CallRecord) -> str | None:
    if record.consent_required is False:
        return "Consent not required."
    if record.consent_granted:
        return "Consent granted."
    if record.status in {"screening", "ringing"}:
        return "Consent pending."
    return "Consent not granted."


def _record_to_read(record: models.CallRecord) -> CallRecordRead:
    return CallRecordRead(
        id=record.id,
        call_id=record.call_id,
        to_number=decrypt(record.to_number_enc),
        caller_id=decrypt(record.caller_id_enc),
        status=record.status,
        routing_action=record.routing_action,
        caller_name=record.caller_name,
        consent_required=record.consent_required,
        consent_granted=record.consent_granted,
        consent_note=_consent_note(record),
        transcript=record.transcript,
        summary=record.summary,
        created_at=record.created_at,
    )


def _summarize_transcript(transcript: str) -> str:
    excerpt = transcript.strip().replace("\n", " ")
    if len(excerpt) <= 200:
        return excerpt
    return f"{excerpt[:200].rstrip()}..."


def _normalize_number(value: str) -> str:
    return "".join(char for char in value if char.isdigit() or char == "+")


def _get_policy(session: Session, user: models.User) -> models.CallPolicy:
    policy = (
        session.query(models.CallPolicy)
        .filter(models.CallPolicy.user_id == user.id)
        .first()
    )
    if policy:
        return policy
    policy = models.CallPolicy(
        user_id=user.id,
        vip_numbers_enc=[],
        blocked_numbers_enc=[],
        office_hours_json={"start": "09:00", "end": "18:00", "days": [0, 1, 2, 3, 4]},
        unknown_action="voicemail",
        scheduling_permission=True,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(policy)
    session.flush()
    return policy


def _decrypt_numbers(items: list[str] | None) -> list[str]:
    if not items:
        return []
    return [decrypt(item) for item in items]


def _is_office_hours(office_hours: dict | None, now: datetime) -> bool:
    if not office_hours:
        return True
    start = office_hours.get("start", "09:00")
    end = office_hours.get("end", "18:00")
    days = office_hours.get("days", [0, 1, 2, 3, 4])
    if now.weekday() not in days:
        return False
    start_h, start_m = [int(part) for part in start.split(":")]
    end_h, end_m = [int(part) for part in end.split(":")]
    start_time = now.replace(hour=start_h, minute=start_m, second=0, microsecond=0)
    end_time = now.replace(hour=end_h, minute=end_m, second=0, microsecond=0)
    return start_time <= now <= end_time


def _match_contact_profile(session: Session, user: models.User, caller_number: str) -> models.ContactProfile | None:
    normalized = _normalize_number(caller_number)
    profiles = (
        session.query(models.ContactProfile)
        .filter(models.ContactProfile.user_id == user.id)
        .all()
    )
    for profile in profiles:
        numbers = _decrypt_numbers(profile.phone_numbers_enc)
        if any(_normalize_number(item) == normalized for item in numbers):
            return profile
    return None


def _determine_routing(policy: models.CallPolicy, caller_number: str, now: datetime) -> str:
    vip = _decrypt_numbers(policy.vip_numbers_enc)
    blocked = _decrypt_numbers(policy.blocked_numbers_enc)
    normalized = _normalize_number(caller_number)
    if any(_normalize_number(item) == normalized for item in blocked):
        return "blocked"
    if any(_normalize_number(item) == normalized for item in vip):
        return "forward"
    explicit_unknown_action = str(policy.unknown_action or "").strip().lower()
    if explicit_unknown_action and explicit_unknown_action != "voicemail":
        return _normalize_action(explicit_unknown_action, policy)
    if _is_office_hours(policy.office_hours_json, now):
        return "forward"
    return _normalize_action(policy.unknown_action or "voicemail", policy)


def _normalize_action(action: str, policy: models.CallPolicy | None = None) -> str:
    normalized = (action or "").strip().lower()
    if normalized == "message":
        normalized = "voicemail"
    if normalized not in ALLOWED_ACTIONS:
        normalized = "voicemail"
    if normalized == "schedule" and policy and not policy.scheduling_permission:
        return "callback"
    return normalized


def _status_for_action(action: str) -> str:
    if action == "forward":
        return "ringing"
    if action == "voicemail":
        return "voicemail"
    if action == "blocked":
        return "blocked"
    if action == "rejected":
        return "rejected"
    return "assistant"


def _caller_label(record: models.CallRecord) -> str:
    if record.caller_name:
        return record.caller_name
    return decrypt(record.caller_id_enc)


def _get_schedule_payload(payload: CallResolveRequest, caller_label: str) -> dict | None:
    window = payload.schedule_window or {}
    if not window.get("from") or not window.get("to"):
        return None
    return {
        "title": payload.schedule_title or f"Call with {caller_label}",
        "participants": payload.schedule_attendees or [],
        "time_window": {"from": window["from"], "to": window["to"]},
        "duration_minutes": payload.schedule_duration_minutes or 30,
        "preference": payload.schedule_preference or "any",
        "options_requested": payload.schedule_options_requested or 3,
    }


@router.get("", response_model=list[CallRecordRead])
def list_calls(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    records = (
        session.query(models.CallRecord)
        .filter(models.CallRecord.user_id == user.id)
        .order_by(models.CallRecord.created_at.desc())
        .all()
    )
    return [_record_to_read(record) for record in records]


@router.get("/policy", response_model=CallPolicyRead)
def get_policy(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    policy = _get_policy(session, user)
    return CallPolicyRead(
        vip_numbers=_decrypt_numbers(policy.vip_numbers_enc),
        blocked_numbers=_decrypt_numbers(policy.blocked_numbers_enc),
        office_hours=policy.office_hours_json,
        unknown_action=policy.unknown_action,
        scheduling_permission=policy.scheduling_permission,
    )


@router.patch("/policy", response_model=CallPolicyRead)
def update_policy(
    payload: CallPolicyUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    policy = _get_policy(session, user)
    updates = payload.model_dump(exclude_unset=True)
    if "vip_numbers" in updates and updates["vip_numbers"] is not None:
        policy.vip_numbers_enc = [encrypt(number).ciphertext for number in updates["vip_numbers"]]
    if "blocked_numbers" in updates and updates["blocked_numbers"] is not None:
        policy.blocked_numbers_enc = [encrypt(number).ciphertext for number in updates["blocked_numbers"]]
    if "office_hours" in updates:
        policy.office_hours_json = updates["office_hours"]
    if "unknown_action" in updates and updates["unknown_action"]:
        policy.unknown_action = updates["unknown_action"]
    if "scheduling_permission" in updates and updates["scheduling_permission"] is not None:
        policy.scheduling_permission = updates["scheduling_permission"]
    policy.updated_at = datetime.utcnow()
    session.add(policy)
    return CallPolicyRead(
        vip_numbers=_decrypt_numbers(policy.vip_numbers_enc),
        blocked_numbers=_decrypt_numbers(policy.blocked_numbers_enc),
        office_hours=policy.office_hours_json,
        unknown_action=policy.unknown_action,
        scheduling_permission=policy.scheduling_permission,
    )


@router.post("/webhook/incoming")
def incoming_call(
    payload: dict,
    session: Session = Depends(get_db),
):
    user_id = payload.get("user_id")
    from_number = payload.get("from") or payload.get("From") or ""
    to_number = payload.get("to") or payload.get("To") or ""
    if not user_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing user_id")
    user = session.get(models.User, int(user_id))
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    policy = _get_policy(session, user)
    now = datetime.utcnow()
    routing_action = _determine_routing(policy, from_number, now)
    profile = _match_contact_profile(session, user, from_number)
    caller_name = profile.display_name if profile else None

    record = models.CallRecord(
        user_id=user.id,
        call_id=payload.get("call_id", f"incoming_{uuid.uuid4().hex}"),
        to_number_enc=encrypt(to_number).ciphertext,
        caller_id_enc=encrypt(from_number).ciphertext,
        status="screening",
        routing_action=routing_action,
        caller_name=caller_name,
        consent_required=True,
        consent_granted=False,
        confirmation_hash=hashlib.sha256(secrets.token_urlsafe(16).encode("utf-8")).hexdigest(),
        created_at=now,
        updated_at=now,
    )
    session.add(record)
    session.flush()

    disclosure = "You are speaking with Jarvis, a virtual assistant for call handling."
    if routing_action == "forward":
        record.status = _status_for_action(routing_action)
        record.updated_at = datetime.utcnow()
        create_hud_card(
            session,
            user.id,
            "incoming_call",
            {
                "call_id": record.id,
                "caller": from_number,
                "caller_name": caller_name,
                "action": "forward",
            },
            priority=90,
        )
        event_bus.publish("incoming_call", {"call_id": record.id})
        return {
            "action": "forward",
            "disclosure": disclosure,
            "call_id": record.id,
            "consent_required": record.consent_required,
        }

    if routing_action == "blocked":
        record.status = _status_for_action(routing_action)
        record.updated_at = datetime.utcnow()
        return {
            "action": "blocked",
            "disclosure": disclosure,
            "call_id": record.id,
            "consent_required": record.consent_required,
        }

    record.status = _status_for_action(routing_action)
    record.updated_at = datetime.utcnow()
    create_hud_card(
        session,
        user.id,
        "call_screened",
        {
            "call_id": record.id,
            "caller": from_number,
            "action": routing_action,
        },
        priority=70,
    )
    event_bus.publish("incoming_call", {"call_id": record.id})
    return {
        "action": routing_action,
        "disclosure": disclosure,
        "call_id": record.id,
        "consent_required": record.consent_required,
    }


@router.post("/webhook/consent")
def record_consent(
    payload: dict,
    session: Session = Depends(get_db),
):
    call_id = payload.get("call_id")
    consent = bool(payload.get("consent"))
    record = (
        session.query(models.CallRecord)
        .filter(models.CallRecord.call_id == call_id)
        .first()
    )
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call record not found")
    record.consent_granted = consent
    record.updated_at = datetime.utcnow()
    session.add(record)
    return {"status": "ok"}


@router.post("/webhook/transcript")
def ingest_transcript(
    payload: dict,
    session: Session = Depends(get_db),
):
    call_id = payload.get("call_id")
    transcript = payload.get("transcript")
    record = (
        session.query(models.CallRecord)
        .filter(models.CallRecord.call_id == call_id)
        .first()
    )
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call record not found")
    if record.consent_granted and transcript:
        record.transcript = transcript
        record.updated_at = datetime.utcnow()
        session.add(record)
    return {"status": "ok"}


@router.post("/webhook/resolve")
def resolve_call(
    payload: CallResolveRequest,
    session: Session = Depends(get_db),
):
    if payload.record_id:
        record = session.get(models.CallRecord, payload.record_id)
    elif payload.call_id:
        record = (
            session.query(models.CallRecord)
            .filter(models.CallRecord.call_id == payload.call_id)
            .order_by(models.CallRecord.created_at.desc())
            .first()
        )
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing call identifier")

    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call record not found")

    user = session.get(models.User, record.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    policy = _get_policy(session, user)
    action = _normalize_action(payload.action, policy)
    record.routing_action = action
    record.status = _status_for_action(action)
    if payload.reason:
        record.summary = payload.reason
    if payload.transcript and record.consent_granted:
        record.transcript = payload.transcript
    record.updated_at = datetime.utcnow()
    session.add(record)

    follow_up = None
    schedule_status = None
    caller_label = _caller_label(record)
    if action not in {"forward", "blocked", "rejected"}:
        follow_up_days = payload.follow_up_in_days or 1
        due_at = datetime.utcnow() + timedelta(days=follow_up_days)
        if action == "callback":
            suggested_action = f"Call back {caller_label}."
        elif action == "schedule":
            suggested_action = f"Schedule a call with {caller_label}."
        elif action == "voicemail":
            suggested_action = f"Review voicemail from {caller_label}."
        else:
            suggested_action = f"Review call summary from {caller_label}."
        if payload.reason:
            suggested_action = f"{suggested_action} ({payload.reason})"
        follow_up = ensure_follow_up(
            session,
            user,
            source="call",
            due_at=due_at,
            suggested_action=suggested_action,
            contact=None,
        )

    if action == "schedule" and policy.scheduling_permission:
        schedule_payload = _get_schedule_payload(payload, caller_label)
        if schedule_payload:
            try:
                calendar_tool = get_calendar_client(session=session, user=user)
                intent = IntentMatch(intent="propose_times", payload=schedule_payload, requires_confirmation=True)
                handle_scheduling_intent(intent, session, user, calendar_tool)
                schedule_status = "proposed"
            except HTTPException:
                schedule_status = "missing_calendar"
            except ValueError:
                schedule_status = "invalid_window"
        else:
            schedule_status = "missing_window"
    elif action == "schedule":
        schedule_status = "policy_disabled"

    return {
        "status": "ok",
        "action": action,
        "follow_up_id": follow_up.id if follow_up else None,
        "schedule_status": schedule_status,
    }


@router.post("", response_model=CallStartResponse)
def create_call(
    payload: CallStartRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    token = secrets.token_urlsafe(16)
    confirmation_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    try:
        to_number_enc = encrypt(payload.to_number).ciphertext
        caller_id_enc = encrypt(payload.caller_id).ciphertext
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    pending_call_id = f"pending_{uuid.uuid4().hex}"

    record = models.CallRecord(
        user_id=user.id,
        call_id=pending_call_id,
        to_number_enc=to_number_enc,
        caller_id_enc=caller_id_enc,
        status="pending_confirmation",
        confirmation_hash=confirmation_hash,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(record)
    session.flush()

    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"call_pending:{record.id}",
            path="/calls",
            method="POST",
        )
    )

    response = _record_to_read(record)
    response_dict = response.model_dump()
    response_dict["confirmation_token"] = token
    return response_dict


@router.post("/{record_id}/start", response_model=CallStatusRead)
def start_call(
    record_id: int,
    payload: dict,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER)),
    tool: CallTool = Depends(get_twilio_client),
):
    token = payload.get("confirmation_token")
    if not token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing confirmation token")

    record = session.get(models.CallRecord, record_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call record not found")

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    if token_hash != record.confirmation_hash:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid confirmation token")

    to_number = decrypt(record.to_number_enc)
    caller_id = decrypt(record.caller_id_enc)

    try:
        result = tool.start(to_number, caller_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    record.call_id = result.call_id
    record.status = result.status
    record.updated_at = datetime.utcnow()
    session.add(record)

    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"call_start:{record.call_id}",
            path=f"/calls/{record_id}/start",
            method="POST",
        )
    )

    return CallStatusRead.model_validate(record)


@router.get("/{record_id}/status", response_model=CallStatusRead)
def get_status(
    record_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: CallTool = Depends(get_twilio_client),
):
    record = session.get(models.CallRecord, record_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call record not found")

    status_result = tool.status(record.call_id)
    record.status = status_result.status
    record.updated_at = datetime.utcnow()
    session.add(record)

    return CallStatusRead.model_validate(record)


@router.get("/{record_id}/transcript", response_model=CallTranscriptRead)
def get_transcript(
    record_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: CallTool = Depends(get_twilio_client),
):
    record = session.get(models.CallRecord, record_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call record not found")

    if record.transcript is None:
        transcript = tool.get_transcript(record.call_id)
        if transcript:
            record.transcript = transcript
            record.updated_at = datetime.utcnow()
            session.add(record)

    return CallTranscriptRead(transcript=record.transcript)


@router.get("/{record_id}/summary", response_model=CallSummaryRead)
def get_summary(
    record_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = session.get(models.CallRecord, record_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call record not found")

    if record.summary is None and record.transcript:
        record.summary = _summarize_transcript(record.transcript)
        record.updated_at = datetime.utcnow()
        session.add(record)
        due_at = detect_follow_up_from_call(record.transcript)
        if due_at:
            ensure_follow_up(
                session,
                user,
                source="call",
                due_at=due_at,
                suggested_action="Follow up on recent call",
                contact=None,
            )

    return CallSummaryRead(summary=record.summary)


@router.get("/{record_id}/follow-up", response_model=CallFollowUpRead)
def get_follow_up(
    record_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = session.get(models.CallRecord, record_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call record not found")

    tone = style.ensure_default_tone_profile(session, user.id)
    stance = record.summary or "Follow up on recent call."
    context = style.ToneContext(situation=style.infer_situation(stance))
    work_style = get_or_create_work_style(session, user.id)
    behavior = learning.ensure_behavior_model(session, user.id)
    enforcement = style.enforce_response_style(
        tone_profile=tone,
        recipient_name="there",
        stance=stance,
        constraints=None,
        input_text=stance,
        context=context,
        work_style=work_style,
        behavior=behavior,
        explicit_variant="safe",
    )
    result = enforcement.validation
    return CallFollowUpRead(note=enforcement.message, score=result.score, violations=result.violations)

