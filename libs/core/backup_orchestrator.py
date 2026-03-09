from __future__ import annotations

import argparse
import gzip
import json
import os
import shutil
import subprocess
import tarfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import approvals, models
from .database import get_session


DEFAULT_BACKUP_DIR = "/backups"
DEFAULT_OBJECT_STORE = "/data/object_store"


@dataclass
class BackupResult:
    backup_id: str
    path: Path
    metadata: dict


def run_backup(session, user_id: int) -> models.BackupSnapshot:
    backup_root = Path(os.getenv("BACKUP_DIR", DEFAULT_BACKUP_DIR))
    backup_root.mkdir(parents=True, exist_ok=True)
    retention_limit = int(os.getenv("BACKUP_RETENTION_LIMIT", "5"))

    backup_id = _build_backup_id()
    snapshot_dir = backup_root / backup_id
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    postgres_path = snapshot_dir / "postgres.sql.gz"
    object_store_path = snapshot_dir / "object_store.tar.gz"
    config_path = snapshot_dir / "config.json"

    metadata = {
        "backup_id": backup_id,
        "created_at": datetime.utcnow().isoformat(),
        "postgres_path": str(postgres_path),
        "object_store_path": str(object_store_path),
        "config_path": str(config_path),
    }

    _run_pg_dump(postgres_path)
    object_metadata = _snapshot_object_store(object_store_path)
    metadata.update(object_metadata)
    _export_config(session, user_id, config_path)

    snapshot = models.BackupSnapshot(
        user_id=user_id,
        backup_id=backup_id,
        path=str(snapshot_dir),
        metadata_json=metadata,
        created_at=datetime.utcnow(),
    )
    session.add(snapshot)
    session.flush()

    _apply_rotation(session, user_id, retention_limit, backup_root)
    return snapshot


def list_backups(session, user_id: int) -> list[models.BackupSnapshot]:
    return (
        session.query(models.BackupSnapshot)
        .filter(models.BackupSnapshot.user_id == user_id)
        .order_by(models.BackupSnapshot.created_at.desc())
        .all()
    )


def restore_backup(session, user_id: int, backup_id: str) -> models.BackupSnapshot:
    snapshot = (
        session.query(models.BackupSnapshot)
        .filter(
            models.BackupSnapshot.user_id == user_id,
            models.BackupSnapshot.backup_id == backup_id,
        )
        .first()
    )
    if not snapshot:
        raise ValueError("Backup not found")
    snapshot_dir = Path(snapshot.path)
    postgres_path = snapshot_dir / "postgres.sql.gz"
    object_store_path = snapshot_dir / "object_store.tar.gz"
    config_path = snapshot_dir / "config.json"

    _restore_pg_dump(postgres_path)
    _restore_object_store(object_store_path)
    _restore_config(session, config_path)
    return snapshot


def _build_backup_id() -> str:
    timestamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    return f"backup_{timestamp}"


def _run_pg_dump(output_path: Path) -> None:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise ValueError("DATABASE_URL is required")
    with subprocess.Popen(
        ["pg_dump", database_url],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        stdout, stderr = proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(stderr.decode("utf-8") or "pg_dump failed")
        with gzip.open(output_path, "wb") as handle:
            handle.write(stdout)


def _restore_pg_dump(backup_path: Path) -> None:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise ValueError("DATABASE_URL is required")
    if not backup_path.exists():
        raise FileNotFoundError(f"Backup file missing: {backup_path}")
    with gzip.open(backup_path, "rb") as handle:
        process = subprocess.run(
            ["psql", database_url],
            input=handle.read(),
            capture_output=True,
        )
    if process.returncode != 0:
        raise RuntimeError(process.stderr.decode("utf-8") or "psql restore failed")


def _snapshot_object_store(output_path: Path) -> dict:
    object_store = Path(os.getenv("VAULT_OBJECT_STORE_PATH", DEFAULT_OBJECT_STORE))
    if not object_store.exists():
        with tarfile.open(output_path, "w:gz"):
            pass
        return {"object_store_missing": True}
    with tarfile.open(output_path, "w:gz") as tar:
        tar.add(object_store, arcname="object_store")
    return {"object_store_missing": False}


def _restore_object_store(archive_path: Path) -> None:
    object_store = Path(os.getenv("VAULT_OBJECT_STORE_PATH", DEFAULT_OBJECT_STORE))
    object_store.mkdir(parents=True, exist_ok=True)
    if not archive_path.exists():
        return
    with tarfile.open(archive_path, "r:gz") as tar:
        tar.extractall(path=object_store.parent)


def _export_config(session, user_id: int, output_path: Path) -> None:
    settings = session.query(models.Setting).all()
    payload = {
        "exported_at": datetime.utcnow().isoformat(),
        "user_id": user_id,
        "settings": {item.key: item.value for item in settings},
    }
    sanitized = approvals.redact_payload(payload)
    output_path.write_text(json.dumps(sanitized, indent=2), encoding="utf-8")


def _restore_config(session, config_path: Path) -> None:
    if not config_path.exists():
        return
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    settings = payload.get("settings", {})
    for key, value in settings.items():
        setting = session.query(models.Setting).filter(models.Setting.key == key).first()
        if setting:
            setting.value = value
            session.add(setting)
        else:
            session.add(models.Setting(key=key, value=value))


def _apply_rotation(session, user_id: int, retention_limit: int, backup_root: Path) -> None:
    if retention_limit <= 0:
        return
    snapshots = (
        session.query(models.BackupSnapshot)
        .filter(models.BackupSnapshot.user_id == user_id)
        .order_by(models.BackupSnapshot.created_at.desc())
        .all()
    )
    if len(snapshots) <= retention_limit:
        return
    to_remove = snapshots[retention_limit:]
    for snapshot in to_remove:
        snapshot_dir = Path(snapshot.path)
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir)
        session.delete(snapshot)
    session.flush()


def _handle_cli() -> int:
    parser = argparse.ArgumentParser(description="Jarvis backup orchestrator")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("run")
    subparsers.add_parser("list")
    restore_parser = subparsers.add_parser("restore")
    restore_parser.add_argument("backup_id")
    args = parser.parse_args()

    with get_session() as session:
        user_id = int(os.getenv("BACKUP_USER_ID", "1"))
        if args.command == "run":
            snapshot = run_backup(session, user_id)
            print(snapshot.backup_id)
            return 0
        if args.command == "list":
            snapshots = list_backups(session, user_id)
            for item in snapshots:
                print(f"{item.backup_id} {item.created_at}")
            return 0
        if args.command == "restore":
            restore_backup(session, user_id, args.backup_id)
            print(f"restored {args.backup_id}")
            return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(_handle_cli())

