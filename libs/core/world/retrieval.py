from __future__ import annotations

from sqlalchemy.orm import Session

from libs.core import embedding, models


def query_world(session: Session, user: models.User, query: str, limit: int = 5) -> dict:
    query_vec = embedding.embed_text(query)
    files = _search_files(session, user.id, query, query_vec, limit)
    emails = _search_emails(session, user.id, query, query_vec, limit)
    people = _search_people(session, user.id, query, limit)
    summary = _build_summary(len(files), len(emails), len(people))
    return {"files": files, "emails": emails, "people": people, "summary": summary}


def _search_files(session: Session, user_id: int, query: str, query_vec: list[float], limit: int) -> list[dict]:
    rows = (
        session.query(models.FileEmbedding, models.FileAsset)
        .join(models.FileAsset, models.FileAsset.id == models.FileEmbedding.asset_id)
        .filter(models.FileAsset.owner_user_id == user_id)
        .all()
    )
    scored = []
    for emb, asset in rows:
        score = embedding.similarity(query_vec, emb.embedding_vector or [])
        score += _entity_boost(session, user_id, "file", str(asset.id))
        scored.append((score, asset))
    scored.sort(key=lambda item: item[0], reverse=True)
    results = []
    for score, asset in scored[:limit]:
        if score <= 0.0:
            continue
        results.append(
            {
                "id": asset.id,
                "path": asset.original_path,
                "score": score,
            }
        )
    if results:
        return results
    # fallback lexical search
    fallback = (
        session.query(models.FileAsset)
        .filter(models.FileAsset.owner_user_id == user_id, models.FileAsset.original_path.ilike(f"%{query}%"))
        .limit(limit)
        .all()
    )
    return [{"id": asset.id, "path": asset.original_path, "score": 0.0} for asset in fallback]


def _search_emails(session: Session, user_id: int, query: str, query_vec: list[float], limit: int) -> list[dict]:
    rows = (
        session.query(models.EmailHistory)
        .filter(models.EmailHistory.user_id == user_id)
        .all()
    )
    scored = []
    for row in rows:
        score = embedding.similarity(query_vec, row.embedding_vector or [])
        score += _entity_boost(session, user_id, "email", row.message_id)
        scored.append((score, row))
    scored.sort(key=lambda item: item[0], reverse=True)
    results = []
    for score, row in scored[:limit]:
        if score <= 0.0:
            continue
        results.append(
            {
                "message_id": row.message_id,
                "subject": row.subject,
                "from": row.from_email,
                "summary": row.summary,
                "score": score,
            }
        )
    if results:
        return results
    fallback = (
        session.query(models.EmailHistory)
        .filter(
            models.EmailHistory.user_id == user_id,
            (models.EmailHistory.subject.ilike(f"%{query}%") | models.EmailHistory.snippet.ilike(f"%{query}%")),
        )
        .limit(limit)
        .all()
    )
    return [
        {
            "message_id": row.message_id,
            "subject": row.subject,
            "from": row.from_email,
            "summary": row.summary,
            "score": 0.0,
        }
        for row in fallback
    ]


def _search_people(session: Session, user_id: int, query: str, limit: int) -> list[dict]:
    label_rows = (
        session.query(models.PersonLabel)
        .filter(models.PersonLabel.user_id == user_id, models.PersonLabel.display_name.ilike(f"%{query}%"))
        .all()
    )
    node_rows = (
        session.query(models.MemoryNode)
        .filter(
            models.MemoryNode.user_id == user_id,
            models.MemoryNode.category == "person",
            models.MemoryNode.title.ilike(f"%{query}%"),
        )
        .all()
    )
    candidates: list[tuple[float, str, str]] = []
    for row in label_rows:
        score = 1.0 + _entity_boost(session, user_id, "person", str(row.id))
        candidates.append((score, str(row.id), row.display_name))
    for row in node_rows:
        score = 0.8 + _entity_boost(session, user_id, "person", str(row.id))
        candidates.append((score, f"node-{row.id}", row.title or "Unknown"))
    candidates.sort(key=lambda item: item[0], reverse=True)
    dedup: set[str] = set()
    results: list[dict] = []
    for score, item_id, name in candidates:
        if name in dedup:
            continue
        dedup.add(name)
        results.append({"id": item_id, "name": name, "score": score})
        if len(results) >= limit:
            break
    return results


def _entity_boost(session: Session, user_id: int, entity_type: str, entity_id: str) -> float:
    row = (
        session.query(models.WorldEntityStat)
        .filter(
            models.WorldEntityStat.user_id == user_id,
            models.WorldEntityStat.entity_type == entity_type,
            models.WorldEntityStat.entity_id == entity_id,
        )
        .first()
    )
    if not row:
        return 0.0
    return max(-0.25, min(0.25, row.score * 0.05))


def _build_summary(files: int, emails: int, people: int) -> str:
    parts = []
    if files:
        parts.append(f"{files} files")
    if emails:
        parts.append(f"{emails} emails")
    if people:
        parts.append(f"{people} people")
    if not parts:
        return "No results found."
    return "Found " + ", ".join(parts) + "."
