from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from libs.core import knowledge_vault, models
from libs.core.knowledge_vault import embedding_similarity


@dataclass
class ImageIndexStats:
    scanned: int = 0
    indexed_new: int = 0
    face_assigned: int = 0


def index_images(session: Session, user: models.User, roots: list[str]) -> ImageIndexStats:
    stats = ImageIndexStats()
    owner_id = user.id
    for root in roots:
        root_path = Path(root).expanduser()
        if not root_path.exists():
            continue
        for path in root_path.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
                continue
            stats.scanned += 1
            asset = knowledge_vault.ingest_file(session, owner_id, path)
            if asset:
                stats.indexed_new += 1
    stats.face_assigned = _assign_faces(session, user)
    return stats


def _assign_faces(session: Session, user: models.User) -> int:
    assigned = 0
    face_embeddings = (
        session.query(models.FaceEmbedding)
        .filter(models.FaceEmbedding.person_label_id.isnot(None))
        .all()
    )
    labels = {emb.person_label_id: emb for emb in face_embeddings}

    unassigned = (
        session.query(models.FaceInstance)
        .filter(models.FaceInstance.person_label_id.is_(None))
        .all()
    )
    for face in unassigned:
        best_label = None
        best_score = 0.0
        for label_id, emb in labels.items():
            score = embedding_similarity(face.face_embedding_vector or [], emb.embedding_vector or [])
            if score > best_score:
                best_score = score
                best_label = label_id
        if best_label and best_score >= 0.65:
            face.person_label_id = best_label
            session.add(face)
            assigned += 1
            continue
        # create new label
        label = models.PersonLabel(
            user_id=user.id,
            display_name=f"Person {user.id}-{face.id}",
            created_at=datetime.utcnow(),
        )
        session.add(label)
        session.flush()
        session.add(
            models.FaceEmbedding(
                person_label_id=label.id,
                embedding_vector=face.face_embedding_vector or [],
                created_at=datetime.utcnow(),
            )
        )
        face.person_label_id = label.id
        session.add(face)
        assigned += 1
    return assigned


def assign_faces(session: Session, user: models.User) -> int:
    return _assign_faces(session, user)
