from __future__ import annotations

import hashlib
import importlib
import importlib.util
import mimetypes
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import language, models

DEFAULT_OBJECT_STORE = "/data/object_store"


@dataclass
class ExportResult:
    asset_id: int
    target_path: str
    mode: str


def ingest_watch_path(session: Session, owner_user_id: int, watch_path: str) -> list[models.FileAsset]:
    root = Path(watch_path)
    if not root.exists():
        return []
    assets: list[models.FileAsset] = []
    for path in root.rglob("*"):
        if path.is_file():
            asset = ingest_file(session, owner_user_id, path)
            if asset:
                assets.append(asset)
    return assets


def ingest_file(session: Session, owner_user_id: int, path: Path) -> models.FileAsset | None:
    sha256 = _sha256_file(path)
    existing = session.query(models.FileAsset).filter(models.FileAsset.sha256 == sha256).first()
    if existing:
        _audit(session, owner_user_id, f"vault_ingest_duplicate:{existing.id}", str(path), "WATCH")
        return None
    store_dir = _object_store_path()
    store_dir.mkdir(parents=True, exist_ok=True)
    stored_path = store_dir / sha256
    if not stored_path.exists():
        shutil.copy2(path, stored_path)
    mime = _guess_mime(path)
    stat = path.stat()
    asset = models.FileAsset(
        sha256=sha256,
        original_path=str(path),
        stored_path=str(stored_path),
        mime=mime,
        size=stat.st_size,
        created_at=datetime.utcnow(),
        modified_at=datetime.utcfromtimestamp(stat.st_mtime),
        owner_user_id=owner_user_id,
    )
    session.add(asset)
    session.flush()
    _audit(session, owner_user_id, f"vault_ingest:{asset.id}", str(path), "WATCH")
    index_asset(session, owner_user_id, asset, enable_ocr=_ocr_enabled())
    if asset.mime.startswith("image/"):
        index_image(session, owner_user_id, asset)
    if asset.mime.startswith("video/"):
        index_video(session, owner_user_id, asset)
    return asset


def reindex_asset(session: Session, asset: models.FileAsset, owner_user_id: int) -> models.FileAsset:
    path = Path(asset.original_path)
    if path.exists():
        stat = path.stat()
        asset.size = stat.st_size
        asset.modified_at = datetime.utcfromtimestamp(stat.st_mtime)
        asset.mime = _guess_mime(path)
    _audit(session, owner_user_id, f"vault_reindex:{asset.id}", asset.original_path, "POST")
    session.add(asset)
    index_asset(session, owner_user_id, asset, enable_ocr=_ocr_enabled())
    if asset.mime.startswith("image/"):
        index_image(session, owner_user_id, asset)
    if asset.mime.startswith("video/"):
        index_video(session, owner_user_id, asset)
    return asset


def index_asset(
    session: Session,
    owner_user_id: int,
    asset: models.FileAsset,
    enable_ocr: bool = False,
) -> models.AssetText | None:
    text, method = extract_text(asset, enable_ocr=enable_ocr)
    if not text:
        return None
    session.query(models.AssetText).filter(models.AssetText.asset_id == asset.id).delete()
    session.query(models.AssetChunk).filter(models.AssetChunk.asset_id == asset.id).delete()
    lang = language.detect_language(text).language
    asset_text = models.AssetText(
        asset_id=asset.id,
        text=text,
        language=lang,
        extraction_method=method,
        created_at=datetime.utcnow(),
    )
    if session.get_bind().dialect.name == "postgresql":
        asset_text.search_vector = func.to_tsvector("simple", text)
    session.add(asset_text)
    session.flush()
    chunks = chunk_text(text, chunk_size=800)
    for index, chunk in enumerate(chunks):
        session.add(
            models.AssetChunk(
                asset_id=asset.id,
                chunk_index=index,
                chunk_text=chunk,
                chunk_hash=_hash_text(chunk),
                created_at=datetime.utcnow(),
            )
        )
    _audit(session, owner_user_id, f"vault_index:{asset.id}", asset.original_path, "INDEX")
    return asset_text


def extract_text(asset: models.FileAsset, enable_ocr: bool = False) -> tuple[str, str]:
    path = Path(asset.original_path)
    if not path.exists():
        path = Path(asset.stored_path)
    if asset.mime in {"text/plain", "text/markdown"} or path.suffix.lower() in {".txt", ".md"}:
        return path.read_text(errors="ignore"), "text"
    if asset.mime == "text/html" or path.suffix.lower() in {".html", ".htm"}:
        raw = path.read_text(errors="ignore")
        text = re.sub(r"<[^>]+>", " ", raw)
        return _normalize_whitespace(text), "html"
    if asset.mime == "application/pdf" or path.suffix.lower() == ".pdf":
        text = _extract_pdf_text(path)
        if not text and enable_ocr:
            return _extract_pdf_ocr(path), "pdf_ocr"
        return text, "pdf"
    if (
        asset.mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        or path.suffix.lower() == ".docx"
    ):
        return _extract_docx_text(path), "docx"
    if asset.mime.startswith("image/"):
        if enable_ocr:
            return _extract_image_ocr(path), "image_ocr"
        return "", "image"
    return "", "unknown"


def index_image(session: Session, owner_user_id: int, asset: models.FileAsset) -> None:
    if not asset.mime.startswith("image/"):
        return
    session.query(models.ImageEmbedding).filter(models.ImageEmbedding.asset_id == asset.id).delete()
    session.query(models.FaceInstance).filter(models.FaceInstance.asset_id == asset.id).delete()
    embedding = _clip_image_embedding(asset)
    if embedding:
        session.add(
            models.ImageEmbedding(
                asset_id=asset.id,
                embedding_vector=embedding,
                created_at=datetime.utcnow(),
            )
        )
    faces = _detect_faces(asset)
    for index, face in enumerate(faces):
        session.add(
            models.FaceInstance(
                asset_id=asset.id,
                face_id=index,
                bbox_json=face["bbox"],
                face_embedding_vector=face["embedding"],
                person_label_id=None,
                created_at=datetime.utcnow(),
            )
        )
    if embedding or faces:
        _audit(session, owner_user_id, f"vault_image_index:{asset.id}", asset.original_path, "INDEX")


def index_video(session: Session, owner_user_id: int, asset: models.FileAsset) -> None:
    if not asset.mime.startswith("video/"):
        return
    session.query(models.VideoTranscript).filter(models.VideoTranscript.asset_id == asset.id).delete()
    session.query(models.VideoKeyframe).filter(models.VideoKeyframe.asset_id == asset.id).delete()
    session.query(models.FaceInstance).filter(models.FaceInstance.asset_id == asset.id).delete()
    transcript_segments = _transcribe_video(asset)
    if transcript_segments:
        session.add(
            models.VideoTranscript(
                asset_id=asset.id,
                segments_json=transcript_segments,
                created_at=datetime.utcnow(),
            )
        )
    keyframes = _extract_video_keyframes(asset)
    for keyframe in keyframes:
        session.add(
            models.VideoKeyframe(
                asset_id=asset.id,
                t=keyframe["t"],
                frame_path=keyframe["frame_path"],
                embedding_vector=keyframe["embedding"],
                created_at=datetime.utcnow(),
            )
        )
        for face in keyframe["faces"]:
            session.add(
                models.FaceInstance(
                    asset_id=asset.id,
                    face_id=face["face_id"],
                    bbox_json=face["bbox"],
                    face_embedding_vector=face["embedding"],
                    person_label_id=None,
                    frame_time_seconds=keyframe["t"],
                    created_at=datetime.utcnow(),
                )
            )
    if transcript_segments or keyframes:
        _audit(session, owner_user_id, f"vault_video_index:{asset.id}", asset.original_path, "INDEX")


def export_assets(
    session: Session,
    owner_user_id: int,
    assets: list[models.FileAsset],
    target_path: str,
    mode: str,
) -> list[ExportResult]:
    destination = Path(target_path)
    destination.mkdir(parents=True, exist_ok=True)
    results: list[ExportResult] = []
    for asset in assets:
        source = Path(asset.stored_path)
        filename = Path(asset.original_path).name
        target = destination / filename
        if mode == "move":
            shutil.copy2(source, target)
            asset.original_path = str(target)
            asset.modified_at = datetime.utcnow()
            session.add(asset)
            _audit(session, owner_user_id, f"vault_export_move:{asset.id}", str(target), "POST")
        else:
            shutil.copy2(source, target)
            _audit(session, owner_user_id, f"vault_export_copy:{asset.id}", str(target), "POST")
        results.append(ExportResult(asset_id=asset.id, target_path=str(target), mode=mode))
    return results


def export_assets_structured(
    session: Session,
    owner_user_id: int,
    assets: list[models.FileAsset],
    base_path: str,
    topic: str,
    mode: str,
) -> list[ExportResult]:
    results: list[ExportResult] = []
    for asset in assets:
        created_at = asset.created_at or datetime.utcnow()
        target_dir = Path(base_path) / created_at.strftime("%Y") / created_at.strftime("%m") / topic
        target_dir.mkdir(parents=True, exist_ok=True)
        source = Path(asset.stored_path)
        filename = Path(asset.original_path).name
        target = target_dir / filename
        if mode == "move":
            shutil.copy2(source, target)
            asset.original_path = str(target)
            asset.modified_at = datetime.utcnow()
            session.add(asset)
            _audit(session, owner_user_id, f"vault_export_move:{asset.id}", str(target), "POST")
        else:
            shutil.copy2(source, target)
            _audit(session, owner_user_id, f"vault_export_copy:{asset.id}", str(target), "POST")
        results.append(ExportResult(asset_id=asset.id, target_path=str(target), mode=mode))
    return results


def resolve_owner_id(session: Session) -> int | None:
    owner = (
        session.query(models.User)
        .filter(models.User.role == models.UserRole.OWNER)
        .order_by(models.User.id.asc())
        .first()
    )
    if owner:
        return owner.id
    user = session.query(models.User).order_by(models.User.id.asc()).first()
    return user.id if user else None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _guess_mime(path: Path) -> str:
    mime, _ = mimetypes.guess_type(path.name)
    return mime or "application/octet-stream"


def _object_store_path() -> Path:
    return Path(os.getenv("VAULT_OBJECT_STORE_PATH", DEFAULT_OBJECT_STORE))


def _ocr_enabled() -> bool:
    return os.getenv("VAULT_ENABLE_OCR", "false").lower() == "true"


def _audit(session: Session, owner_user_id: int | None, action: str, path: str, method: str) -> None:
    session.add(
        models.AuditLog(
            actor_id=owner_user_id,
            action=action,
            path=path,
            method=method,
        )
    )


def _extract_pdf_text(path: Path) -> str:
    if importlib.util.find_spec("fitz"):
        fitz = importlib.import_module("fitz")
        doc = fitz.open(str(path))
        return "\n".join(page.get_text() for page in doc)
    if importlib.util.find_spec("pdfminer"):
        pdfminer_high = importlib.import_module("pdfminer.high_level")
        return pdfminer_high.extract_text(str(path))
    return ""


def _extract_docx_text(path: Path) -> str:
    if not importlib.util.find_spec("docx"):
        return ""
    docx = importlib.import_module("docx")
    document = docx.Document(str(path))
    return "\n".join(para.text for para in document.paragraphs if para.text)


def _extract_image_ocr(path: Path) -> str:
    if not importlib.util.find_spec("pytesseract") or not importlib.util.find_spec("PIL"):
        return ""
    pytesseract = importlib.import_module("pytesseract")
    pil = importlib.import_module("PIL.Image")
    image = pil.open(str(path))
    return pytesseract.image_to_string(image)


def _extract_pdf_ocr(path: Path) -> str:
    if not importlib.util.find_spec("fitz"):
        return ""
    if not importlib.util.find_spec("pytesseract") or not importlib.util.find_spec("PIL"):
        return ""
    fitz = importlib.import_module("fitz")
    pytesseract = importlib.import_module("pytesseract")
    pil = importlib.import_module("PIL.Image")
    doc = fitz.open(str(path))
    texts = []
    for page in doc:
        pix = page.get_pixmap()
        image = pil.frombytes("RGB", [pix.width, pix.height], pix.samples)
        texts.append(pytesseract.image_to_string(image))
    return "\n".join(texts)


def chunk_text(text: str, chunk_size: int = 800) -> list[str]:
    words = text.split()
    if not words:
        return []
    chunks = []
    for start in range(0, len(words), chunk_size):
        chunk_words = words[start : start + chunk_size]
        chunks.append(" ".join(chunk_words))
    return chunks


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _clip_image_embedding(asset: models.FileAsset) -> list[float] | None:
    if not importlib.util.find_spec("torch") or not importlib.util.find_spec("transformers"):
        return None
    torch = importlib.import_module("torch")
    transformers = importlib.import_module("transformers")
    if not importlib.util.find_spec("PIL"):
        return None
    pil = importlib.import_module("PIL.Image")
    image = pil.open(asset.original_path if Path(asset.original_path).exists() else asset.stored_path)
    processor = transformers.CLIPProcessor.from_pretrained("openai/clip-vit-base-patch32")
    model = transformers.CLIPModel.from_pretrained("openai/clip-vit-base-patch32")
    inputs = processor(images=image, return_tensors="pt")
    with torch.no_grad():
        image_features = model.get_image_features(**inputs)
    embedding = image_features[0].cpu().numpy().tolist()
    return [float(value) for value in embedding]


def query_image_embedding(query: str) -> list[float] | None:
    if not importlib.util.find_spec("torch") or not importlib.util.find_spec("transformers"):
        return None
    torch = importlib.import_module("torch")
    transformers = importlib.import_module("transformers")
    processor = transformers.CLIPProcessor.from_pretrained("openai/clip-vit-base-patch32")
    model = transformers.CLIPModel.from_pretrained("openai/clip-vit-base-patch32")
    inputs = processor(text=[query], return_tensors="pt", padding=True)
    with torch.no_grad():
        text_features = model.get_text_features(**inputs)
    embedding = text_features[0].cpu().numpy().tolist()
    return [float(value) for value in embedding]


def embedding_similarity(query_embedding: list[float], candidate_embedding: list[float]) -> float:
    if not query_embedding or not candidate_embedding:
        return 0.0
    length = min(len(query_embedding), len(candidate_embedding))
    dot = sum(query_embedding[i] * candidate_embedding[i] for i in range(length))
    query_norm = sum(query_embedding[i] ** 2 for i in range(length)) ** 0.5
    cand_norm = sum(candidate_embedding[i] ** 2 for i in range(length)) ** 0.5
    if query_norm == 0.0 or cand_norm == 0.0:
        return 0.0
    return dot / (query_norm * cand_norm)


def _transcribe_video(asset: models.FileAsset) -> list[dict]:
    if os.getenv("VAULT_ENABLE_WHISPER", "false").lower() != "true":
        return []
    if not importlib.util.find_spec("whisper"):
        return []
    whisper = importlib.import_module("whisper")
    model = whisper.load_model("base")
    result = model.transcribe(asset.original_path if Path(asset.original_path).exists() else asset.stored_path)
    segments = []
    for segment in result.get("segments", []):
        segments.append(
            {
                "start": float(segment.get("start", 0.0)),
                "end": float(segment.get("end", 0.0)),
                "text": segment.get("text", "").strip(),
            }
        )
    return segments


def _extract_video_keyframes(asset: models.FileAsset) -> list[dict]:
    if not shutil.which("ffmpeg"):
        return []
    interval = _video_keyframe_interval()
    frames_dir = _video_frames_path(asset.id)
    frames_dir.mkdir(parents=True, exist_ok=True)
    input_path = asset.original_path if Path(asset.original_path).exists() else asset.stored_path
    output_pattern = str(frames_dir / "frame_%05d.jpg")
    subprocess.run(
        [
            "ffmpeg",
            "-i",
            input_path,
            "-vf",
            f"fps=1/{interval}",
            "-q:v",
            "2",
            output_pattern,
            "-y",
        ],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    keyframes = []
    frame_paths = sorted(frames_dir.glob("frame_*.jpg"))
    for index, frame_path in enumerate(frame_paths):
        t = index * interval
        embedding = _clip_image_embedding_path(frame_path)
        faces = _detect_faces_from_path(frame_path)
        keyframes.append(
            {
                "t": float(t),
                "frame_path": str(frame_path),
                "embedding": embedding or [],
                "faces": faces,
            }
        )
    return keyframes


def _video_keyframe_interval() -> int:
    return int(os.getenv("VAULT_VIDEO_KEYFRAME_SEC", "5"))


def _video_frames_path(asset_id: int) -> Path:
    return _object_store_path() / "video_frames" / str(asset_id)


def _clip_image_embedding_path(path: Path) -> list[float] | None:
    if not importlib.util.find_spec("torch") or not importlib.util.find_spec("transformers"):
        return None
    if not importlib.util.find_spec("PIL"):
        return None
    torch = importlib.import_module("torch")
    transformers = importlib.import_module("transformers")
    pil = importlib.import_module("PIL.Image")
    image = pil.open(path)
    processor = transformers.CLIPProcessor.from_pretrained("openai/clip-vit-base-patch32")
    model = transformers.CLIPModel.from_pretrained("openai/clip-vit-base-patch32")
    inputs = processor(images=image, return_tensors="pt")
    with torch.no_grad():
        image_features = model.get_image_features(**inputs)
    embedding = image_features[0].cpu().numpy().tolist()
    return [float(value) for value in embedding]


def _detect_faces_from_path(path: Path) -> list[dict]:
    if not importlib.util.find_spec("face_recognition"):
        return []
    face_recognition = importlib.import_module("face_recognition")
    image = face_recognition.load_image_file(str(path))
    locations = face_recognition.face_locations(image)
    embeddings = face_recognition.face_encodings(image, locations)
    faces = []
    for face_id, (location, embedding) in enumerate(zip(locations, embeddings)):
        top, right, bottom, left = location
        faces.append(
            {
                "face_id": face_id,
                "bbox": {"top": top, "right": right, "bottom": bottom, "left": left},
                "embedding": [float(value) for value in embedding],
            }
        )
    return faces


def _detect_faces(asset: models.FileAsset) -> list[dict]:
    if not importlib.util.find_spec("face_recognition"):
        return []
    face_recognition = importlib.import_module("face_recognition")
    image_path = asset.original_path if Path(asset.original_path).exists() else asset.stored_path
    image = face_recognition.load_image_file(image_path)
    locations = face_recognition.face_locations(image)
    embeddings = face_recognition.face_encodings(image, locations)
    faces = []
    for location, embedding in zip(locations, embeddings):
        top, right, bottom, left = location
        faces.append(
            {
                "bbox": {"top": top, "right": right, "bottom": bottom, "left": left},
                "embedding": [float(value) for value in embedding],
            }
        )
    return faces


def export_video_clip(asset: models.FileAsset, t_start: float, t_end: float, target_path: str) -> str:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not available")
    input_path = asset.original_path if Path(asset.original_path).exists() else asset.stored_path
    output_path = Path(target_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-i",
            input_path,
            "-ss",
            str(t_start),
            "-to",
            str(t_end),
            "-c",
            "copy",
            str(output_path),
            "-y",
        ],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return str(output_path)
