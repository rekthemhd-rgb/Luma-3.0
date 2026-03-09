from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from libs.core import embedding, knowledge_vault, models


@dataclass
class FileIndexStats:
    scanned: int = 0
    indexed_new: int = 0
    reindexed: int = 0
    skipped: int = 0
    errors: int = 0


def index_files(
    session: Session,
    user: models.User,
    roots: list[str],
    enable_ocr: bool = False,
) -> FileIndexStats:
    stats = FileIndexStats()
    owner_id = user.id
    for root in roots:
        root_path = Path(root).expanduser()
        if not root_path.exists():
            continue
        for path in root_path.rglob("*"):
            if not path.is_file():
                continue
            stats.scanned += 1
            try:
                existing = (
                    session.query(models.FileAsset)
                    .filter(
                        models.FileAsset.original_path == str(path),
                        models.FileAsset.owner_user_id == owner_id,
                    )
                    .first()
                )
                if existing:
                    mtime = datetime.utcfromtimestamp(path.stat().st_mtime)
                    if existing.modified_at and existing.modified_at >= mtime:
                        stats.skipped += 1
                        continue
                    knowledge_vault.reindex_asset(session, existing, owner_id)
                    if enable_ocr:
                        knowledge_vault.index_asset(session, owner_id, existing, enable_ocr=True)
                    _upsert_embedding(session, existing)
                    _upsert_graph_node(session, user, existing)
                    stats.reindexed += 1
                    continue
                asset = knowledge_vault.ingest_file(session, owner_id, path)
                if not asset:
                    stats.skipped += 1
                    continue
                if enable_ocr:
                    knowledge_vault.index_asset(session, owner_id, asset, enable_ocr=True)
                _upsert_embedding(session, asset)
                _upsert_graph_node(session, user, asset)
                stats.indexed_new += 1
            except Exception:
                stats.errors += 1
    return stats


def _upsert_embedding(session: Session, asset: models.FileAsset) -> None:
    asset_text = (
        session.query(models.AssetText)
        .filter(models.AssetText.asset_id == asset.id)
        .first()
    )
    if not asset_text or not asset_text.text:
        return
    vector = embedding.embed_text(asset_text.text)
    record = session.query(models.FileEmbedding).filter(models.FileEmbedding.asset_id == asset.id).first()
    if record:
        record.embedding_vector = vector
        record.created_at = datetime.utcnow()
        session.add(record)
        return
    session.add(
        models.FileEmbedding(
            asset_id=asset.id,
            embedding_vector=vector,
            created_at=datetime.utcnow(),
        )
    )


def _upsert_graph_node(session: Session, user: models.User, asset: models.FileAsset) -> None:
    summary = None
    summary_row = (
        session.query(models.AssetSummary)
        .filter(models.AssetSummary.asset_id == asset.id)
        .first()
    )
    if summary_row:
        summary = summary_row.summary
    title = Path(asset.original_path).name
    content = summary or title
    node = (
        session.query(models.MemoryNode)
        .filter(
            models.MemoryNode.user_id == user.id,
            models.MemoryNode.category == "file",
            models.MemoryNode.title == title,
        )
        .first()
    )
    now = datetime.utcnow()
    if node:
        node.content = content
        node.updated_at = now
        session.add(node)
        return
    session.add(
        models.MemoryNode(
            user_id=user.id,
            category="file",
            title=title,
            content=content,
            tags=None,
            created_at=now,
            updated_at=now,
        )
    )


def enrich_asset_knowledge(session: Session, user: models.User, asset: models.FileAsset) -> None:
    _upsert_embedding(session, asset)
    _upsert_graph_node(session, user, asset)
