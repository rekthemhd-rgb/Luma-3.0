from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from libs.core import models


def get_entity_graph(session: Session, user: models.User, name: str) -> dict:
    node = (
        session.query(models.MemoryNode)
        .filter(
            models.MemoryNode.user_id == user.id,
            models.MemoryNode.title.ilike(f"%{name}%"),
        )
        .first()
    )
    if not node:
        return {"nodes": [], "edges": []}
    links = (
        session.query(models.MemoryLink)
        .filter(
            models.MemoryLink.user_id == user.id,
            (models.MemoryLink.source_node_id == node.id)
            | (models.MemoryLink.target_node_id == node.id),
        )
        .all()
    )
    node_ids = {node.id}
    for link in links:
        node_ids.add(link.source_node_id)
        node_ids.add(link.target_node_id)
    nodes = (
        session.query(models.MemoryNode)
        .filter(models.MemoryNode.user_id == user.id, models.MemoryNode.id.in_(node_ids))
        .all()
    )
    return {
        "nodes": [
            {
                "id": n.id,
                "category": n.category,
                "title": n.title,
                "content": n.content,
                "tags": n.tags,
            }
            for n in nodes
        ],
        "edges": [
            {
                "source": link.source_node_id,
                "target": link.target_node_id,
                "relation": link.relation,
            }
            for link in links
        ],
    }


def upsert_node(session: Session, user: models.User, category: str, title: str, content: str, tags: list[str] | None = None) -> models.MemoryNode:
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
        node.content = content
        node.tags = tags
        node.updated_at = now
        session.add(node)
        return node
    node = models.MemoryNode(
        user_id=user.id,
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


def link_nodes(session: Session, user_id: int, source_id: int, target_id: int, relation: str) -> None:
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
