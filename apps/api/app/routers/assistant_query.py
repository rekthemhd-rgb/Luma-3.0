from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from libs.core import folder_rules, governance, knowledge_vault, language, models
from libs.core.calendar_tools import CalendarTool
from libs.core.crypto import decrypt
from libs.core.email_tools import EmailTool
from libs.core.gmail_client import GmailClient
from libs.core.google_calendar_client import GoogleCalendarClient
from libs.core.schemas import AssistantCard, AssistantQueryRequest, AssistantResponse

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/assistant", tags=["assistant"])


@dataclass
class _SearchAction:
    kind: str
    query: str | None
    count: int | None = None
    folder_name: str | None = None
    source_folder: str | None = None


@router.post("/query", response_model=AssistantResponse)
def assistant_query(
    payload: AssistantQueryRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    response_language = _resolve_language(payload.text)
    action = _parse_action(payload.text)
    if action and action.kind == "create_folder":
        rule_json = _build_rule_from_folder_name(action.folder_name or "")
        folder = models.AssetFolder(name=action.folder_name or "Folder", rule_json=rule_json)
        session.add(folder)
        session.flush()
        card = AssistantCard(
            card_type="folder_rule_created",
            payload={"folder_id": folder.id, "name": folder.name, "rule_json": rule_json},
            priority=90,
        )
        response_text = _localized_text("folder_created", response_language).format(name=folder.name)
        return AssistantResponse(text=response_text, cards=[card], language=response_language)
    if action and action.kind == "suggest_from_folder":
        suggestions, folder_name = _suggest_rules_from_folder(session, user, action.source_folder or "")
        if not suggestions:
            response_text = _localized_text("folder_not_found", response_language).format(name=folder_name)
            return AssistantResponse(text=response_text, cards=[], language=response_language)
        card = AssistantCard(
            card_type="folder_rule_suggestions",
            payload={"folder": folder_name, "suggestions": suggestions},
            priority=85,
        )
        response_text = _localized_text("folder_sorted", response_language).format(name=folder_name)
        return AssistantResponse(text=response_text, cards=[card], language=response_language)
    query_text = action.query if action and action.query else payload.text
    if action and not action.query:
        response_text = _localized_text("missing_query", response_language)
        return AssistantResponse(text=response_text, cards=[], language=response_language)

    limit = max(1, min(25, payload.limit))
    search_results = _run_unified_search(session, user, query_text, limit=limit)
    best_match = _select_best_match(search_results)
    suggested_filters = [group["type"] for group in search_results if group["results"]]
    cards = [
        AssistantCard(
            card_type="search_results",
            payload={"query": query_text, "groups": search_results},
            priority=80,
        ),
        AssistantCard(
            card_type="best_match",
            payload=best_match or {},
            priority=90,
        ),
        AssistantCard(
            card_type="suggested_filters",
            payload={"filters": suggested_filters},
            priority=70,
        ),
    ]
    if action:
        approval = _create_action_approval(session, user, action, search_results)
        if approval:
            cards.append(
                AssistantCard(
                    card_type="approval_request",
                    payload={"approval_id": approval.id, "summary": approval.summary_md},
                    priority=95,
                )
            )
    response_text = _localized_text("search_done", response_language).format(query=query_text)
    return AssistantResponse(text=response_text, cards=cards, language=response_language)


def _run_unified_search(
    session: Session,
    user: models.User,
    query: str,
    limit: int,
) -> list[dict]:
    email_tool = _get_email_tool(session, user)
    calendar_tool = _get_calendar_tool(session, user)
    grouped = [
        {"type": "documents", "results": _search_documents(session, user.id, query, limit)},
        {"type": "images", "results": _search_images(session, user.id, query, limit)},
        {"type": "videos", "results": _search_videos(session, user.id, query, limit)},
        {"type": "emails", "results": _search_emails(email_tool, query, limit)},
        {"type": "calendar", "results": _search_calendar(calendar_tool, query, limit)},
        {"type": "tasks", "results": _search_tasks(session, query, limit)},
        {"type": "memory", "results": _search_memory(session, query, limit)},
    ]
    return grouped


def _search_documents(
    session: Session,
    user_id: int,
    query: str,
    limit: int,
) -> list[dict]:
    dialect = session.get_bind().dialect.name
    query_lower = query.lower()
    base_query = (
        session.query(models.AssetText, models.FileAsset)
        .join(models.FileAsset, models.FileAsset.id == models.AssetText.asset_id)
        .filter(models.FileAsset.owner_user_id == user_id)
        .filter(~models.FileAsset.mime.ilike("image/%"))
        .filter(~models.FileAsset.mime.ilike("video/%"))
    )
    if dialect == "postgresql":
        base_query = base_query.filter(
            or_(
                models.AssetText.search_vector.match(query),
                func.lower(models.AssetText.text).contains(query_lower),
            )
        )
    else:
        base_query = base_query.filter(func.lower(models.AssetText.text).contains(query_lower))
    rows = base_query.limit(limit).all()
    results = []
    for asset_text, asset in rows:
        score = _score_text_match(query, asset_text.text)
        score += _recency_boost(asset.created_at)
        results.append(
            {
                "id": asset.id,
                "asset_id": asset.id,
                "title": asset.original_path,
                "snippet": asset_text.text[:240],
                "score": round(score, 3),
                "created_at": asset.created_at.isoformat(),
            }
        )
    return _sort_results(results)


def _search_images(
    session: Session,
    user_id: int,
    query: str,
    limit: int,
) -> list[dict]:
    label = _extract_person_label(query)
    if label:
        matches = (
            session.query(models.FaceInstance.asset_id, models.FileAsset)
            .join(models.PersonLabel, models.FaceInstance.person_label_id == models.PersonLabel.id)
            .join(models.FileAsset, models.FileAsset.id == models.FaceInstance.asset_id)
            .filter(models.PersonLabel.user_id == user_id)
            .filter(func.lower(models.PersonLabel.display_name) == label.lower())
            .limit(limit)
            .all()
        )
        return [
            {
                "id": asset.id,
                "asset_id": asset.id,
                "title": asset.original_path,
                "snippet": f"label:{label}",
                "score": 0.95,
                "created_at": asset.created_at.isoformat(),
            }
            for _, asset in matches
        ]
    try:
        embedding = knowledge_vault.query_image_embedding(query)
    except Exception:
        embedding = None
    if not embedding:
        return []
    asset_rows = (
        session.query(models.FileAsset.id, models.FileAsset, models.ImageEmbedding.embedding_vector)
        .join(models.ImageEmbedding, models.ImageEmbedding.asset_id == models.FileAsset.id)
        .filter(models.FileAsset.owner_user_id == user_id)
        .filter(models.FileAsset.mime.ilike("image/%"))
        .all()
    )
    scored = []
    for _, asset, vector in asset_rows:
        similarity = knowledge_vault.embedding_similarity(embedding, vector or [])
        score = similarity + _recency_boost(asset.created_at)
        scored.append(
            {
                "id": asset.id,
                "asset_id": asset.id,
                "title": asset.original_path,
                "snippet": "image match",
                "score": round(score, 3),
                "created_at": asset.created_at.isoformat(),
            }
        )
    return _sort_results(scored)[:limit]


def _search_videos(
    session: Session,
    user_id: int,
    query: str,
    limit: int,
) -> list[dict]:
    results: dict[int, dict] = {}
    query_lower = query.lower()
    transcripts = (
        session.query(models.VideoTranscript, models.FileAsset)
        .join(models.FileAsset, models.FileAsset.id == models.VideoTranscript.asset_id)
        .filter(models.FileAsset.owner_user_id == user_id)
        .filter(models.FileAsset.mime.ilike("video/%"))
        .all()
    )
    for transcript, asset in transcripts:
        snippet = None
        hits = 0
        for segment in transcript.segments_json or []:
            text = segment.get("text", "")
            if query_lower in text.lower():
                hits += 1
                if not snippet:
                    snippet = text
        if hits:
            score = min(1.0, hits * 0.2) + _recency_boost(asset.created_at)
            results[asset.id] = {
                "id": asset.id,
                "asset_id": asset.id,
                "title": asset.original_path,
                "snippet": (snippet or "video transcript match")[:240],
                "score": round(score, 3),
                "created_at": asset.created_at.isoformat(),
            }
    embedding = knowledge_vault.query_image_embedding(query)
    if embedding:
        keyframes = (
            session.query(models.VideoKeyframe, models.FileAsset)
            .join(models.FileAsset, models.FileAsset.id == models.VideoKeyframe.asset_id)
            .filter(models.FileAsset.owner_user_id == user_id)
            .filter(models.FileAsset.mime.ilike("video/%"))
            .all()
        )
        for keyframe, asset in keyframes:
            similarity = knowledge_vault.embedding_similarity(embedding, keyframe.embedding_vector or [])
            if similarity <= 0:
                continue
            existing = results.get(asset.id)
            score = similarity + _recency_boost(asset.created_at)
            payload = existing or {
                "id": asset.id,
                "asset_id": asset.id,
                "title": asset.original_path,
                "snippet": "video keyframe match",
                "score": 0.0,
                "created_at": asset.created_at.isoformat(),
            }
            payload["score"] = round(max(payload["score"], score), 3)
            results[asset.id] = payload
    return _sort_results(list(results.values()))[:limit]


def _search_emails(tool: EmailTool | None, query: str, limit: int) -> list[dict]:
    if not tool:
        return []
    messages = tool.search(query)
    results = []
    for message in messages[:limit]:
        score = _score_text_match(query, f"{message.subject} {message.snippet}")
        results.append(
            {
                "id": message.id,
                "thread_id": message.thread_id,
                "title": message.subject,
                "snippet": message.snippet,
                "score": round(score, 3),
                "from": message.from_email,
                "received_at": message.received_at,
            }
        )
    return _sort_results(results)


def _search_calendar(tool: CalendarTool | None, query: str, limit: int) -> list[dict]:
    if not tool:
        return []
    now = datetime.utcnow()
    time_from = (now - timedelta(days=30)).isoformat() + "Z"
    time_to = (now + timedelta(days=90)).isoformat() + "Z"
    events = tool.list(time_from, time_to)
    query_lower = query.lower()
    results = []
    for event in events:
        haystack = f"{event.title} {event.location or ''} {' '.join(event.attendees or [])}".lower()
        if query_lower not in haystack:
            continue
        score = _score_text_match(query, haystack)
        results.append(
            {
                "id": event.id,
                "title": event.title,
                "snippet": event.location or "",
                "score": round(score, 3),
                "start": event.start,
                "end": event.end,
            }
        )
    return _sort_results(results)[:limit]


def _search_tasks(session: Session, query: str, limit: int) -> list[dict]:
    query_lower = query.lower()
    rows = (
        session.query(models.Task)
        .filter(
            func.lower(models.Task.name).contains(query_lower)
            | func.lower(func.coalesce(models.Task.description, "")).contains(query_lower)
        )
        .limit(limit)
        .all()
    )
    results = []
    for task in rows:
        score = _score_text_match(query, f"{task.name} {task.description or ''}")
        score += _recency_boost(task.created_at)
        results.append(
            {
                "id": task.id,
                "title": task.name,
                "snippet": task.description or "",
                "score": round(score, 3),
                "created_at": task.created_at.isoformat(),
            }
        )
    return _sort_results(results)


def _search_memory(session: Session, query: str, limit: int) -> list[dict]:
    query_lower = query.lower()
    rows = (
        session.query(models.MemoryItem)
        .filter(
            func.lower(models.MemoryItem.content).contains(query_lower)
            | func.lower(func.coalesce(models.MemoryItem.source, "")).contains(query_lower)
        )
        .limit(limit)
        .all()
    )
    results = []
    for item in rows:
        score = _score_text_match(query, f"{item.content} {item.source or ''}")
        score += _recency_boost(item.created_at)
        results.append(
            {
                "id": item.id,
                "title": item.source or "memory",
                "snippet": item.content[:240],
                "score": round(score, 3),
                "created_at": item.created_at.isoformat(),
            }
        )
    return _sort_results(results)


def _select_best_match(groups: list[dict]) -> dict | None:
    all_results = []
    for group in groups:
        for result in group["results"]:
            payload = dict(result)
            payload["type"] = group["type"]
            all_results.append(payload)
    if not all_results:
        return None
    return sorted(all_results, key=lambda item: item.get("score", 0), reverse=True)[0]


def _create_action_approval(
    session: Session,
    user: models.User,
    action: _SearchAction,
    groups: list[dict],
) -> models.ApprovalRequest | None:
    asset_ids = _collect_asset_ids(groups, action.count)
    if not asset_ids:
        return None
    if action.kind == "export":
        payload = {
            "asset_ids": asset_ids,
            "target_path": "exports",
            "mode": "copy",
        }
        summary = f"Export {len(asset_ids)} assets to exports folder."
        approval_type = "vault_export"
    else:
        payload = {
            "asset_ids": asset_ids,
            "folder_name": action.folder_name,
        }
        summary = f"Apply folder '{action.folder_name}' to {len(asset_ids)} assets."
        approval_type = "vault_folder"
    approval = governance.request_action_intent(
        session,
        user.id,
        approval_type,
        payload,
        summary_md=summary,
    )
    return approval


def _collect_asset_ids(groups: list[dict], limit: int | None) -> list[int]:
    candidates = []
    for group in groups:
        if group["type"] not in {"documents", "images", "videos"}:
            continue
        candidates.extend(group["results"])
    sorted_candidates = sorted(candidates, key=lambda item: item.get("score", 0), reverse=True)
    if limit:
        sorted_candidates = sorted_candidates[:limit]
    asset_ids = [item.get("asset_id") for item in sorted_candidates if item.get("asset_id")]
    return list(dict.fromkeys(asset_ids))


def _parse_action(text: str) -> _SearchAction | None:
    sort_match = re.search(
        r"sortiere alles aus dem ordner\s+(?P<folder>[^,.;]+?)\s+nach\s+kunden/projekten",
        text,
        re.IGNORECASE,
    )
    if sort_match:
        return _SearchAction(kind="suggest_from_folder", query=None, source_folder=sort_match.group("folder").strip())
    create_match = re.search(
        r"lege einen ordner\s+['\"]?(?P<folder>[^'\"]+)['\"]?\s+an und pack alles relevante rein",
        text,
        re.IGNORECASE,
    )
    if create_match:
        return _SearchAction(kind="create_folder", query=None, folder_name=create_match.group("folder").strip())
    export_match = re.search(
        r"exportiere die\s+(?P<count>\d+)\s+besten treffer(?:\s+f(?:u|ue|ü|Ã¼)r\s+(?P<query>.+))?$",
        text,
        re.IGNORECASE,
    )
    if export_match:
        query = export_match.group("query")
        return _SearchAction(kind="export", query=query, count=int(export_match.group("count")))
    folder_match = re.search(
        r"pack das in ordner\s+(?P<folder>[^,.;]+?)(?:\s+f(?:u|ue|ü|Ã¼)r\s+(?P<query>.+))?$",
        text,
        re.IGNORECASE,
    )
    if folder_match:
        return _SearchAction(
            kind="folder",
            query=folder_match.group("query"),
            folder_name=folder_match.group("folder").strip(),
        )
    return None


def _score_text_match(query: str, text: str) -> float:
    tokens = [token for token in re.split(r"\W+", query.lower()) if token]
    haystack = text.lower()
    if not tokens:
        return 0.0
    hits = sum(1 for token in tokens if token in haystack)
    return min(1.0, hits / max(1, len(tokens)))


def _build_rule_from_folder_name(name: str) -> dict:
    tokens = [token for token in re.split(r"\W+", name) if token]
    keywords = [token for token in tokens if len(token) > 2]
    return {"contains_keywords": keywords} if keywords else {}


def _suggest_rules_from_folder(
    session: Session,
    user: models.User,
    folder_name: str,
) -> tuple[list[dict], str]:
    folder = (
        session.query(models.AssetFolder)
        .filter(func.lower(models.AssetFolder.name) == folder_name.lower())
        .first()
    )
    if not folder:
        return [], folder_name
    assets = (
        session.query(models.FileAsset)
        .filter(models.FileAsset.owner_user_id == user.id)
        .order_by(models.FileAsset.created_at.desc())
        .all()
    )
    matched = folder_rules.filter_assets(session, assets, folder.rule_json or {})
    suggestions = folder_rules.propose_rules_for_assets(session, matched)
    return suggestions, folder.name


def _recency_boost(created_at: datetime) -> float:
    days = max(0, (datetime.utcnow() - created_at).days)
    return max(0.0, 0.2 - days * 0.002)


def _sort_results(results: list[dict]) -> list[dict]:
    return sorted(results, key=lambda item: item.get("score", 0), reverse=True)


def _extract_person_label(query: str) -> str | None:
    lowered = query.lower()
    triggers = ["zeig fotos von", "zeig bilder von", "show photos of", "show images of"]
    for trigger in triggers:
        if trigger in lowered:
            return lowered.split(trigger, 1)[1].strip()
    return None


def _get_email_tool(session: Session, user: models.User) -> EmailTool | None:
    account = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .first()
    )
    if not account:
        return None
    return GmailClient(decrypt(account.access_token_enc))


def _get_calendar_tool(session: Session, user: models.User) -> CalendarTool | None:
    account = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .first()
    )
    if not account:
        return None
    return GoogleCalendarClient(decrypt(account.access_token_enc))


def _resolve_language(text: str) -> str:
    resolved, _ = language.resolve_language(text)
    return resolved


def _localized_text(key: str, response_language: str) -> str:
    copy = {
        "folder_created": {
            "de": "Ordnerregel für „{name}“ angelegt.",
            "en": "Created folder rule for \"{name}\".",
        },
        "folder_sorted": {
            "de": "Sortierungsvorschläge für „{name}“ bereit.",
            "en": "Sorting suggestions ready for \"{name}\".",
        },
        "folder_not_found": {
            "de": "Kein Ordner namens „{name}“ gefunden.",
            "en": "No folder named \"{name}\" found.",
        },
        "missing_query": {
            "de": "Bitte gib einen Suchbegriff an.",
            "en": "Please provide a search query.",
        },
        "search_done": {
            "de": "Ergebnisse für „{query}“ bereit.",
            "en": "Results ready for \"{query}\".",
        },
    }
    return copy.get(key, {}).get(response_language, copy[key]["en"])
