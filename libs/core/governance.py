from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

from . import approvals, models, vault


def _payload_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def create_action_intent(
    session,
    user_id: int,
    action_type: str,
    payload: dict[str, Any],
) -> models.ActionIntent:
    payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    secret = vault.store_secret(payload_json)
    intent = models.ActionIntent(
        user_id=user_id,
        action_type=action_type,
        payload_hash=_payload_hash(payload),
        payload_enc=secret.ciphertext,
        payload_key_version=secret.key_version,
        status=models.ActionIntentStatus.PENDING,
        created_at=datetime.utcnow(),
    )
    session.add(intent)
    session.flush()
    return intent


def request_action_intent(
    session,
    user_id: int,
    action_type: str,
    payload: dict[str, Any],
    summary_md: str,
    task_id: int | None = None,
    step_index: int | None = None,
    expires_at: datetime | None = None,
) -> models.ApprovalRequest:
    payload_hash = _payload_hash(payload)
    now = datetime.utcnow()
    task_filters = [models.ApprovalRequest.task_id == task_id]
    if task_id is None:
        task_filters = [models.ApprovalRequest.task_id.is_(None)]
    step_filters = [models.ApprovalRequest.step_index == step_index]
    if step_index is None:
        step_filters = [models.ApprovalRequest.step_index.is_(None)]
    existing = (
        session.query(models.ApprovalRequest)
        .join(models.ActionIntent, models.ApprovalRequest.action_intent_id == models.ActionIntent.id)
        .filter(
            models.ApprovalRequest.user_id == user_id,
            models.ApprovalRequest.action_type == action_type,
            models.ApprovalRequest.status == models.ApprovalStatus.PENDING,
            models.ActionIntent.payload_hash == payload_hash,
            models.ActionIntent.status == models.ActionIntentStatus.PENDING,
            models.ApprovalRequest.expires_at > now,
            *task_filters,
            *step_filters,
        )
        .order_by(models.ApprovalRequest.created_at.desc())
        .first()
    )
    if existing:
        return existing

    intent = create_action_intent(session, user_id, action_type, payload)
    request = models.ApprovalRequest(
        user_id=user_id,
        task_id=task_id,
        step_index=step_index,
        action_intent_id=intent.id,
        action_type=action_type,
        action_payload_json=approvals.redact_payload(payload),
        summary_md=summary_md,
        status=models.ApprovalStatus.PENDING,
        expires_at=expires_at or (datetime.utcnow() + timedelta(hours=2)),
    )
    session.add(request)
    session.flush()
    return request


def update_action_intent_status(
    session,
    intent_id: int,
    status: models.ActionIntentStatus,
) -> models.ActionIntent:
    intent = session.get(models.ActionIntent, intent_id)
    if not intent:
        raise PermissionError("Action intent not found")
    intent.status = status
    session.add(intent)
    return intent


def require_approved_action_intent(
    session,
    user_id: int,
    action_type: str,
    payload: dict[str, Any],
) -> models.ActionIntent:
    payload_hash = _payload_hash(payload)
    intent = (
        session.query(models.ActionIntent)
        .filter(
            models.ActionIntent.user_id == user_id,
            models.ActionIntent.action_type == action_type,
            models.ActionIntent.payload_hash == payload_hash,
            models.ActionIntent.status == models.ActionIntentStatus.APPROVED,
        )
        .order_by(models.ActionIntent.created_at.desc())
        .first()
    )
    if not intent:
        raise PermissionError("Missing approved action intent")
    return intent


def require_action_intent_for_approval(
    session,
    request: models.ApprovalRequest,
    required_status: models.ActionIntentStatus,
) -> models.ActionIntent:
    if not request.action_intent_id:
        raise PermissionError("Approval request missing action intent")
    intent = session.get(models.ActionIntent, request.action_intent_id)
    if not intent:
        raise PermissionError("Action intent not found")
    if intent.status != required_status:
        raise PermissionError("Action intent not approved")
    return intent


def read_action_intent_payload(
    session,
    request: models.ApprovalRequest,
) -> dict[str, Any]:
    if not request.action_intent_id:
        raise PermissionError("Approval request missing action intent")
    intent = session.get(models.ActionIntent, request.action_intent_id)
    if not intent:
        raise PermissionError("Action intent not found")
    payload_json = vault.read_secret(intent.payload_enc)
    return json.loads(payload_json)
