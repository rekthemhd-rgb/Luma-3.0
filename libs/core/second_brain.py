from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_
from sqlalchemy.orm import Session

from . import models


def retrieve_context(
    session: Session,
    user_id: int,
    query: str,
    categories: list[str] | None = None,
    limit: int = 5,
) -> tuple[list[models.MemoryNode], list[models.MemoryLink], str]:
    query_text = query.strip()
    if not query_text:
        return [], [], ""
    nodes_query = (
        session.query(models.MemoryNode)
        .filter(models.MemoryNode.user_id == user_id)
        .filter(
            or_(
                models.MemoryNode.title.ilike(f"%{query_text}%"),
                models.MemoryNode.content.ilike(f"%{query_text}%"),
            )
        )
        .order_by(models.MemoryNode.updated_at.desc())
    )
    if categories:
        nodes_query = nodes_query.filter(models.MemoryNode.category.in_(categories))
    nodes = nodes_query.limit(limit).all()
    node_ids = [node.id for node in nodes]
    links = []
    if node_ids:
        links = (
            session.query(models.MemoryLink)
            .filter(models.MemoryLink.user_id == user_id)
            .filter(
                or_(
                    models.MemoryLink.source_node_id.in_(node_ids),
                    models.MemoryLink.target_node_id.in_(node_ids),
                )
            )
            .order_by(models.MemoryLink.created_at.desc())
            .limit(limit * 2)
            .all()
        )
    context_lines = ["# Second Brain Context", f"Query: {query_text}"]
    for node in nodes:
        title = node.title or node.category.title()
        context_lines.append(f"- {title}: {node.content}")
    context_md = "\n".join(context_lines) if nodes else ""
    return nodes, links, context_md


def create_node(
    session: Session,
    user_id: int,
    category: str,
    content: str,
    title: str | None = None,
    tags: list[str] | None = None,
) -> models.MemoryNode:
    now = datetime.utcnow()
    node = models.MemoryNode(
        user_id=user_id,
        category=category,
        title=title,
        content=content,
        tags=tags,
        created_at=now,
        updated_at=now,
    )
    session.add(node)
    session.flush()
    return node


def create_link(
    session: Session,
    user_id: int,
    source_node_id: int,
    target_node_id: int,
    relation: str,
) -> models.MemoryLink:
    link = models.MemoryLink(
        user_id=user_id,
        source_node_id=source_node_id,
        target_node_id=target_node_id,
        relation=relation,
        created_at=datetime.utcnow(),
    )
    session.add(link)
    session.flush()
    return link
