from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from libs.core import embedding, models

_PREF_KEY_PREFIX = "resolve_pref:"


def resolve_query(session: Session, user: models.User, query: str, limit: int = 5) -> dict:
    query_text = (query or "").strip()
    if not query_text:
        return {
            "answer": "Bitte nenne eine konkrete Suchanfrage.",
            "hits": [],
            "needs_disambiguation": False,
            "options": [],
        }
    query_vec = embedding.embed_text(query_text)
    signature = _query_signature(query_text)
    preferred_ref = _load_query_preference(session, user.id, signature)

    file_hits = _search_files(session, user.id, query_text, query_vec, preferred_ref, limit)
    email_hits = _search_emails(session, user.id, query_text, query_vec, preferred_ref, limit)
    hits = sorted(file_hits + email_hits, key=lambda item: item["score"], reverse=True)[: max(5, limit)]
    if not hits:
        return {
            "answer": "Ich habe dazu nichts gefunden.",
            "hits": [],
            "needs_disambiguation": False,
            "options": [],
        }

    top = hits[0]
    second = hits[1] if len(hits) > 1 else None
    strong_enough = float(top["score"]) >= 0.55
    clear_gap = (not second) or (float(top["score"]) - float(second["score"]) >= 0.05)
    if strong_enough and clear_gap:
        return {
            "answer": _direct_answer(top),
            "hits": hits,
            "needs_disambiguation": False,
            "options": [],
        }

    options = [
        {"label": _option_label(hit), "ref": f"{hit['type']}:{hit['id']}"}
        for hit in hits[:5]
    ]
    return {
        "answer": "Meinst du eine davon?",
        "hits": hits,
        "needs_disambiguation": True,
        "options": options,
    }


def record_feedback(session: Session, user: models.User, query: str, chosen_ref: str) -> None:
    signature = _query_signature(query)
    _save_query_preference(session, user.id, signature, chosen_ref)
    entity_type, entity_id = _parse_ref(chosen_ref)
    stat = (
        session.query(models.WorldEntityStat)
        .filter(
            models.WorldEntityStat.user_id == user.id,
            models.WorldEntityStat.entity_type == entity_type,
            models.WorldEntityStat.entity_id == entity_id,
        )
        .first()
    )
    if stat:
        stat.score += 1.0
        stat.updated_at = datetime.utcnow()
        session.add(stat)
        return
    session.add(
        models.WorldEntityStat(
            user_id=user.id,
            entity_type=entity_type,
            entity_id=entity_id,
            score=1.0,
            updated_at=datetime.utcnow(),
        )
    )


def _search_files(
    session: Session,
    user_id: int,
    query: str,
    query_vec: list[float],
    preferred_ref: str | None,
    limit: int,
) -> list[dict]:
    rows = (
        session.query(models.FileAsset, models.FileEmbedding)
        .outerjoin(models.FileEmbedding, models.FileEmbedding.asset_id == models.FileAsset.id)
        .filter(models.FileAsset.owner_user_id == user_id)
        .limit(200)
        .all()
    )
    query_l = query.lower()
    hits: list[dict] = []
    for asset, emb in rows:
        path_l = (asset.original_path or "").lower()
        basename = Path(asset.original_path or "").name
        lexical = 0.0
        if query_l in path_l:
            lexical += 0.45
        if query_l in basename.lower():
            lexical += 0.15
        semantic = embedding.similarity(query_vec, (emb.embedding_vector or []) if emb else [])
        boost = _entity_boost(session, user_id, "file", str(asset.id))
        pref = 0.35 if preferred_ref == f"file:{asset.id}" else 0.0
        score = lexical + semantic + boost + pref
        if score <= 0.0:
            continue
        why = "path match"
        if semantic >= lexical:
            why = "semantic match"
        if pref > 0:
            why = "preferred from prior choice"
        hits.append(
            {
                "type": "file",
                "id": str(asset.id),
                "title": basename or asset.original_path,
                "score": float(round(score, 4)),
                "why": why,
                "path": asset.original_path,
            }
        )
    return sorted(hits, key=lambda item: item["score"], reverse=True)[:limit]


def _search_emails(
    session: Session,
    user_id: int,
    query: str,
    query_vec: list[float],
    preferred_ref: str | None,
    limit: int,
) -> list[dict]:
    rows = (
        session.query(models.EmailHistory)
        .filter(models.EmailHistory.user_id == user_id)
        .limit(200)
        .all()
    )
    query_l = query.lower()
    hits: list[dict] = []
    for row in rows:
        text = f"{row.subject or ''} {row.snippet or ''} {row.from_email or ''}".lower()
        lexical = 0.55 if query_l in text else 0.0
        semantic = embedding.similarity(query_vec, row.embedding_vector or [])
        boost = _entity_boost(session, user_id, "email", row.message_id)
        pref = 0.35 if preferred_ref == f"email:{row.message_id}" else 0.0
        score = lexical + semantic + boost + pref
        if score <= 0.0:
            continue
        why = "subject/snippet match" if lexical >= semantic else "semantic match"
        if pref > 0:
            why = "preferred from prior choice"
        hits.append(
            {
                "type": "email",
                "id": row.message_id,
                "title": row.subject or "(no subject)",
                "score": float(round(score, 4)),
                "why": why,
                "thread_id": row.thread_id,
            }
        )
    return sorted(hits, key=lambda item: item["score"], reverse=True)[:limit]


def _entity_boost(session: Session, user_id: int, entity_type: str, entity_id: str) -> float:
    stat = (
        session.query(models.WorldEntityStat)
        .filter(
            models.WorldEntityStat.user_id == user_id,
            models.WorldEntityStat.entity_type == entity_type,
            models.WorldEntityStat.entity_id == entity_id,
        )
        .first()
    )
    if not stat:
        return 0.0
    return max(-0.25, min(0.25, stat.score * 0.05))


def _direct_answer(hit: dict) -> str:
    if hit.get("type") == "file":
        return f"Datei gefunden: {hit.get('path') or hit.get('title')}."
    if hit.get("type") == "email":
        return f"E-Mail gefunden: {hit.get('title')}."
    return f"Treffer: {hit.get('title')}."


def _option_label(hit: dict) -> str:
    if hit.get("type") == "file":
        return f"Datei: {hit.get('title')}"
    if hit.get("type") == "email":
        return f"E-Mail: {hit.get('title')}"
    return str(hit.get("title") or "Treffer")


def _query_signature(query: str) -> str:
    normalized = re.sub(r"\s+", " ", (query or "").strip().lower())
    normalized = re.sub(r"[^a-z0-9._ \-:@/\\]", "", normalized)
    return normalized[:64]


def _parse_ref(ref: str) -> tuple[str, str]:
    if ":" not in ref:
        return "file", ref
    prefix, entity_id = ref.split(":", 1)
    prefix_l = prefix.strip().lower()
    if prefix_l in {"file", "files"}:
        return "file", entity_id
    if prefix_l in {"email", "emails"}:
        return "email", entity_id
    if prefix_l in {"person", "people"}:
        return "person", entity_id
    return prefix_l, entity_id


def _pref_setting_key(user_id: int, signature: str) -> str:
    safe_sig = signature[:40]
    return f"{_PREF_KEY_PREFIX}{user_id}:{safe_sig}"


def _load_query_preference(session: Session, user_id: int, signature: str) -> str | None:
    key = _pref_setting_key(user_id, signature)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row or not row.value:
        return None
    try:
        payload = json.loads(row.value)
    except json.JSONDecodeError:
        return None
    value = payload.get("chosen_ref") if isinstance(payload, dict) else None
    return str(value) if value else None


def _save_query_preference(session: Session, user_id: int, signature: str, chosen_ref: str) -> None:
    key = _pref_setting_key(user_id, signature)
    value = json.dumps({"chosen_ref": chosen_ref}, separators=(",", ":"), ensure_ascii=True)
    if len(value) > 250:
        value = json.dumps({"chosen_ref": chosen_ref[:100]}, separators=(",", ":"), ensure_ascii=True)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = value
        session.add(row)
        return
    session.add(models.Setting(key=key, value=value))
