from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import (
    approvals,
    backup_orchestrator,
    broker_tools,
    data_access,
    dev_copilot,
    governance,
    home_assistant,
    knowledge_vault,
    models,
    self_update,
    user_model,
    vault,
)
from libs.core.crypto import decrypt
from libs.core.gmail_client import GmailClient
from libs.core import learning, style
from libs.core.schemas import ApprovalDecision, ApprovalRequestCreate, ApprovalRequestRead, SafeApplyRequest

from ..calendar_actions import apply_calendar_action
from ..deps import (
    ensure_device_scopes,
    get_current_user,
    get_current_user_optional,
    get_db,
    get_device_token_optional,
    require_roles,
)
from ..event_bus import event_bus
from .hud import create_hud_card
from . import devops

router = APIRouter(prefix="/approvals", tags=["approvals"])


def _today_window() -> tuple[datetime, datetime]:
    now = datetime.utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = now.replace(hour=23, minute=59, second=59, microsecond=999999)
    return start, end


def _trade_daily_loss(session: Session, user_id: int) -> float:
    start, end = _today_window()
    executions = (
        session.query(models.TradeExecution)
        .join(models.TradeProposal, models.TradeExecution.proposal_id == models.TradeProposal.id)
        .filter(
            models.TradeProposal.user_id == user_id,
            models.TradeExecution.filled_at.isnot(None),
            models.TradeExecution.filled_at >= start,
            models.TradeExecution.filled_at <= end,
        )
        .all()
    )
    return sum(item.realized_pnl or 0.0 for item in executions)


def _trade_count_today(session: Session, user_id: int) -> int:
    start, end = _today_window()
    return (
        session.query(models.TradeExecution)
        .join(models.TradeProposal, models.TradeExecution.proposal_id == models.TradeProposal.id)
        .filter(
            models.TradeProposal.user_id == user_id,
            models.TradeExecution.placed_at.isnot(None),
            models.TradeExecution.placed_at >= start,
            models.TradeExecution.placed_at <= end,
        )
        .count()
    )


def _log_audit(
    session: Session,
    user_id: int,
    action: str,
    payload: dict,
    path: str,
    method: str,
) -> None:
    redacted = approvals.redact_payload(payload)
    session.add(
        models.AuditLog(
            actor_id=user_id,
            action=f"{action}:{json.dumps(redacted, sort_keys=True)}",
            path=path,
            method=method,
        )
    )


@router.post("/request", response_model=ApprovalRequestRead)
def create_request(
    payload: ApprovalRequestCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    expires_at = payload.expires_at or (datetime.utcnow() + timedelta(hours=2))
    request = governance.request_action_intent(
        session,
        user.id,
        payload.action_type,
        payload.action_payload_json,
        payload.summary_md,
        task_id=payload.task_id,
        step_index=payload.step_index,
        expires_at=expires_at,
    )
    create_hud_card(
        session,
        user.id,
        "approval_request",
        {"approval_id": request.id, "summary": payload.summary_md},
        priority=90,
    )
    event_bus.publish("new_approval", {"approval_id": request.id, "action_type": payload.action_type})
    _log_audit(
        session,
        user.id,
        "approval_request",
        {"approval_id": request.id, "action_type": payload.action_type},
        "/approvals/request",
        "POST",
    )
    return ApprovalRequestRead.model_validate(request)


@router.get("/pending", response_model=list[ApprovalRequestRead])
def list_pending(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    now = datetime.utcnow()
    pending = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user.id,
            models.ApprovalRequest.status == models.ApprovalStatus.PENDING,
        )
        .order_by(models.ApprovalRequest.created_at.asc())
        .all()
    )
    for request in pending:
        if request.expires_at and request.expires_at <= now:
            request.status = models.ApprovalStatus.EXPIRED
            session.add(request)
    pending = [item for item in pending if item.status == models.ApprovalStatus.PENDING]
    return [ApprovalRequestRead.model_validate(item) for item in pending]


@router.post("/{approval_id}/approve", response_model=ApprovalRequestRead)
def approve_request(
    approval_id: int,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    if not user:
        if not device_token:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")
        ensure_device_scopes(device_token, "approvals:write")
        user = _resolve_device_user(session, device_token)
    if user.role != models.UserRole.OWNER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
    request = session.get(models.ApprovalRequest, approval_id)
    if not request or request.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    if request.status != models.ApprovalStatus.PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval is not pending")

    if request.action_type in {"send_email", "schedule_event", "update_event", "smarthome_action", "execute_trade"}:
        _ensure_action_intent_linked(session, request)

    request.status = models.ApprovalStatus.APPROVED
    request.approved_at = datetime.utcnow()
    session.add(request)
    if request.action_intent_id:
        governance.update_action_intent_status(session, request.action_intent_id, models.ActionIntentStatus.APPROVED)
    _log_audit(
        session,
        user.id,
        "approval_approved",
        {"approval_id": request.id},
        f"/approvals/{approval_id}/approve",
        "POST",
    )
    if request.action_type == "send_email":
        _require_action_intent(session, request, models.ActionIntentStatus.APPROVED)
        draft_id = request.action_payload_json.get("draft_id")
        if draft_id:
            account = (
                session.query(models.OAuthAccount)
                .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
                .first()
            )
            if account:
                client = GmailClient(decrypt(account.access_token_enc))
                client.send_draft(draft_id)
        user_model.record_signal(
            session,
            user.id,
            "approved_draft",
            {"draft_id": draft_id},
        )
        learning.record_preference_adjustment(
            session,
            user.id,
            what_changed="email_draft",
            before="draft",
            after="approved",
        )
        learning.record_approval_feedback(session, user.id, "send_email", "approved")
    if request.action_type in {"schedule_event", "update_event"}:
        _require_action_intent(session, request, models.ActionIntentStatus.APPROVED)
        apply_calendar_action(session, user, request)
        _record_meeting_preference(session, user, request)
        learning.record_approval_feedback(session, user.id, request.action_type, "approved")
    if request.action_type == "update_tone_profile":
        tone_profile = style.ensure_default_tone_profile(session, user.id)
        payload = request.action_payload_json or {}
        rules = tone_profile.rules_json or {}
        if "brevity_delta" in payload:
            rules["brevity"] = max(0, min(100, int(rules.get("brevity", 50)) + int(payload["brevity_delta"])))
        if "formality_delta" in payload:
            rules["formality"] = max(0, min(100, int(rules.get("formality", 50)) + int(payload["formality_delta"])))
        tone_profile.rules_json = rules
        tone_profile.updated_at = datetime.utcnow()
        session.add(tone_profile)
    if request.action_type == "apply_user_model":
        payload = request.action_payload_json or {}
        proposal_id = payload.get("proposal_id")
        proposal = session.get(models.UserModelProposal, proposal_id) if proposal_id else None
        if proposal and proposal.user_id == user.id:
            user_model.apply_proposal(session, proposal)
    if request.action_type == "persist_person_label":
        payload = request.action_payload_json or {}
        label_id = payload.get("person_label_id")
        label = session.get(models.PersonLabel, label_id) if label_id else None
        if label and label.user_id == user.id:
            track = (
                session.query(models.FaceTrack)
                .filter(
                    models.FaceTrack.person_label_id == label.id,
                    models.FaceTrack.embedding_vector.isnot(None),
                )
                .order_by(models.FaceTrack.last_seen_ts.desc())
                .first()
            )
            if track:
                session.add(
                    models.FaceEmbedding(
                        person_label_id=label.id,
                        embedding_vector=track.embedding_vector,
                        created_at=datetime.utcnow(),
                    )
                )
    if request.action_type == "smarthome_action":
        _require_action_intent(session, request, models.ActionIntentStatus.APPROVED)
        config = (
            session.query(models.HomeAssistantConfig)
            .filter(models.HomeAssistantConfig.user_id == user.id)
            .first()
        )
        if config:
            client = home_assistant.HomeAssistantClient(config.base_url, vault.read_secret(config.token_enc))
            payload = request.action_payload_json or {}
            domain = payload.get("domain")
            service = payload.get("service")
            entity_id = payload.get("entity_id")
            if domain and service and entity_id:
                client.call_service(domain, service, {"entity_id": entity_id})
    if request.action_type == "vault_export":
        payload = request.action_payload_json or {}
        asset_ids = payload.get("asset_ids") or []
        target_path = payload.get("target_path") or "exports"
        mode = payload.get("mode") or "copy"
        assets = (
            session.query(models.FileAsset)
            .filter(models.FileAsset.owner_user_id == user.id)
            .filter(models.FileAsset.id.in_(asset_ids))
            .all()
        )
        results = knowledge_vault.export_assets(session, user.id, assets, target_path, mode)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action="vault_export",
                path=target_path,
                method="POST",
            )
        )
        request.action_payload_json = {
            "asset_ids": [result.asset_id for result in results],
            "target_path": target_path,
            "mode": mode,
        }
    if request.action_type == "data_export":
        payload = request.action_payload_json or {}
        result_ids = payload.get("result_ids") or []
        target_path = payload.get("target_path") or "exports"
        mode = payload.get("mode") or "copy"
        results = data_access.export_results(session, user, result_ids, target_path, mode)
        request.action_payload_json = {
            "result_ids": [result.result_id for result in results],
            "target_path": target_path,
            "mode": mode,
        }
    if request.action_type == "vault_folder":
        payload = request.action_payload_json or {}
        asset_ids = payload.get("asset_ids") or []
        folder_name = payload.get("folder_name") or "Folder"
        folder = (
            session.query(models.AssetFolder)
            .filter(models.AssetFolder.name == folder_name)
            .first()
        )
        if not folder:
            folder = models.AssetFolder(name=folder_name, rule_json={"type": "manual"})
            session.add(folder)
            session.flush()
        assets = (
            session.query(models.FileAsset)
            .filter(models.FileAsset.owner_user_id == user.id)
            .filter(models.FileAsset.id.in_(asset_ids))
            .all()
        )
        for asset in assets:
            session.add(
                models.AssetTag(
                    asset_id=asset.id,
                    tag=folder_name,
                    source="assistant_folder",
                )
            )
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action="vault_folder",
                path=folder_name,
                method="POST",
            )
        )
    if request.action_type == "dev_run":
        payload = request.action_payload_json or {}
        command = payload.get("command")
        if not command:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing command")
        result = dev_copilot.run_command(command)
        dev_run = models.DevRun(
            user_id=user.id,
            approval_id=request.id,
            command=result.command,
            stdout=result.stdout,
            stderr=result.stderr,
            exit_code=result.exit_code,
            created_at=datetime.utcnow(),
        )
        session.add(dev_run)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action="dev_run",
                path=command,
                method="POST",
            )
        )
        request.action_payload_json = {
            "command": result.command,
            "exit_code": result.exit_code,
            "run_id": dev_run.id,
        }
        return ApprovalRequestRead.model_validate(request)
    if request.action_type == "devmode_apply_patch":
        payload = request.action_payload_json or {}
        try:
            safe_payload = SafeApplyRequest(**payload)
        except TypeError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid safe apply payload") from exc
        safe_result = devops.apply_patch_safe(safe_payload, session, user)
        request.action_payload_json = {
            **payload,
            "safe_apply": safe_result.model_dump(),
        }
        return ApprovalRequestRead.model_validate(request)
    if request.action_type == "backup_run":
        snapshot = backup_orchestrator.run_backup(session, user.id)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action="backup_run",
                path=snapshot.backup_id,
                method="POST",
            )
        )
        request.action_payload_json = {
            "backup_id": snapshot.backup_id,
            "path": snapshot.path,
        }
        return ApprovalRequestRead.model_validate(request)
    if request.action_type == "backup_restore":
        payload = request.action_payload_json or {}
        backup_id = payload.get("backup_id")
        if not backup_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing backup id")
        backup_orchestrator.restore_backup(session, user.id, backup_id)
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action="backup_restore",
                path=backup_id,
                method="POST",
            )
        )
        request.action_payload_json = {
            "backup_id": backup_id,
            "restored": True,
        }
        return ApprovalRequestRead.model_validate(request)
    if request.action_type == "self_update_deploy":
        payload = request.action_payload_json or {}
        release_id = payload.get("release_id")
        version = payload.get("version")
        release = session.get(models.Release, release_id) if release_id else None
        if not release:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Release not found")
        manager = self_update.SelfUpdateManager()
        release, attempt = manager.deploy(
            session,
            user_id=user.id,
            version=version or release.version,
            use_built_images_only=bool(payload.get("use_built_images_only")),
        )
        request.action_payload_json = {
            "release_id": release.id,
            "attempt_id": attempt.id,
            "status": attempt.status.value,
        }
        return ApprovalRequestRead.model_validate(request)
    if request.action_type == "self_update_rollback":
        payload = request.action_payload_json or {}
        release_id = payload.get("release_id")
        release = session.get(models.Release, release_id) if release_id else None
        if not release:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Release not found")
        manager = self_update.SelfUpdateManager()
        attempt = manager.rollback(session, release)
        request.action_payload_json = {
            "release_id": release.id,
            "attempt_id": attempt.id,
            "status": attempt.status.value,
        }
        return ApprovalRequestRead.model_validate(request)
    if request.action_type == "execute_trade":
        _require_action_intent(session, request, models.ActionIntentStatus.APPROVED)
        payload = request.action_payload_json or {}
        if not payload.get("explicit_command"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit command required for trade execution",
            )
        proposal_id = payload.get("proposal_id")
        order_payload = payload.get("order_payload") or {}
        proposal = session.get(models.TradeProposal, proposal_id) if proposal_id else None
        if not proposal or proposal.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trade proposal not found")
        config = (
            session.query(models.TradeConfig)
            .filter(models.TradeConfig.user_id == user.id)
            .first()
        )
        if config:
            if config.instrument_whitelist and proposal.instrument not in config.instrument_whitelist:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Instrument not whitelisted",
                )
            if proposal.size > config.max_position_size:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Position size exceeds limit",
                )
            if _trade_daily_loss(session, user.id) <= -abs(config.max_daily_loss):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Daily loss limit reached",
                )
            if _trade_count_today(session, user.id) >= config.max_trades_per_day:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Trade count limit reached",
                )
        broker = broker_tools.IBKRPaperClient()
        execution_result = broker.place_order(
            {
                **order_payload,
                "paper": payload.get("paper", True),
                "live_enabled": payload.get("live_enabled", False),
            }
        )
        now = datetime.utcnow()
        execution = models.TradeExecution(
            proposal_id=proposal.id,
            broker_account_id=None,
            status=execution_result.status,
            order_payload_json=order_payload,
            execution_payload_json=execution_result.payload,
            paper=payload.get("paper", True),
            placed_at=now,
            filled_at=now if execution_result.status == "filled" else None,
            realized_pnl=payload.get("realized_pnl"),
            created_at=now,
        )
        proposal.status = "executed"
        proposal.updated_at = now
        session.add(execution)
        session.add(proposal)
        create_hud_card(
            session,
            user.id,
            "trade_execution",
            {"proposal_id": proposal.id, "status": execution.status},
            priority=80,
        )
        event_bus.publish(
            "trade_update",
            {"proposal_id": proposal.id, "status": proposal.status},
        )
    if request.task_id and os.getenv("ATLAS_DISABLE_CELERY", "false").lower() != "true":
        from ..celery_app import celery_app

        celery_app.send_task("worker.execute_plan", args=[request.task_id])
    return ApprovalRequestRead.model_validate(request)


@router.post("/{approval_id}/reject", response_model=ApprovalRequestRead)
def reject_request(
    approval_id: int,
    payload: ApprovalDecision,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    if not user:
        if not device_token:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")
        ensure_device_scopes(device_token, "approvals:write")
        user = _resolve_device_user(session, device_token)
    if user.role != models.UserRole.OWNER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
    request = session.get(models.ApprovalRequest, approval_id)
    if not request or request.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    if request.status != models.ApprovalStatus.PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval is not pending")

    request.status = models.ApprovalStatus.REJECTED
    request.rejected_at = datetime.utcnow()
    session.add(request)
    if request.action_intent_id:
        governance.update_action_intent_status(session, request.action_intent_id, models.ActionIntentStatus.REJECTED)

    if request.task_id:
        task = session.get(models.Task, request.task_id)
        if task:
            task.report_md = (
                f"# Summary\nApproval rejected\n\n# Actions\n- {request.action_type}\n\n# Results\n"
                f"- Rejected by user\n\n# Recommendations\n{payload.reason or 'Revise and retry.'}"
            )
            session.add(task)
            run = (
                session.query(models.TaskRun)
                .filter(models.TaskRun.task_id == task.id)
                .order_by(models.TaskRun.id.desc())
                .first()
            )
            if run:
                run.status = models.TaskStatus.FAILED
                run.finished_at = datetime.utcnow()
                session.add(run)

    _log_audit(
        session,
        user.id,
        "approval_rejected",
        {"approval_id": request.id, "reason": payload.reason or "unspecified"},
        f"/approvals/{approval_id}/reject",
        "POST",
    )
    if request.action_type == "send_email":
        learning.record_preference_adjustment(
            session,
            user.id,
            what_changed="email_draft",
            before="draft",
            after="rejected",
        )
        user_model.record_signal(
            session,
            user.id,
            "rejected_draft",
            {"draft_id": request.action_payload_json.get("draft_id")},
        )
        learning.record_approval_feedback(session, user.id, "send_email", "rejected")
    if request.action_type in {"schedule_event", "update_event"}:
        learning.record_approval_feedback(session, user.id, request.action_type, "rejected")
    if request.action_type == "update_tone_profile":
        learning.record_approval_feedback(session, user.id, "update_tone_profile", "rejected")
    if request.action_type == "execute_trade":
        payload_data = request.action_payload_json or {}
        proposal_id = payload_data.get("proposal_id")
        proposal = session.get(models.TradeProposal, proposal_id) if proposal_id else None
        if proposal and proposal.user_id == user.id:
            proposal.status = "rejected"
            proposal.updated_at = datetime.utcnow()
            session.add(proposal)
    if request.action_type == "apply_user_model":
        payload_data = request.action_payload_json or {}
        proposal_id = payload_data.get("proposal_id")
        proposal = session.get(models.UserModelProposal, proposal_id) if proposal_id else None
        if proposal and proposal.user_id == user.id:
            proposal.status = models.UserModelProposalStatus.REJECTED
            proposal.updated_at = datetime.utcnow()
            session.add(proposal)
    return ApprovalRequestRead.model_validate(request)


def _record_meeting_preference(
    session: Session,
    user: models.User,
    request: models.ApprovalRequest,
) -> None:
    payload = request.action_payload_json or {}
    options = payload.get("options", [])
    if not options:
        return
    selected = payload.get("selected_option", 0)
    try:
        selected_index = int(selected)
    except (TypeError, ValueError):
        selected_index = 0
    if selected_index <= 0 or selected_index >= len(options):
        return
    record_preference_adjustment(
        session,
        user.id,
        what_changed="meeting_time_choice",
        before="option_1",
        after=f"option_{selected_index + 1}",
    )


def _require_action_intent(
    session: Session,
    request: models.ApprovalRequest,
    status: models.ActionIntentStatus,
) -> None:
    try:
        governance.require_action_intent_for_approval(session, request, status)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


def _ensure_action_intent_linked(session: Session, request: models.ApprovalRequest) -> None:
    if not request.action_intent_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Approval request missing action intent")
    intent = session.get(models.ActionIntent, request.action_intent_id)
    if not intent:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Action intent not found")


def _resolve_device_user(session: Session, device_token: models.DeviceToken) -> models.User:
    if not device_token.device or not device_token.device.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device is not assigned to a user")
    user = session.get(models.User, device_token.device.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device user not found")
    return user
