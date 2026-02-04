from __future__ import annotations

from collections import Counter
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path
from typing import Iterable

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import models


def matches_rule(session: Session, asset: models.FileAsset, rule_json: dict) -> bool:
    if not rule_json:
        return False
    if not _match_mime(asset, rule_json.get("mime_types")):
        return False
    if not _match_source_path(asset, rule_json.get("source_path_patterns")):
        return False
    if not _match_date_range(asset, rule_json.get("date_range")):
        return False
    if not _match_keywords(session, asset, rule_json.get("contains_keywords")):
        return False
    if not _match_tags(session, asset, rule_json.get("tags")):
        return False
    if not _match_person_label(session, asset, rule_json.get("person_label")):
        return False
    return True


def filter_assets(
    session: Session,
    assets: Iterable[models.FileAsset],
    rule_json: dict,
) -> list[models.FileAsset]:
    return [asset for asset in assets if matches_rule(session, asset, rule_json)]


def propose_rules(session: Session, user_id: int, limit: int = 5) -> list[dict]:
    proposals: list[dict] = []
    proposals.extend(_propose_from_tags(session, user_id, limit))
    proposals.extend(_propose_from_mime(session, user_id, limit))
    proposals.extend(_propose_from_people(session, user_id, limit))
    proposals.extend(_propose_from_paths(session, user_id, limit))
    seen = set()
    unique = []
    for proposal in proposals:
        key = (proposal["name"], str(proposal["rule_json"]))
        if key in seen:
            continue
        seen.add(key)
        unique.append(proposal)
    return unique[:limit]


def propose_rules_for_assets(
    session: Session,
    assets: Iterable[models.FileAsset],
    limit: int = 5,
) -> list[dict]:
    asset_list = list(assets)
    if not asset_list:
        return []
    asset_ids = [asset.id for asset in asset_list]
    tag_rows = (
        session.query(models.AssetTag.tag, func.count(models.AssetTag.id))
        .filter(models.AssetTag.asset_id.in_(asset_ids))
        .group_by(models.AssetTag.tag)
        .order_by(func.count(models.AssetTag.id).desc())
        .limit(limit)
        .all()
    )
    tag_proposals = [
        {
            "name": f"Tag {tag}",
            "rule_json": {"tags": [tag]},
            "reason": f"Tagged {count} assets in this folder.",
        }
        for tag, count in tag_rows
    ]
    label_rows = (
        session.query(models.PersonLabel.display_name, func.count(models.FaceInstance.id))
        .join(models.FaceInstance, models.FaceInstance.person_label_id == models.PersonLabel.id)
        .filter(models.FaceInstance.asset_id.in_(asset_ids))
        .group_by(models.PersonLabel.display_name)
        .order_by(func.count(models.FaceInstance.id).desc())
        .limit(limit)
        .all()
    )
    label_proposals = [
        {
            "name": f"Person {display_name}",
            "rule_json": {"person_label": display_name},
            "reason": f"{count} assets mention {display_name}.",
        }
        for display_name, count in label_rows
    ]
    mime_rows = (
        session.query(models.FileAsset.mime, func.count(models.FileAsset.id))
        .filter(models.FileAsset.id.in_(asset_ids))
        .group_by(models.FileAsset.mime)
        .order_by(func.count(models.FileAsset.id).desc())
        .limit(limit)
        .all()
    )
    mime_proposals = [
        {
            "name": f"{mime} Assets",
            "rule_json": {"mime_types": [mime]},
            "reason": f"{count} assets share mime {mime}.",
        }
        for mime, count in mime_rows
    ]
    proposals = tag_proposals + label_proposals + mime_proposals
    seen = set()
    unique = []
    for proposal in proposals:
        key = (proposal["name"], str(proposal["rule_json"]))
        if key in seen:
            continue
        seen.add(key)
        unique.append(proposal)
    return unique[:limit]


def _match_mime(asset: models.FileAsset, mime_types: list[str] | None) -> bool:
    if not mime_types:
        return True
    asset_mime = asset.mime.lower()
    for mime in mime_types:
        if mime.endswith("/"):
            if asset_mime.startswith(mime.lower()):
                return True
        elif asset_mime == mime.lower():
            return True
    return False


def _match_keywords(session: Session, asset: models.FileAsset, keywords: list[str] | None) -> bool:
    if not keywords:
        return True
    text = (
        session.query(models.AssetText.text)
        .filter(models.AssetText.asset_id == asset.id)
        .order_by(models.AssetText.created_at.desc())
        .first()
    )
    if not text:
        return False
    haystack = (text[0] or "").lower()
    return all(keyword.lower() in haystack for keyword in keywords)


def _match_tags(session: Session, asset: models.FileAsset, tags: list[str] | None) -> bool:
    if not tags:
        return True
    asset_tags = (
        session.query(models.AssetTag.tag)
        .filter(models.AssetTag.asset_id == asset.id)
        .all()
    )
    tag_set = {tag for (tag,) in asset_tags}
    return set(tags).issubset(tag_set)


def _match_person_label(session: Session, asset: models.FileAsset, person_label: str | list[str] | None) -> bool:
    if not person_label:
        return True
    labels = person_label if isinstance(person_label, list) else [person_label]
    label_set = {label.lower() for label in labels}
    matches = (
        session.query(models.PersonLabel.display_name)
        .join(models.FaceInstance, models.FaceInstance.person_label_id == models.PersonLabel.id)
        .filter(models.FaceInstance.asset_id == asset.id)
        .all()
    )
    return any(display_name.lower() in label_set for (display_name,) in matches)


def _match_date_range(asset: models.FileAsset, date_range: dict | None) -> bool:
    if not date_range:
        return True
    start = _parse_date(date_range.get("start"))
    end = _parse_date(date_range.get("end"))
    if start and asset.created_at < start:
        return False
    if end and asset.created_at > end:
        return False
    return True


def _match_source_path(asset: models.FileAsset, patterns: list[str] | None) -> bool:
    if not patterns:
        return True
    candidates = [asset.original_path, asset.stored_path]
    for pattern in patterns:
        for candidate in candidates:
            if candidate and fnmatch(candidate, pattern):
                return True
    return False


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return datetime.fromisoformat(f"{value}T00:00:00")


def _propose_from_tags(session: Session, user_id: int, limit: int) -> list[dict]:
    rows = (
        session.query(models.AssetTag.tag, func.count(models.AssetTag.id))
        .join(models.FileAsset, models.FileAsset.id == models.AssetTag.asset_id)
        .filter(models.FileAsset.owner_user_id == user_id)
        .group_by(models.AssetTag.tag)
        .order_by(func.count(models.AssetTag.id).desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "name": f"Tag {tag}",
            "rule_json": {"tags": [tag]},
            "reason": f"Tagged {count} assets.",
        }
        for tag, count in rows
    ]


def _propose_from_mime(session: Session, user_id: int, limit: int) -> list[dict]:
    rows = (
        session.query(models.FileAsset.mime, func.count(models.FileAsset.id))
        .filter(models.FileAsset.owner_user_id == user_id)
        .group_by(models.FileAsset.mime)
        .order_by(func.count(models.FileAsset.id).desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "name": f"{mime} Assets",
            "rule_json": {"mime_types": [mime]},
            "reason": f"{count} assets share mime {mime}.",
        }
        for mime, count in rows
    ]


def _propose_from_people(session: Session, user_id: int, limit: int) -> list[dict]:
    rows = (
        session.query(models.PersonLabel.display_name, func.count(models.FaceInstance.id))
        .join(models.FaceInstance, models.FaceInstance.person_label_id == models.PersonLabel.id)
        .filter(models.PersonLabel.user_id == user_id)
        .group_by(models.PersonLabel.display_name)
        .order_by(func.count(models.FaceInstance.id).desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "name": f"Person {display_name}",
            "rule_json": {"person_label": display_name},
            "reason": f"{count} assets mention {display_name}.",
        }
        for display_name, count in rows
    ]


def _propose_from_paths(session: Session, user_id: int, limit: int) -> list[dict]:
    assets = (
        session.query(models.FileAsset.original_path)
        .filter(models.FileAsset.owner_user_id == user_id)
        .all()
    )
    counter: Counter[str] = Counter()
    for (path_str,) in assets:
        if not path_str:
            continue
        path = Path(path_str)
        if len(path.parts) > 1:
            counter[str(path.parent)] += 1
    most_common = counter.most_common(limit)
    return [
        {
            "name": f"Path {Path(path).name or path}",
            "rule_json": {"source_path_patterns": [f"{path}/*"]},
            "reason": f"{count} assets stored under {path}.",
        }
        for path, count in most_common
    ]
