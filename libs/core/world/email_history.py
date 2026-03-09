from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import os
import re

from sqlalchemy.orm import Session

from libs.core import embedding, local_llm, models, google_oauth
from libs.core.gmail_client import GmailClient


@dataclass
class EmailIndexStats:
    fetched: int = 0
    inserted: int = 0
    skipped: int = 0


def index_email_history(session: Session, user: models.User, limit: int = 200) -> EmailIndexStats:
    stats = EmailIndexStats()
    accounts = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .order_by(models.OAuthAccount.created_at.desc(), models.OAuthAccount.id.desc())
        .all()
    )
    if not accounts:
        return stats
    client_id = _env("GOOGLE_CLIENT_ID")
    client_secret = _env("GOOGLE_CLIENT_SECRET")
    for account in accounts:
        try:
            access_token = google_oauth.ensure_google_access_token(session, account, client_id, client_secret)
        except Exception:
            continue
        client = GmailClient(access_token)
        try:
            messages = client.search("in:anywhere", max_results=limit)
        except Exception:
            continue
        stats.fetched += len(messages)
        pending_writes = 0
        for message in messages:
            existing = (
                session.query(models.EmailHistory)
                .filter(models.EmailHistory.message_id == message.id)
                .first()
            )
            if existing:
                stats.skipped += 1
                continue
            summary = _summarize_email(message)
            entities = _extract_entities(message.subject, message.snippet)
            vector = embedding.embed_text(f"{message.subject} {message.snippet}")
            session.add(
                models.EmailHistory(
                    user_id=user.id,
                    message_id=message.id,
                    thread_id=message.thread_id,
                    subject=message.subject,
                    from_email=message.from_email,
                    to_json=message.to,
                    received_at=message.received_at,
                    snippet=message.snippet,
                    summary=summary,
                    entities_json=entities,
                    embedding_vector=vector,
                    created_at=datetime.utcnow(),
                )
            )
            _upsert_graph_nodes(session, user, message, entities)
            stats.inserted += 1
            pending_writes += 1
            if pending_writes >= 100:
                session.commit()
                pending_writes = 0
        if pending_writes:
            session.commit()
    return stats


def search_email_history(session: Session, user: models.User, query: str, limit: int = 10) -> list[models.EmailHistory]:
    rows = (
        session.query(models.EmailHistory)
        .filter(
            models.EmailHistory.user_id == user.id,
            (
                models.EmailHistory.subject.ilike(f"%{query}%")
                | models.EmailHistory.snippet.ilike(f"%{query}%")
                | models.EmailHistory.from_email.ilike(f"%{query}%")
            ),
        )
        .order_by(models.EmailHistory.created_at.desc())
        .limit(limit)
        .all()
    )
    return rows


def _summarize_email(message) -> str | None:
    use_llm = os.getenv("WORLD_EMAIL_USE_LLM_SUMMARY", "false").lower() in {"1", "true", "yes", "on"}
    if not use_llm:
        return _fallback_email_summary(message.subject, message.snippet, message.from_email)
    prompt = (
        "Summarize this email in 1-2 sentences. Be factual and concise.\n"
        f"From: {message.from_email}\n"
        f"Subject: {message.subject}\n"
        f"Snippet: {message.snippet}\n"
    )
    summary = local_llm.generate_response(prompt, language_code="de")
    return summary or _fallback_email_summary(message.subject, message.snippet, message.from_email)


def _fallback_email_summary(subject: str | None, snippet: str | None, sender: str | None) -> str:
    subject_text = (subject or "").strip()
    snippet_text = (snippet or "").strip()
    sender_text = (sender or "").strip()
    parts = []
    if subject_text:
        parts.append(subject_text)
    if snippet_text:
        parts.append(snippet_text[:220])
    if not parts and sender_text:
        parts.append(f"Email from {sender_text}")
    return " - ".join(parts)[:320]


def _extract_entities(subject: str, snippet: str) -> list[str]:
    text = f"{subject} {snippet}"
    emails = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
    candidates = re.findall(r"\b[A-Z][a-z]{2,}\b", text)
    entities = list(dict.fromkeys(emails + candidates))
    return entities[:12]


def _upsert_graph_nodes(session: Session, user: models.User, message, entities: list[str]) -> None:
    now = datetime.utcnow()
    title = message.subject or "(email)"
    email_node = (
        session.query(models.MemoryNode)
        .filter(
            models.MemoryNode.user_id == user.id,
            models.MemoryNode.category == "email",
            models.MemoryNode.title == title,
        )
        .first()
    )
    if not email_node:
        email_node = models.MemoryNode(
            user_id=user.id,
            category="email",
            title=title,
            content=message.snippet or title,
            tags=None,
            created_at=now,
            updated_at=now,
        )
        session.add(email_node)
        session.flush()

    sender_node = _get_or_create_node(session, user, "person", message.from_email)
    _link_nodes(session, user.id, sender_node.id, email_node.id, "sent_by")
    thread_node = _get_or_create_node(session, user, "topic", f"thread:{message.thread_id}")
    _link_nodes(session, user.id, email_node.id, thread_node.id, "belongs_to")

    for entity in entities:
        node = _get_or_create_node(session, user, "concept", entity)
        _link_nodes(session, user.id, email_node.id, node.id, "mentions")


def _get_or_create_node(session: Session, user: models.User, category: str, title: str) -> models.MemoryNode:
    now = datetime.utcnow()
    node = (
        session.query(models.MemoryNode)
        .filter(
            models.MemoryNode.user_id == user.id,
            models.MemoryNode.category == category,
            models.MemoryNode.title == title,
        )
        .first()
    )
    if node:
        return node
    node = models.MemoryNode(
        user_id=user.id,
        category=category,
        title=title,
        content=title,
        tags=None,
        created_at=now,
        updated_at=now,
    )
    session.add(node)
    session.flush()
    return node


def _link_nodes(session: Session, user_id: int, source_id: int, target_id: int, relation: str) -> None:
    existing = (
        session.query(models.MemoryLink)
        .filter(
            models.MemoryLink.user_id == user_id,
            models.MemoryLink.source_node_id == source_id,
            models.MemoryLink.target_node_id == target_id,
            models.MemoryLink.relation == relation,
        )
        .first()
    )
    if existing:
        return
    session.add(
        models.MemoryLink(
            user_id=user_id,
            source_node_id=source_id,
            target_node_id=target_id,
            relation=relation,
            created_at=datetime.utcnow(),
        )
    )


def _env(key: str) -> str:
    import os
    return os.getenv(key, "")
