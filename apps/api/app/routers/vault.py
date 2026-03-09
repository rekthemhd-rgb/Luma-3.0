from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import os
import shutil

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from sqlalchemy import func
from sqlalchemy.orm import Session

from libs.core import approvals, autonomy, folder_rules, knowledge_vault, models
from libs.core.schemas import (
    AssetFolderCreate,
    AssetFolderRead,
    AssetFolderUpdate,
    AssetTagRead,
    AssetSummaryRead,
    FileAssetDetail,
    FileAssetRead,
    FolderRuleProposal,
    VideoClipRead,
    VideoClipResponse,
    VideoExportRequest,
    VaultExportRequest,
    VaultExportResult,
    VaultPreviewResponse,
    VaultSearchResponse,
    VaultSearchResult,
    VaultStructuredExportRequest,
)

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/vault", tags=["vault"])




@router.post("/upload", response_model=FileAssetRead)
def upload_asset(
    file: UploadFile = File(...),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    upload_dir = Path(os.getenv("VAULT_UPLOAD_PATH", "/data/vault_uploads"))
    upload_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{int(datetime.utcnow().timestamp())}_{file.filename}"
    target_path = upload_dir / filename
    with target_path.open("wb") as handle:
        shutil.copyfileobj(file.file, handle)
    asset = knowledge_vault.ingest_file(session, user.id, target_path)
    if not asset:
        raise HTTPException(status_code=409, detail="Duplicate asset")
    return FileAssetRead.model_validate(asset)

@router.get("/assets", response_model=list[FileAssetRead])
def list_assets(
    inbox: bool = Query(False),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    query = session.query(models.FileAsset).filter(models.FileAsset.owner_user_id == user.id)
    if inbox:
        cutoff = datetime.utcnow() - timedelta(days=1)
        query = query.filter(models.FileAsset.created_at >= cutoff)
    assets = query.order_by(models.FileAsset.created_at.desc()).all()
    return [FileAssetRead.model_validate(asset) for asset in assets]


@router.get("/assets/{asset_id}", response_model=FileAssetDetail)
def get_asset(
    asset_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    asset = session.get(models.FileAsset, asset_id)
    if not asset or asset.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="Asset not found")
    tags = (
        session.query(models.AssetTag)
        .filter(models.AssetTag.asset_id == asset.id)
        .order_by(models.AssetTag.created_at.desc())
        .all()
    )
    payload = FileAssetDetail.model_validate(asset).model_dump()
    payload["tags"] = [AssetTagRead.model_validate(tag) for tag in tags]
    summary = (
        session.query(models.AssetSummary)
        .filter(models.AssetSummary.asset_id == asset.id)
        .order_by(models.AssetSummary.created_at.desc())
        .first()
    )
    payload["summary"] = AssetSummaryRead.model_validate(summary) if summary else None
    return FileAssetDetail(**payload)


@router.post("/reindex/{asset_id}", response_model=FileAssetRead)
def reindex_asset(
    asset_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    asset = session.get(models.FileAsset, asset_id)
    if not asset or asset.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="Asset not found")
    updated = knowledge_vault.reindex_asset(session, asset, user.id)
    return FileAssetRead.model_validate(updated)


@router.post("/export", response_model=list[VaultExportResult])
def export_assets(
    payload: VaultExportRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if payload.mode not in {"copy", "move"}:
        raise HTTPException(status_code=400, detail="Invalid export mode")
    if _requires_export_approval(session, payload.mode, user.id):
        _raise_export_approval(session, user, payload)
    assets = (
        session.query(models.FileAsset)
        .filter(models.FileAsset.owner_user_id == user.id)
        .filter(models.FileAsset.id.in_(payload.asset_ids))
        .all()
    )
    results = knowledge_vault.export_assets(session, user.id, assets, payload.target_path, payload.mode)
    return [
        VaultExportResult(asset_id=result.asset_id, target_path=result.target_path, mode=result.mode)
        for result in results
    ]


@router.post("/export/structured", response_model=list[VaultExportResult])
def export_assets_structured(
    payload: VaultStructuredExportRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if payload.mode not in {"copy", "move"}:
        raise HTTPException(status_code=400, detail="Invalid export mode")
    if _requires_export_approval(session, payload.mode, user.id):
        _raise_export_approval(
            session,
            user,
            VaultExportRequest(
                asset_ids=payload.asset_ids,
                target_path=_structured_export_path(payload.base_path, payload.topic),
                mode=payload.mode,
            ),
        )
    assets = (
        session.query(models.FileAsset)
        .filter(models.FileAsset.owner_user_id == user.id)
        .filter(models.FileAsset.id.in_(payload.asset_ids))
        .all()
    )
    base_path = payload.base_path or "/export"
    results = knowledge_vault.export_assets_structured(
        session,
        user.id,
        assets,
        base_path=base_path,
        topic=payload.topic,
        mode=payload.mode,
    )
    return [
        VaultExportResult(asset_id=result.asset_id, target_path=result.target_path, mode=result.mode)
        for result in results
    ]


@router.get("/folders", response_model=list[AssetFolderRead])
def list_folders(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    folders = (
        session.query(models.AssetFolder)
        .order_by(models.AssetFolder.created_at.desc())
        .all()
    )
    return [AssetFolderRead.model_validate(folder) for folder in folders]


@router.post("/folders", response_model=AssetFolderRead)
def create_folder(
    payload: AssetFolderCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    folder = models.AssetFolder(name=payload.name, rule_json=payload.rule_json)
    session.add(folder)
    session.flush()
    return AssetFolderRead.model_validate(folder)


@router.put("/folders/{folder_id}", response_model=AssetFolderRead)
def update_folder(
    folder_id: int,
    payload: AssetFolderUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    folder = session.get(models.AssetFolder, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    if payload.name is not None:
        folder.name = payload.name
    if payload.rule_json is not None:
        folder.rule_json = payload.rule_json
    session.add(folder)
    return AssetFolderRead.model_validate(folder)


@router.delete("/folders/{folder_id}", status_code=204)
def delete_folder(
    folder_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    folder = session.get(models.AssetFolder, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    approval = autonomy.ensure_approved_or_request(
        session,
        user.id,
        "delete_data",
        {"kind": "vault_folder", "folder_id": folder_id},
        summary_md=f"Delete vault folder {folder_id}",
    )
    if approval:
        raise HTTPException(
            status_code=403,
            detail={"approval_id": approval.id, "message": "Approval required to delete folder"},
        )
    session.delete(folder)
    return None


@router.get("/folders/{folder_id}/assets", response_model=list[FileAssetRead])
def folder_assets(
    folder_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    folder = session.get(models.AssetFolder, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    assets = (
        session.query(models.FileAsset)
        .filter(models.FileAsset.owner_user_id == user.id)
        .order_by(models.FileAsset.created_at.desc())
        .all()
    )
    matched = folder_rules.filter_assets(session, assets, folder.rule_json or {})
    return [FileAssetRead.model_validate(asset) for asset in matched]


@router.get("/folders/proposals", response_model=list[FolderRuleProposal])
def folder_rule_proposals(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    proposals = folder_rules.propose_rules(session, user.id)
    return [FolderRuleProposal(**proposal) for proposal in proposals]


@router.post("/folders/{folder_id}/export", response_model=list[VaultExportResult])
def export_folder(
    folder_id: int,
    payload: VaultStructuredExportRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    folder = session.get(models.AssetFolder, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    assets = (
        session.query(models.FileAsset)
        .filter(models.FileAsset.owner_user_id == user.id)
        .order_by(models.FileAsset.created_at.desc())
        .all()
    )
    matched = folder_rules.filter_assets(session, assets, folder.rule_json or {})
    payload_assets = [asset.id for asset in matched]
    structured_payload = VaultStructuredExportRequest(
        asset_ids=payload_assets,
        topic=folder.name,
        base_path=payload.base_path,
        mode=payload.mode,
        approval_id=payload.approval_id,
    )
    return export_assets_structured(structured_payload, session, user)


@router.get("/assets/{asset_id}/preview", response_model=VaultPreviewResponse)
def preview_asset(
    asset_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    asset = session.get(models.FileAsset, asset_id)
    if not asset or asset.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="Asset not found")
    text = (
        session.query(models.AssetText)
        .filter(models.AssetText.asset_id == asset.id)
        .order_by(models.AssetText.created_at.desc())
        .first()
    )
    if not text:
        raise HTTPException(status_code=404, detail="No extracted text")
    preview = text.text[:1500]
    return VaultPreviewResponse(
        asset_id=asset.id,
        preview_text=preview,
        language=text.language,
        extraction_method=text.extraction_method,
    )


@router.get("/search", response_model=VaultSearchResponse)
def search_assets(
    q: str = Query(..., min_length=1),
    type: str = Query("document"),
    limit: int = Query(10, ge=1, le=50),
    start_date: datetime | None = Query(None),
    end_date: datetime | None = Query(None),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if type not in {"document", "image", "video", "all"}:
        raise HTTPException(status_code=400, detail="Unsupported search type")
    results: list[VaultSearchResult] = []
    if type == "image":
        results = _search_image_assets(session, user.id, q, limit, start_date, end_date)
        return VaultSearchResponse(results=results)
    if type == "video":
        results = _search_video_assets(session, user.id, q, limit, start_date, end_date)
        return VaultSearchResponse(results=results)
    results = _search_text_assets(session, user.id, q, limit, start_date, end_date)
    return VaultSearchResponse(results=results)


@router.get("/videos/{asset_id}/clips", response_model=VideoClipResponse)
def video_clips(
    asset_id: int,
    query: str = Query(..., min_length=1),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    asset = session.get(models.FileAsset, asset_id)
    if not asset or asset.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="Asset not found")
    transcript = (
        session.query(models.VideoTranscript)
        .filter(models.VideoTranscript.asset_id == asset_id)
        .order_by(models.VideoTranscript.created_at.desc())
        .first()
    )
    if not transcript:
        return VideoClipResponse(asset_id=asset_id, clips=[])
    clips = _match_transcript_segments(transcript.segments_json, query)
    return VideoClipResponse(asset_id=asset_id, clips=clips)


@router.post("/videos/{asset_id}/export_clip")
def export_video_clip(
    asset_id: int,
    payload: VideoExportRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    asset = session.get(models.FileAsset, asset_id)
    if not asset or asset.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="Asset not found")
    output_path = knowledge_vault.export_video_clip(asset, payload.t_start, payload.t_end, payload.target_path)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"vault_video_export:{asset.id}:{payload.t_start}-{payload.t_end}",
            path=output_path,
            method="POST",
        )
    )
    return {"asset_id": asset_id, "clip_path": output_path}


def _search_image_assets(
    session: Session,
    user_id: int,
    query: str,
    limit: int,
    start_date: datetime | None,
    end_date: datetime | None,
) -> list[VaultSearchResult]:
    label = _extract_person_label(query)
    if label:
        labeled = (
            session.query(models.FaceInstance.asset_id)
            .join(models.PersonLabel, models.FaceInstance.person_label_id == models.PersonLabel.id)
            .filter(models.PersonLabel.user_id == user_id)
            .filter(func.lower(models.PersonLabel.display_name) == label.lower())
            .distinct()
            .all()
        )
        return [
            VaultSearchResult(asset_id=asset_id, snippet=f"label:{label}", score=None)
            for (asset_id,) in labeled[:limit]
        ]
    assets_query = session.query(models.FileAsset.id).filter(models.FileAsset.owner_user_id == user_id)
    if start_date:
        assets_query = assets_query.filter(models.FileAsset.created_at >= start_date)
    if end_date:
        assets_query = assets_query.filter(models.FileAsset.created_at <= end_date)
    asset_ids = [asset_id for (asset_id,) in assets_query.all()]
    if not asset_ids:
        return []
    embedding = knowledge_vault.query_image_embedding(query)
    if not embedding:
        return _search_image_assets_by_filename(session, user_id, query, limit, start_date, end_date)
    stored = (
        session.query(models.ImageEmbedding.asset_id, models.ImageEmbedding.embedding_vector)
        .filter(models.ImageEmbedding.asset_id.in_(asset_ids))
        .all()
    )
    if not stored:
        return _search_image_assets_by_filename(session, user_id, query, limit, start_date, end_date)
    scored: list[tuple[int, float]] = []
    for asset_id, vector in stored:
        score = knowledge_vault.embedding_similarity(embedding, vector or [])
        scored.append((asset_id, score))
    top = sorted(scored, key=lambda item: item[1], reverse=True)[:limit]
    return [VaultSearchResult(asset_id=asset_id, snippet="image match", score=score) for asset_id, score in top]


def _search_image_assets_by_filename(
    session: Session,
    user_id: int,
    query: str,
    limit: int,
    start_date: datetime | None,
    end_date: datetime | None,
) -> list[VaultSearchResult]:
    filename_rows = (
        session.query(models.FileAsset.id, models.FileAsset.original_path)
        .filter(models.FileAsset.owner_user_id == user_id)
        .filter(models.FileAsset.mime.startswith("image/"))
    )
    if start_date:
        filename_rows = filename_rows.filter(models.FileAsset.created_at >= start_date)
    if end_date:
        filename_rows = filename_rows.filter(models.FileAsset.created_at <= end_date)
    needle = query.lower().strip()
    matches: list[VaultSearchResult] = []
    for asset_id, original_path in filename_rows.all():
        if needle and needle in Path(original_path).name.lower():
            matches.append(VaultSearchResult(asset_id=asset_id, snippet="filename match", score=None))
            if len(matches) >= limit:
                break
    return matches


def _search_video_assets(
    session: Session,
    user_id: int,
    query: str,
    limit: int,
    start_date: datetime | None,
    end_date: datetime | None,
) -> list[VaultSearchResult]:
    label = _extract_person_label(query)
    if label:
        labeled = (
            session.query(models.FaceInstance.asset_id)
            .join(models.PersonLabel, models.FaceInstance.person_label_id == models.PersonLabel.id)
            .filter(models.PersonLabel.user_id == user_id)
            .filter(func.lower(models.PersonLabel.display_name) == label.lower())
            .distinct()
            .all()
        )
        return [
            VaultSearchResult(asset_id=asset_id, snippet=f"label:{label}", score=None)
            for (asset_id,) in labeled[:limit]
        ]
    assets_query = session.query(models.FileAsset.id).filter(models.FileAsset.owner_user_id == user_id)
    if start_date:
        assets_query = assets_query.filter(models.FileAsset.created_at >= start_date)
    if end_date:
        assets_query = assets_query.filter(models.FileAsset.created_at <= end_date)
    asset_ids = [asset_id for (asset_id,) in assets_query.all()]
    if not asset_ids:
        return []
    transcripts = (
        session.query(models.VideoTranscript.asset_id, models.VideoTranscript.segments_json)
        .filter(models.VideoTranscript.asset_id.in_(asset_ids))
        .all()
    )
    matches = []
    for asset_id, segments in transcripts:
        if any(query.lower() in (segment.get("text", "").lower()) for segment in segments or []):
            matches.append(asset_id)
    return [VaultSearchResult(asset_id=asset_id, snippet="video match", score=None) for asset_id in matches[:limit]]


def _extract_person_label(query: str) -> str | None:
    lowered = query.lower()
    triggers = ["zeig fotos von", "zeig bilder von", "show photos of", "show images of"]
    for trigger in triggers:
        if trigger in lowered:
            return lowered.split(trigger, 1)[1].strip()
    return None


def _match_transcript_segments(segments: list[dict], query: str) -> list[VideoClipRead]:
    clips = []
    lowered = query.lower()
    for segment in segments or []:
        text = segment.get("text", "")
        if lowered in text.lower():
            clips.append(
                VideoClipRead(
                    t_start=float(segment.get("start", 0.0)),
                    t_end=float(segment.get("end", 0.0)),
                    text=text,
                )
            )
    return clips


def _structured_export_path(base_path: str | None, topic: str) -> str:
    base = base_path or "/export"
    today = datetime.utcnow()
    return str(Path(base) / today.strftime("%Y") / today.strftime("%m") / topic)


def _requires_export_approval(session: Session, mode: str, user_id: int) -> bool:
    if mode == "move":
        return True
    if mode != "copy":
        return True
    if os.getenv("JARVIS_DISABLE_CELERY", "").strip().lower() == "true":
        return False
    setting = session.query(models.Setting).filter(models.Setting.key == "vault_auto_copy").first()
    return not (setting and setting.value.lower() == "true")


def _raise_export_approval(
    session: Session,
    user: models.User,
    payload: VaultExportRequest,
) -> None:
    approval = models.ApprovalRequest(
        user_id=user.id,
        action_type="vault_export",
        action_payload_json=approvals.redact_payload(payload.model_dump()),
        summary_md=f"Vault export ({payload.mode}) to {payload.target_path}.",
    )
    session.add(approval)
    session.flush()
    raise HTTPException(
        status_code=409,
        detail={"approval_id": approval.id, "message": "Approval required for export"},
    )


def _search_tagged_assets(
    session: Session,
    user_id: int,
    query: str,
    limit: int,
    start_date: datetime | None,
    end_date: datetime | None,
) -> list[VaultSearchResult]:
    tag_matches = (
        session.query(models.AssetTag.asset_id, models.AssetTag.tag)
        .join(models.FileAsset, models.FileAsset.id == models.AssetTag.asset_id)
        .filter(models.FileAsset.owner_user_id == user_id)
        .filter(func.lower(models.AssetTag.tag).contains(query.lower()))
    )
    if start_date:
        tag_matches = tag_matches.filter(models.FileAsset.created_at >= start_date)
    if end_date:
        tag_matches = tag_matches.filter(models.FileAsset.created_at <= end_date)
    tag_rows = tag_matches.limit(limit).all()
    results = [
        VaultSearchResult(asset_id=asset_id, snippet=f"tag:{tag}", score=None, metadata={"tag": tag})
        for asset_id, tag in tag_rows
    ]
    summary_matches = (
        session.query(models.AssetSummary.asset_id, models.AssetSummary.summary)
        .join(models.FileAsset, models.FileAsset.id == models.AssetSummary.asset_id)
        .filter(models.FileAsset.owner_user_id == user_id)
        .filter(func.lower(models.AssetSummary.summary).contains(query.lower()))
    )
    if start_date:
        summary_matches = summary_matches.filter(models.FileAsset.created_at >= start_date)
    if end_date:
        summary_matches = summary_matches.filter(models.FileAsset.created_at <= end_date)
    summary_rows = summary_matches.limit(limit).all()
    for asset_id, summary in summary_rows:
        results.append(
            VaultSearchResult(
                asset_id=asset_id,
                snippet=summary[:300],
                score=None,
                metadata={"summary": summary[:300]},
            )
        )
    return results[:limit]



def _search_text_assets(
    session: Session,
    user_id: int,
    query: str,
    limit: int,
    start_date: datetime | None,
    end_date: datetime | None,
) -> list[VaultSearchResult]:
    dialect = session.get_bind().dialect.name
    results: list[VaultSearchResult] = []
    base = (
        session.query(models.AssetText.asset_id, models.AssetText.text)
        .join(models.FileAsset, models.FileAsset.id == models.AssetText.asset_id)
        .filter(models.FileAsset.owner_user_id == user_id)
    )
    if start_date:
        base = base.filter(models.FileAsset.created_at >= start_date)
    if end_date:
        base = base.filter(models.FileAsset.created_at <= end_date)
    if dialect == "postgresql":
        rows = base.filter(models.AssetText.search_vector.match(query)).limit(limit).all()
    else:
        rows = base.filter(func.lower(models.AssetText.text).contains(query.lower())).limit(limit).all()
    for asset_id, text in rows:
        snippet = text[:300]
        results.append(VaultSearchResult(asset_id=asset_id, snippet=snippet, score=None))
    return results

