from __future__ import annotations

import json
import os
import re
import shutil
import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from . import autonomy_policy, embedding, models, governance
from . import google_oauth
from .gmail_client import GmailClient
from .google_calendar_client import GoogleCalendarClient
from .world import email_history as world_email_history
from .world import file_indexer as world_file_indexer
from .world import image_indexer as world_image_indexer
from .world import retrieval as world_retrieval
from .world import resolver as world_resolver

DOMAIN_REGISTRY: dict[str, set[str]] = {
    "calendar": {"create_event", "list_events"},
    "email": {"search", "open_thread", "draft_reply", "send"},
    "files": {"search", "open", "export", "summarize"},
    "trading": {"backtest", "optimize", "enable_real"},
    "world": {"query", "index"},
    "system": {"diagnostics", "status"},
    "tasks": {"create", "list", "complete"},
}

CONFIDENCE_THRESHOLD = 0.6

_REQUIRED_ARGS: dict[tuple[str, str], list[str]] = {
    ("calendar", "create_event"): ["title", "start", "end"],
    ("calendar", "list_events"): [],
    ("email", "search"): ["query"],
    ("email", "open_thread"): [],
    ("email", "draft_reply"): ["to", "body"],
    ("email", "send"): ["to", "body"],
    ("files", "search"): ["query"],
    ("files", "open"): ["path"],
    ("files", "export"): ["path", "target_dir"],
    ("files", "summarize"): ["path"],
    ("trading", "backtest"): ["symbol"],
    ("trading", "optimize"): ["symbol"],
    ("trading", "enable_real"): [],
    ("world", "query"): ["query"],
    ("world", "index"): [],
    ("system", "diagnostics"): [],
    ("system", "status"): [],
    ("tasks", "create"): ["name"],
    ("tasks", "list"): [],
    ("tasks", "complete"): ["task_id"],
}

_ACTION_TYPE_MAP: dict[tuple[str, str], str] = {
    ("calendar", "create_event"): "schedule_event",
    ("calendar", "list_events"): "open_calendar_event",
    ("email", "send"): "send_email",
    ("email", "draft_reply"): "email_draft",
    ("trading", "backtest"): "execute_trade",
    ("trading", "optimize"): "execute_trade",
    ("trading", "enable_real"): "enable_live_trading",
    ("files", "open"): "vault_action",
    ("files", "export"): "vault_action",
    ("files", "summarize"): "vault_action",
}

_SIDE_EFFECT_MAP: dict[tuple[str, str], str] = {
    ("calendar", "create_event"): "external",
    ("email", "send"): "external",
    ("trading", "backtest"): "money",
    ("trading", "optimize"): "money",
    ("trading", "enable_real"): "money",
    ("files", "export"): "external",
}


@dataclass
class IntentParseResult:
    payload: dict[str, Any] | None
    is_valid: bool
    invalid_json: bool = False


def build_structured_intent_prompt(text: str, context_bundle: dict[str, Any] | None = None) -> str:
    context_bundle = context_bundle or {}
    timing = context_bundle.get("conversation_timing") if isinstance(context_bundle, dict) else None
    session_context = context_bundle.get("session_context") if isinstance(context_bundle, dict) else None
    compact_context = {
        "recent_queries": (session_context or {}).get("recent_queries", [])[-3:] if isinstance(session_context, dict) else [],
        "pending_followup": bool((session_context or {}).get("pending_followup")) if isinstance(session_context, dict) else False,
        "conversation_timing": timing if isinstance(timing, dict) else {},
    }
    return (
        "Extract intent and return STRICT JSON only, no markdown, no prose.\n"
        "Schema:\n"
        "{\n"
        '  "intent": "string",\n'
        '  "confidence": 0.0,\n'
        '  "domain": "calendar|email|files|trading|world|system|tasks",\n'
        '  "action": "string",\n'
        '  "args": {},\n'
        '  "requires_followup": false\n'
        "}\n"
        "Set confidence low if unclear.\n"
        f"Context summary JSON: {json.dumps(compact_context, ensure_ascii=True)}\n"
        f"User request: {text}"
    )


def parse_structured_intent(raw: str | None) -> IntentParseResult:
    if not raw:
        return IntentParseResult(payload=None, is_valid=False, invalid_json=True)
    cleaned = raw.strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return IntentParseResult(payload=None, is_valid=False, invalid_json=True)
        try:
            payload = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError:
            return IntentParseResult(payload=None, is_valid=False, invalid_json=True)
    if not _validate_payload(payload):
        return IntentParseResult(payload=None, is_valid=False, invalid_json=False)
    return IntentParseResult(payload=payload, is_valid=True, invalid_json=False)


def _validate_payload(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    required = {"intent", "confidence", "domain", "action", "args", "requires_followup"}
    if not required.issubset(payload.keys()):
        return False
    if not isinstance(payload.get("intent"), str):
        return False
    if not isinstance(payload.get("confidence"), (int, float)):
        return False
    confidence = float(payload.get("confidence"))
    if confidence < 0.0 or confidence > 1.0:
        return False
    if not isinstance(payload.get("domain"), str) or not isinstance(payload.get("action"), str):
        return False
    if not isinstance(payload.get("args"), dict):
        return False
    if not isinstance(payload.get("requires_followup"), bool):
        return False
    domain = payload["domain"].strip().lower()
    action = payload["action"].strip().lower()
    if domain not in DOMAIN_REGISTRY:
        return False
    if action not in DOMAIN_REGISTRY[domain]:
        return False
    return True


def build_action_spec(intent_payload: dict[str, Any]) -> dict[str, Any]:
    domain = str(intent_payload["domain"]).strip().lower()
    action = str(intent_payload["action"]).strip().lower()
    args = dict(intent_payload.get("args") or {})
    return {
        "id": str(uuid4()),
        "domain": domain,
        "action": action,
        "args": args,
        "risk_tier": 0,
        "created_at": datetime.utcnow().isoformat() + "Z",
    }


def missing_required_args(spec: dict[str, Any]) -> list[str]:
    key = (str(spec.get("domain", "")).lower(), str(spec.get("action", "")).lower())
    required = _REQUIRED_ARGS.get(key, [])
    args = spec.get("args") or {}
    missing: list[str] = []
    for field in required:
        value = args.get(field)
        if value is None:
            missing.append(field)
            continue
        if isinstance(value, str) and not value.strip():
            missing.append(field)
            continue
        if isinstance(value, list) and not value:
            missing.append(field)
    return missing


def merge_followup_args(
    spec: dict[str, Any],
    user_text: str,
    structured_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    merged = dict(spec)
    merged_args = dict(spec.get("args") or {})
    if structured_payload:
        same_action = (
            structured_payload.get("domain", "").lower() == spec.get("domain", "").lower()
            and structured_payload.get("action", "").lower() == spec.get("action", "").lower()
        )
        if same_action:
            merged_args.update(structured_payload.get("args") or {})
    domain = str(spec.get("domain", "")).lower()
    action = str(spec.get("action", "")).lower()
    if domain == "email" and action in {"send", "draft_reply"}:
        emails = _extract_emails(user_text)
        if emails and not merged_args.get("to"):
            merged_args["to"] = emails
        subject_match = re.search(r"(?:subject|betreff)\s*[:=]\s*(.+)$", user_text, flags=re.IGNORECASE)
        if subject_match and not merged_args.get("subject"):
            merged_args["subject"] = subject_match.group(1).strip()
        if not merged_args.get("body"):
            body_match = re.search(r"(?:body|inhalt)\s*[:=]\s*(.+)$", user_text, flags=re.IGNORECASE)
            if body_match:
                merged_args["body"] = body_match.group(1).strip()
    if domain in {"files", "world"} and not merged_args.get("query"):
        merged_args["query"] = user_text.strip()
    merged["args"] = merged_args
    return merged


def enrich_action_spec(
    session: Session,
    user: models.User,
    action_spec: dict[str, Any],
    context_bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    context_bundle = context_bundle or {}
    merged = dict(action_spec)
    args = dict(merged.get("args") or {})
    session_context = (context_bundle.get("session_context") or {}) if isinstance(context_bundle, dict) else {}
    last_entities = (session_context.get("last_entities") or {}) if isinstance(session_context, dict) else {}
    last_action_spec = (session_context.get("last_action_spec") or {}) if isinstance(session_context, dict) else {}
    recent_emails = context_bundle.get("recent_emails_summary") or []
    world_summary = context_bundle.get("world_model_summary") or {}
    domain = str(merged.get("domain") or "").lower()
    action = str(merged.get("action") or "").lower()

    if domain == "email":
        email_entities = last_entities.get("emails") or {}
        if action in {"send", "draft_reply"}:
            if not args.get("to") and email_entities.get("to"):
                args["to"] = email_entities.get("to")
            if not args.get("subject") and email_entities.get("subject"):
                args["subject"] = email_entities.get("subject")
            if not args.get("body") and email_entities.get("body"):
                args["body"] = email_entities.get("body")
            if not args.get("to") and recent_emails:
                sender = recent_emails[0].get("from")
                if sender:
                    args["to"] = [sender]
            if isinstance(world_summary, dict):
                if not args.get("to") and world_summary.get("latest_email_from"):
                    args["to"] = [world_summary.get("latest_email_from")]
                if not args.get("subject") and world_summary.get("latest_email_subject"):
                    args["subject"] = f"Re: {world_summary.get('latest_email_subject')}"
            if action == "send" and not args.get("draft_id") and email_entities.get("draft_id"):
                args["draft_id"] = email_entities.get("draft_id")
        if action == "search" and not args.get("query"):
            args["query"] = str(context_bundle.get("current_message") or "").strip()

    if domain == "files" and action in {"open", "summarize"}:
        token = str(args.get("path") or args.get("query") or "").strip()
        if token:
            ranked = _rank_file_candidates(session, user.id, token, context_bundle)
            if ranked:
                args["path"] = ranked[0]["path"]
                args["asset_id"] = ranked[0]["asset_id"]
                args["candidates"] = ranked[:3]

    if domain == "trading":
        trading_status = context_bundle.get("trading_status") or {}
        trading_guidance = context_bundle.get("trading_guidance") or {}
        if "trade_config_id" not in args and trading_status.get("trade_config_id") is not None:
            args["trade_config_id"] = trading_status.get("trade_config_id")
        if "trading_mode" not in args and trading_status.get("mode"):
            args["trading_mode"] = trading_status.get("mode")
        trading_entities = last_entities.get("trading") or {}
        if "strategy_id" not in args and trading_entities.get("strategy_id") is not None:
            args["strategy_id"] = trading_entities.get("strategy_id")
        if "strategy_id" not in args:
            last_domain = str(last_action_spec.get("domain") or "").lower()
            last_args = last_action_spec.get("args") or {}
            if last_domain == "trading" and last_args.get("strategy_id") is not None:
                args["strategy_id"] = last_args.get("strategy_id")
        if action == "optimize" and "symbol" not in args and trading_entities.get("symbol"):
            args["symbol"] = trading_entities.get("symbol")
        if "risk_level" not in args and isinstance(trading_guidance, dict) and trading_guidance.get("risk_level"):
            args["risk_level"] = trading_guidance.get("risk_level")
        if "prefer_conservative" not in args and isinstance(trading_guidance, dict):
            args["prefer_conservative"] = bool(trading_guidance.get("prefer_conservative"))

    merged["args"] = args
    return merged


def _extract_emails(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text or "")


class RiskEngine:
    def evaluate(self, session: Session, action_spec: dict[str, Any]) -> dict[str, Any]:
        domain = str(action_spec.get("domain") or "general").lower()
        action = str(action_spec.get("action") or "").lower()
        if domain == "email" and action == "draft_reply":
            return {"tier": 0, "reason": "draft creation is low risk"}
        if domain == "trading" and action == "enable_real":
            return {"tier": 3, "reason": "live trading enable is blocked by policy"}
        if domain == "trading" and action in {"backtest", "optimize"}:
            return {"tier": 1, "reason": "paper analysis action"}
        if domain == "files" and action == "export":
            args = action_spec.get("args") or {}
            target_dir = str(args.get("target_dir") or "").strip()
            source_path = str(args.get("path") or "").strip()
            overwrite = bool(args.get("overwrite"))
            if overwrite or _is_sensitive_path(target_dir) or _is_sensitive_path(source_path):
                return {"tier": 2, "reason": "file export overwrite or sensitive path requires approval"}

        action_type = _ACTION_TYPE_MAP.get((domain, action), "assistant_command")
        side_effect = _SIDE_EFFECT_MAP.get((domain, action), "none")
        policy = autonomy_policy.load_policy(session, device_id=None)
        decision = autonomy_policy.evaluate_step(
            {"domain": domain, "action_type": action_type, "side_effect": side_effect},
            policy,
        )
        level = int(decision.get("level", 0))
        requires_approval = bool(decision.get("requires_approval"))
        if level <= 0:
            return {"tier": 3, "reason": "autonomy level disables execution"}
        if requires_approval:
            return {"tier": 2, "reason": str(decision.get("reason") or "approval required")}
        if level == 1:
            return {"tier": 1, "reason": "suggest-only tier executed with notification"}
        return {"tier": 0, "reason": "low-risk execution allowed"}


def action_type_for(spec: dict[str, Any]) -> str:
    return _ACTION_TYPE_MAP.get(
        (str(spec.get("domain", "")).lower(), str(spec.get("action", "")).lower()),
        "assistant_command",
    )


def execute_action_spec(session: Session, user: models.User, action_spec: dict[str, Any]) -> dict[str, Any]:
    domain = str(action_spec.get("domain") or "").lower()
    action = str(action_spec.get("action") or "").lower()
    args = action_spec.get("args") or {}

    if domain == "calendar" and action == "list_events":
        calendar = _calendar_client_for_user(session, user)
        if not calendar:
            return {"status": "unavailable", "result": {"detail": "calendar connector not configured"}}
        now = datetime.utcnow()
        time_from = str(
            args.get("time_from")
            or args.get("from")
            or now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat() + "Z"
        )
        time_to = str(
            args.get("time_to")
            or args.get("to")
            or now.replace(hour=23, minute=59, second=59, microsecond=0).isoformat() + "Z"
        )
        events = calendar.list(time_from, time_to)
        return {
            "status": "ok",
            "result": {
                "count": len(events),
                "events": [event.__dict__ for event in events[:20]],
                "time_from": time_from,
                "time_to": time_to,
            },
        }
    if domain == "calendar" and action == "create_event":
        calendar = _calendar_client_for_user(session, user)
        if not calendar:
            return {"status": "unavailable", "result": {"detail": "calendar connector not configured"}}
        title = str(args.get("title") or "").strip()
        start = str(args.get("start") or "").strip()
        end = str(args.get("end") or "").strip()
        if not title or not start or not end:
            return {"status": "invalid", "result": {"detail": "title/start/end required"}}
        location = str(args.get("location") or "").strip() or None
        attendees_raw = args.get("attendees")
        attendees = [str(item).strip() for item in attendees_raw] if isinstance(attendees_raw, list) else []
        event = calendar.create_event(title, start, end, location, attendees)
        return {"status": "ok", "result": event.__dict__}

    if domain == "world" and action == "query":
        query_text = str(args.get("query") or "").strip()
        result = world_resolver.resolve_query(session, user, query_text or "status", limit=5)
        return {"status": "ok", "result": result}
    if domain == "world" and action == "index":
        index_type = str(args.get("index_type") or "files").strip().lower()
        if index_type == "files":
            roots = args.get("roots") if isinstance(args.get("roots"), list) else []
            if not roots:
                return {"status": "invalid", "result": {"detail": "roots required for file indexing"}}
            stats = world_file_indexer.index_files(
                session,
                user,
                [str(root) for root in roots],
                enable_ocr=bool(args.get("enable_ocr", False)),
            )
            return {
                "status": "ok",
                "result": {
                    "index_type": "files",
                    "scanned": stats.scanned,
                    "indexed_new": stats.indexed_new,
                    "reindexed": stats.reindexed,
                    "skipped": stats.skipped,
                    "errors": stats.errors,
                },
            }
        if index_type == "images":
            roots = args.get("roots") if isinstance(args.get("roots"), list) else []
            if not roots:
                return {"status": "invalid", "result": {"detail": "roots required for image indexing"}}
            stats = world_image_indexer.index_images(session, user, [str(root) for root in roots])
            return {
                "status": "ok",
                "result": {
                    "index_type": "images",
                    "scanned": stats.scanned,
                    "indexed_new": stats.indexed_new,
                    "faces_assigned": stats.face_assigned,
                },
            }
        if index_type == "email":
            max_messages = int(args.get("max_messages") or 200)
            stats = world_email_history.index_email_history(session, user, limit=max(1, min(max_messages, 2000)))
            return {
                "status": "ok",
                "result": {
                    "index_type": "email",
                    "fetched": stats.fetched,
                    "inserted": stats.inserted,
                    "skipped": stats.skipped,
                },
            }
        return {"status": "invalid", "result": {"detail": f"unsupported index_type: {index_type}"}}

    if domain == "email" and action == "search":
        query_text = str(args.get("query") or "").strip()
        resolved = world_resolver.resolve_query(session, user, query_text or "", limit=8)
        hits = [hit for hit in resolved.get("hits", []) if hit.get("type") == "email"][:5]
        return {
            "status": "ok",
            "result": {"answer": resolved.get("answer"), "hits": hits, "needs_disambiguation": resolved.get("needs_disambiguation")},
        }
    if domain == "email" and action == "open_thread":
        thread_id = str(args.get("thread_id") or "").strip()
        message_id = str(args.get("message_id") or "").strip()
        row = None
        if message_id:
            row = (
                session.query(models.EmailHistory)
                .filter(models.EmailHistory.user_id == user.id, models.EmailHistory.message_id == message_id)
                .first()
            )
        if not row and thread_id:
            row = (
                session.query(models.EmailHistory)
                .filter(models.EmailHistory.user_id == user.id, models.EmailHistory.thread_id == thread_id)
                .order_by(models.EmailHistory.created_at.desc())
                .first()
            )
        if not row:
            return {"status": "not_found", "result": {"thread_id": thread_id, "message_id": message_id}}
        resolved_thread = row.thread_id or thread_id
        return {
            "status": "ok",
            "result": {
                "thread_id": resolved_thread,
                "message_id": row.message_id,
                "thread_link": f"https://mail.google.com/mail/u/0/#inbox/{resolved_thread}",
                "summary": row.summary or row.snippet,
            },
        }
    if domain == "email" and action == "draft_reply":
        to_value = args.get("to")
        if isinstance(to_value, str):
            to = [to_value.strip()] if to_value.strip() else []
        elif isinstance(to_value, list):
            to = [str(item).strip() for item in to_value if str(item).strip()]
        else:
            to = []
        subject = str(args.get("subject") or "Re:").strip()
        body = str(args.get("body") or "").strip()
        if not to or not body:
            return {"status": "invalid", "result": {"detail": "to and body required"}}
        tool = _gmail_client_for_user(session, user)
        if not tool:
            return {"status": "unavailable", "result": {"detail": "email connector not configured"}}
        draft = tool.create_draft(to, subject, body)
        task = models.Task(
            name="email_draft",
            description="Email draft created from action engine",
            goal_type="assistant_command",
            goal_payload={"subject": subject},
            confirmed=False,
        )
        session.add(task)
        session.flush()
        session.add(models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS))
        confirmation_hash = hashlib.sha256(uuid4().hex.encode("utf-8")).hexdigest()
        draft_record = models.EmailDraft(
            user_id=user.id,
            provider="google",
            external_id=draft.id,
            to=to,
            subject=subject[:255],
            task_id=task.id,
            status="draft",
            confirmation_hash=confirmation_hash,
        )
        session.add(draft_record)
        session.flush()
        return {
            "status": "ok",
            "result": {
                "draft_id": draft.id,
                "draft_record_id": draft_record.id,
                "to": to,
                "subject": subject,
            },
        }
    if domain == "email" and action == "send":
        tool = _gmail_client_for_user(session, user)
        if not tool:
            return {"status": "unavailable", "result": {"detail": "email connector not configured"}}
        draft_record = None
        draft_external_id = str(args.get("draft_id") or "").strip()
        if args.get("draft_record_id") is not None:
            try:
                draft_record_id = int(args.get("draft_record_id"))
            except (TypeError, ValueError):
                return {"status": "invalid", "result": {"detail": "draft_record_id must be int"}}
            draft_record = session.get(models.EmailDraft, draft_record_id)
            if not draft_record or draft_record.user_id != user.id:
                return {"status": "not_found", "result": {"draft_record_id": draft_record_id}}
            draft_external_id = draft_record.external_id
        elif draft_external_id:
            draft_record = (
                session.query(models.EmailDraft)
                .filter(models.EmailDraft.user_id == user.id, models.EmailDraft.external_id == draft_external_id)
                .order_by(models.EmailDraft.created_at.desc())
                .first()
            )
        if not draft_external_id:
            return {"status": "invalid", "result": {"detail": "draft_id or draft_record_id required"}}
        try:
            governance.require_approved_action_intent(
                session,
                user.id,
                "send_email",
                {"draft_id": draft_external_id, "provider": "google"},
            )
        except PermissionError:
            return {"status": "pending_approval", "result": {"detail": "approved action intent required"}}

        tool.send_draft(draft_external_id)
        if draft_record:
            draft_record.status = "sent"
            session.add(draft_record)
            task = session.get(models.Task, draft_record.task_id)
            if task:
                task.report_md = "# Summary\nDraft sent\n\n# Results\n- Email sent via action engine"
                session.add(task)
        return {"status": "ok", "result": {"draft_id": draft_external_id, "sent": True}}

    if domain == "files" and action == "search":
        query_text = str(args.get("query") or "").strip()
        resolved = world_resolver.resolve_query(session, user, query_text or "", limit=8)
        hits = [hit for hit in resolved.get("hits", []) if hit.get("type") == "file"][:5]
        return {
            "status": "ok",
            "result": {"answer": resolved.get("answer"), "hits": hits, "needs_disambiguation": resolved.get("needs_disambiguation")},
        }
    if domain == "files" and action in {"open", "summarize"}:
        path = str(args.get("path") or "").strip()
        asset = (
            session.query(models.FileAsset)
            .filter(
                models.FileAsset.owner_user_id == user.id,
                models.FileAsset.original_path.ilike(f"%{path}%"),
            )
            .order_by(models.FileAsset.created_at.desc())
            .first()
        )
        if not asset:
            return {"status": "not_found", "result": {"path": path}}
        if action == "open":
            return {
                "status": "ok",
                "result": {
                    "asset_id": asset.id,
                    "path": os.path.abspath(asset.original_path),
                    "ui_action": "open_file",
                },
            }
        summary = (
            session.query(models.AssetSummary)
            .filter(models.AssetSummary.asset_id == asset.id)
            .order_by(models.AssetSummary.created_at.desc())
            .first()
        )
        return {"status": "ok", "result": {"asset_id": asset.id, "summary": summary.summary if summary else None}}
    if domain == "files" and action == "export":
        source_path = str(args.get("path") or "").strip()
        target_dir = str(args.get("target_dir") or "").strip()
        overwrite = bool(args.get("overwrite"))
        if not source_path or not target_dir:
            return {"status": "invalid", "result": {"detail": "path and target_dir required"}}
        asset = (
            session.query(models.FileAsset)
            .filter(
                models.FileAsset.owner_user_id == user.id,
                models.FileAsset.original_path.ilike(f"%{source_path}%"),
            )
            .order_by(models.FileAsset.created_at.desc())
            .first()
        )
        if not asset:
            return {"status": "not_found", "result": {"path": source_path}}
        src = Path(asset.original_path).expanduser().resolve()
        dst_dir = Path(target_dir).expanduser().resolve()
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst = dst_dir / src.name
        if dst.exists() and not overwrite:
            return {"status": "exists", "result": {"target_path": str(dst), "requires_overwrite": True}}
        shutil.copy2(src, dst)
        return {
            "status": "ok",
            "result": {
                "asset_id": asset.id,
                "source_path": str(src),
                "target_path": str(dst),
                "ui_action": "show_export_result",
            },
        }

    if domain == "system" and action == "status":
        pending = (
            session.query(models.TaskRun)
            .filter(models.TaskRun.status == models.TaskStatus.PENDING)
            .count()
        )
        approvals = (
            session.query(models.ApprovalRequest)
            .filter(models.ApprovalRequest.user_id == user.id, models.ApprovalRequest.status == models.ApprovalStatus.PENDING)
            .count()
        )
        return {"status": "ok", "result": {"pending_tasks": pending, "pending_approvals": approvals}}
    if domain == "system" and action == "diagnostics":
        return {"status": "ok", "result": {"db": "ok", "event_bus": "ok"}}

    if domain == "tasks" and action == "create":
        name = str(args.get("name") or args.get("title") or args.get("summary") or "").strip()
        if not name:
            return {"status": "invalid", "result": {"detail": "name required"}}
        description = str(args.get("description") or "").strip() or None
        task = models.Task(
            name=name[:255],
            description=description,
            goal_type="assistant_command",
            goal_payload={"source": "intent_action_engine"},
            confirmed=True,
        )
        session.add(task)
        session.flush()
        return {"status": "ok", "result": {"task_id": task.id, "name": task.name}}
    if domain == "tasks" and action == "list":
        limit = int(args.get("limit") or 5)
        limit = max(1, min(limit, 20))
        rows = session.query(models.Task).order_by(models.Task.created_at.desc()).limit(limit).all()
        items = [
            {
                "id": task.id,
                "name": task.name,
                "description": task.description,
                "created_at": task.created_at.isoformat() if task.created_at else None,
            }
            for task in rows
        ]
        return {"status": "ok", "result": {"items": items, "count": len(items)}}
    if domain == "tasks" and action == "complete":
        task_id = args.get("task_id")
        if task_id is None:
            return {"status": "invalid", "result": {"detail": "task_id required"}}
        try:
            task_id_int = int(task_id)
        except (TypeError, ValueError):
            return {"status": "invalid", "result": {"detail": "task_id must be int"}}
        task = session.get(models.Task, task_id_int)
        if not task:
            return {"status": "not_found", "result": {"task_id": task_id_int}}
        run = models.TaskRun(
            task_id=task.id,
            status=models.TaskStatus.SUCCESS,
            started_at=datetime.utcnow(),
            finished_at=datetime.utcnow(),
        )
        session.add(run)
        session.flush()
        return {"status": "ok", "result": {"task_id": task.id, "run_id": run.id, "status": "completed"}}

    if domain == "trading" and action in {"backtest", "optimize"}:
        return {"status": "queued", "result": {"mode": action, "args": args}}
    if domain == "trading" and action == "enable_real":
        return {"status": "blocked", "result": {"reason": "blocked by risk tier 3"}}

    return {"status": "noop", "result": {"domain": domain, "action": action}}


def _rank_file_candidates(
    session: Session,
    user_id: int,
    token: str,
    context_bundle: dict[str, Any],
) -> list[dict[str, Any]]:
    basename = token.split("\\")[-1].split("/")[-1]
    rows = (
        session.query(models.FileAsset, models.FileEmbedding)
        .outerjoin(models.FileEmbedding, models.FileEmbedding.asset_id == models.FileAsset.id)
        .filter(
            models.FileAsset.owner_user_id == user_id,
            (
                models.FileAsset.original_path.ilike(f"%{basename}%")
                | models.FileAsset.original_path.ilike(f"%{token}%")
            ),
        )
        .limit(25)
        .all()
    )
    if not rows:
        return []
    hint = str(context_bundle.get("current_message") or token)
    query_vec = embedding.embed_text(hint)
    scored: list[tuple[float, int, str]] = []
    for asset, emb in rows:
        score = 0.0
        if emb and emb.embedding_vector:
            score = embedding.similarity(query_vec, emb.embedding_vector or [])
        if asset.original_path.lower().endswith(basename.lower()):
            score += 0.1
        scored.append((score, asset.id, asset.original_path))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [{"asset_id": asset_id, "path": path, "score": score} for score, asset_id, path in scored]


def _calendar_client_for_user(session: Session, user: models.User) -> GoogleCalendarClient | None:
    account = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .first()
    )
    if not account:
        return None
    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
    try:
        access_token = google_oauth.ensure_google_access_token(session, account, client_id, client_secret)
    except Exception:
        return None
    if not access_token:
        return None
    return GoogleCalendarClient(access_token)


def _gmail_client_for_user(session: Session, user: models.User) -> GmailClient | None:
    account = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .order_by(models.OAuthAccount.created_at.desc(), models.OAuthAccount.id.desc())
        .first()
    )
    if not account:
        return None
    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
    try:
        access_token = google_oauth.ensure_google_access_token(session, account, client_id, client_secret)
    except Exception:
        return None
    if not access_token:
        return None
    return GmailClient(access_token)


def _is_sensitive_path(path: str) -> bool:
    lowered = (path or "").lower()
    sensitive_markers = [
        "\\windows\\",
        "\\system32\\",
        "/etc/",
        "/root/",
        "/var/lib/",
        "/proc/",
    ]
    return any(marker in lowered for marker in sensitive_markers)
