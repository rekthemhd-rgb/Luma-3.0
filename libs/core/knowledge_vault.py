from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import mimetypes
import os
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import language, local_llm, models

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
            try:
                asset = ingest_file(session, owner_user_id, path)
            except Exception:
                continue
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
    summary = _summarize_text(text[:4000], lang)
    _upsert_summary(session, asset.id, summary, lang, source=method)
    tags = _extract_tags(text)
    if not tags:
        tags = _tags_from_filename(Path(asset.original_path))
    _replace_auto_tags(session, asset.id, tags)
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
    if asset.mime == "application/json" or path.suffix.lower() == ".json":
        return _extract_json_text(path), "json"
    if asset.mime == "application/zip" or path.suffix.lower() == ".zip":
        return _extract_zip_text(path), "zip"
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


def _extract_json_text(path: Path) -> str:
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""
    try:
        data = json.loads(raw)
    except Exception:
        return _normalize_whitespace(raw)
    chatgpt_text = _extract_chatgpt_export_text(data)
    if chatgpt_text:
        if len(chatgpt_text) > 500_000:
            chatgpt_text = chatgpt_text[:500_000]
        return _normalize_whitespace(chatgpt_text)
    parts: list[str] = []
    _collect_json_text(data, parts, max_parts=3000)
    text = "\n".join(parts)
    if len(text) > 500_000:
        text = text[:500_000]
    return _normalize_whitespace(text)


def _collect_json_text(value, out: list[str], max_parts: int) -> None:
    if len(out) >= max_parts:
        return
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned:
            out.append(cleaned)
        return
    if isinstance(value, (int, float, bool)):
        out.append(str(value))
        return
    if isinstance(value, dict):
        title = value.get("title")
        if isinstance(title, str) and title.strip():
            out.append(f"title: {title.strip()}")
        for item in value.values():
            if len(out) >= max_parts:
                return
            _collect_json_text(item, out, max_parts)
        return
    if isinstance(value, list):
        for item in value:
            if len(out) >= max_parts:
                return
            _collect_json_text(item, out, max_parts)


def _extract_chatgpt_export_text(data) -> str | None:
    conversations: list[dict] = []
    if isinstance(data, dict) and isinstance(data.get("mapping"), dict):
        conversations = [data]
    elif isinstance(data, dict) and isinstance(data.get("conversations"), list):
        conversations = [item for item in data["conversations"] if isinstance(item, dict)]
    elif isinstance(data, list):
        if data and isinstance(data[0], dict) and isinstance(data[0].get("mapping"), dict):
            conversations = [item for item in data if isinstance(item, dict)]
        elif data and isinstance(data[0], dict) and ("role" in data[0] or "author" in data[0]):
            text = _extract_chatgpt_messages_blob(data)
            return text if text else None
    if not conversations:
        return None
    rendered: list[str] = []
    for conv in conversations:
        text = _extract_chatgpt_conversation(conv)
        if text:
            rendered.append(text)
    if not rendered:
        return None
    return "\n\n".join(rendered)


def _extract_chatgpt_conversation(conversation: dict) -> str:
    title = str(conversation.get("title") or "ChatGPT Conversation").strip()
    mapping = conversation.get("mapping")
    if not isinstance(mapping, dict):
        return ""
    items: list[tuple[float, str, str]] = []
    for node in mapping.values():
        if not isinstance(node, dict):
            continue
        message = node.get("message")
        if not isinstance(message, dict):
            continue
        role = _extract_chatgpt_role(message.get("author"))
        text = _extract_chatgpt_message_text(message.get("content"))
        if not text:
            continue
        created = message.get("create_time")
        try:
            ts = float(created) if created is not None else 0.0
        except Exception:
            ts = 0.0
        items.append((ts, role, text))
    if not items:
        return ""
    items.sort(key=lambda item: item[0])
    lines = [f"Conversation: {title}"]
    for ts, role, text in items:
        prefix = role
        if ts > 0:
            prefix = f"{role}@{datetime.utcfromtimestamp(ts).isoformat()}"
        lines.append(f"{prefix}: {text}")
    return "\n".join(lines)


def _extract_chatgpt_messages_blob(messages: list[dict]) -> str:
    lines = ["Conversation: ChatGPT Conversation"]
    seen = 0
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = _extract_chatgpt_role(message.get("author") or {"role": message.get("role")})
        text = _extract_chatgpt_message_text(message.get("content"))
        if not text and isinstance(message.get("text"), str):
            text = message["text"].strip()
        if not text:
            continue
        created = message.get("create_time")
        prefix = role
        try:
            ts = float(created) if created is not None else 0.0
        except Exception:
            ts = 0.0
        if ts > 0:
            prefix = f"{role}@{datetime.utcfromtimestamp(ts).isoformat()}"
        lines.append(f"{prefix}: {text}")
        seen += 1
    if seen == 0:
        return ""
    return "\n".join(lines)


def _extract_chatgpt_role(author) -> str:
    role = "unknown"
    if isinstance(author, dict):
        raw = author.get("role")
        if isinstance(raw, str):
            role = raw
    elif isinstance(author, str):
        role = author
    role = role.strip().lower()
    return role if role else "unknown"


def _extract_chatgpt_message_text(content) -> str:
    if isinstance(content, str):
        return _normalize_whitespace(content)
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if isinstance(parts, list):
        merged: list[str] = []
        for part in parts:
            if isinstance(part, str):
                merged.append(part)
            elif isinstance(part, dict):
                text = part.get("text")
                if isinstance(text, str):
                    merged.append(text)
        text = "\n".join(item for item in merged if item.strip())
        if text.strip():
            return _normalize_whitespace(text)
    text_value = content.get("text")
    if isinstance(text_value, str):
        return _normalize_whitespace(text_value)
    if isinstance(text_value, list):
        merged = [item for item in text_value if isinstance(item, str) and item.strip()]
        if merged:
            return _normalize_whitespace("\n".join(merged))
    return ""


def _extract_zip_text(path: Path) -> str:
    allowed = {".txt", ".md", ".json", ".html", ".htm"}
    collected: list[str] = []
    char_budget = 500_000
    try:
        with zipfile.ZipFile(path, "r") as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                ext = Path(info.filename).suffix.lower()
                if ext not in allowed:
                    continue
                if info.file_size > 2_000_000:
                    continue
                try:
                    raw_bytes = archive.read(info)
                except Exception:
                    continue
                text = raw_bytes.decode("utf-8", errors="ignore")
                if ext == ".json":
                    try:
                        data = json.loads(text)
                        chatgpt_text = _extract_chatgpt_export_text(data)
                        if chatgpt_text:
                            text = chatgpt_text
                        else:
                            parts: list[str] = []
                            _collect_json_text(data, parts, max_parts=800)
                            text = "\n".join(parts)
                    except Exception:
                        pass
                elif ext in {".html", ".htm"}:
                    text = re.sub(r"<[^>]+>", " ", text)
                cleaned = _normalize_whitespace(text)
                if not cleaned:
                    continue
                entry = f"[{info.filename}]\n{cleaned}"
                if len(entry) > char_budget:
                    entry = entry[:char_budget]
                collected.append(entry)
                char_budget -= len(entry)
                if char_budget <= 0:
                    break
    except Exception:
        return ""
    return _normalize_whitespace("\n\n".join(collected))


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
        tags = _tags_from_filename(Path(asset.original_path))
        _replace_auto_tags(session, asset.id, tags)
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
        summary = _summarize_transcript(transcript_segments, None)
        if summary:
            _upsert_summary(session, asset.id, summary, None, source="video_transcript")
        tags = _extract_tags(" ".join(segment.get("text", "") for segment in transcript_segments))
        if not tags:
            tags = _tags_from_filename(Path(asset.original_path))
        _replace_auto_tags(session, asset.id, tags)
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




STOPWORDS = {
    "der","die","das","und","oder","aber","wenn","dann","weil","wieso","warum","wie","was",
    "ein","eine","einer","eines","im","in","am","an","auf","f?r","mit","von","zu","aus",
    "ist","sind","war","waren","sein","nicht","kein","keine","als","auch","so","dass","den",
    "the","and","or","but","if","then","because","why","how","what","a","an","in","on","at",
    "for","with","from","to","of","is","are","was","were","be","not","no","as","also","that",
}


def _extract_tags(text: str, max_tags: int = 6) -> list[str]:
    tokens = re.findall(r"[A-Za-z???????][A-Za-z???????\-]{2,}", text)
    freq: dict[str, int] = {}
    for token in tokens:
        normalized = token.lower()
        if normalized in STOPWORDS:
            continue
        freq[normalized] = freq.get(normalized, 0) + 1
    ranked = sorted(freq.items(), key=lambda item: (-item[1], item[0]))
    return [word for word, _ in ranked[:max_tags]]


def _fallback_summary(text: str) -> str:
    sentences = re.split(r"(?<=[\.!?])\s+", text.strip())
    return " ".join(sentences[:2]).strip() if sentences else text.strip()[:240]


def _summarize_text(text: str, language_code: str | None) -> str:
    prompt = (
        "Fasse den folgenden Text in 2 kurzen S?tzen zusammen. "
        "Keine Aufz?hlungen, keine Extras.\n\n" + text
        if (language_code or "de").startswith("de")
        else "Summarize the following text in 2 short sentences. No bullet lists.\n\n" + text
    )
    summary = local_llm.generate_response(prompt, language_code=language_code)
    return summary or _fallback_summary(text)


def _summarize_transcript(segments: list[dict], language_code: str | None) -> str | None:
    if not segments:
        return None
    combined = " ".join(segment.get("text", "") for segment in segments if segment.get("text"))
    if not combined.strip():
        return None
    return _summarize_text(combined[:4000], language_code)


def _tags_from_filename(path: Path) -> list[str]:
    stem = path.stem.replace("_", " ").replace("-", " ")
    return _extract_tags(stem)


def _upsert_summary(session: Session, asset_id: int, summary: str, language_code: str | None, source: str) -> None:
    session.query(models.AssetSummary).filter(models.AssetSummary.asset_id == asset_id).delete()
    session.add(
        models.AssetSummary(
            asset_id=asset_id,
            summary=summary,
            language=language_code,
            source=source,
            created_at=datetime.utcnow(),
        )
    )


def _replace_auto_tags(session: Session, asset_id: int, tags: list[str]) -> None:
    session.query(models.AssetTag).filter(
        models.AssetTag.asset_id == asset_id,
        models.AssetTag.source == "auto",
    ).delete()
    for tag in tags:
        session.add(
            models.AssetTag(
                asset_id=asset_id,
                tag=tag,
                source="auto",
                created_at=datetime.utcnow(),
            )
        )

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
    try:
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
    except Exception:
        return None


def query_image_embedding(query: str) -> list[float] | None:
    if not importlib.util.find_spec("torch") or not importlib.util.find_spec("transformers"):
        return None
    try:
        torch = importlib.import_module("torch")
        transformers = importlib.import_module("transformers")
        processor = transformers.CLIPProcessor.from_pretrained("openai/clip-vit-base-patch32")
        model = transformers.CLIPModel.from_pretrained("openai/clip-vit-base-patch32")
        inputs = processor(text=[query], return_tensors="pt", padding=True)
        with torch.no_grad():
            text_features = model.get_text_features(**inputs)
        embedding = text_features[0].cpu().numpy().tolist()
        return [float(value) for value in embedding]
    except Exception:
        return None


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
