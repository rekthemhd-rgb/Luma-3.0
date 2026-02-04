from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from . import knowledge_vault, models


@dataclass
class ExportedItem:
    result_id: str
    target_path: str
    mode: str


def parse_result_id(result_id: str) -> tuple[str, int]:
    if ":" not in result_id:
        raise ValueError("Invalid result id format")
    collection, raw_id = result_id.split(":", 1)
    if not raw_id.isdigit():
        raise ValueError("Invalid result id format")
    return collection, int(raw_id)


def export_results(
    session: Session,
    user: models.User,
    result_ids: list[str],
    target_path: str,
    mode: str,
) -> list[ExportedItem]:
    supported_modes = {"copy", "move", "delete"}
    if mode not in supported_modes:
        raise ValueError("Unsupported export mode")

    grouped: dict[str, list[int]] = {}
    for result_id in result_ids:
        collection, item_id = parse_result_id(result_id)
        grouped.setdefault(collection, []).append(item_id)

    non_vault_collections = {key for key in grouped.keys() if key != "vault"}
    if mode in {"move", "delete"} and non_vault_collections:
        raise ValueError("Move/delete supported only for vault assets")

    exports: list[ExportedItem] = []
    if "vault" in grouped:
        asset_ids = grouped["vault"]
        assets = (
            session.query(models.FileAsset)
            .filter(models.FileAsset.owner_user_id == user.id)
            .filter(models.FileAsset.id.in_(asset_ids))
            .all()
        )
        if mode == "delete":
            for asset in assets:
                stored = Path(asset.stored_path)
                if stored.exists():
                    stored.unlink()
                session.delete(asset)
                exports.append(ExportedItem(result_id=f"vault:{asset.id}", target_path="", mode=mode))
        else:
            results = knowledge_vault.export_assets(session, user.id, assets, target_path, mode)
            for result in results:
                exports.append(
                    ExportedItem(
                        result_id=f"vault:{result.asset_id}",
                        target_path=result.target_path,
                        mode=result.mode,
                    )
                )

    if non_vault_collections:
        destination = Path(target_path)
        destination.mkdir(parents=True, exist_ok=True)
        _export_memory(session, user, grouped.get("memory", []), destination, exports)
        _export_conversations(session, user, grouped.get("conversation", []), destination, exports)
        _export_projects(session, user, grouped.get("project", []), destination, exports)
        _export_tickets(session, user, grouped.get("ticket", []), destination, exports)

    return exports


def _export_memory(
    session: Session,
    user: models.User,
    item_ids: list[int],
    destination: Path,
    exports: list[ExportedItem],
) -> None:
    if not item_ids:
        return
    memories = (
        session.query(models.MemoryItem)
        .filter(models.MemoryItem.user_id == user.id)
        .filter(models.MemoryItem.id.in_(item_ids))
        .all()
    )
    for memory in memories:
        path = destination / f"memory-{memory.id}.md"
        content = "\n".join(
            [
                f"# Memory {memory.id}",
                "",
                memory.content,
                "",
                f"Tags: {', '.join(memory.tags or [])}",
                f"Source: {memory.source or ''}",
                f"Created: {memory.created_at.isoformat()}",
            ]
        )
        path.write_text(content)
        exports.append(ExportedItem(result_id=f"memory:{memory.id}", target_path=str(path), mode="copy"))


def _export_conversations(
    session: Session,
    user: models.User,
    item_ids: list[int],
    destination: Path,
    exports: list[ExportedItem],
) -> None:
    if not item_ids:
        return
    summaries = (
        session.query(models.ConversationSummary)
        .join(models.ConversationSession, models.ConversationSummary.session_id == models.ConversationSession.id)
        .filter(models.ConversationSession.user_id == user.id)
        .filter(models.ConversationSummary.id.in_(item_ids))
        .all()
    )
    for summary in summaries:
        path = destination / f"conversation-{summary.id}.md"
        content = "\n".join(
            [
                f"# Conversation Summary {summary.id}",
                "",
                summary.summary_md,
                "",
                f"Decisions: {summary.decisions_json}",
                f"Actions: {summary.actions_json}",
                f"Follow Ups: {summary.follow_ups_json}",
            ]
        )
        path.write_text(content)
        exports.append(ExportedItem(result_id=f"conversation:{summary.id}", target_path=str(path), mode="copy"))


def _export_projects(
    session: Session,
    user: models.User,
    item_ids: list[int],
    destination: Path,
    exports: list[ExportedItem],
) -> None:
    if not item_ids:
        return
    projects = (
        session.query(models.ProjectContext)
        .filter(models.ProjectContext.user_id == user.id)
        .filter(models.ProjectContext.id.in_(item_ids))
        .all()
    )
    for project in projects:
        path = destination / f"project-{project.id}.md"
        content = "\n".join(
            [
                f"# Project {project.name}",
                "",
                project.summary or "",
                "",
                f"Stakeholders: {', '.join(project.stakeholders_json or [])}",
                f"Commitments: {', '.join(project.commitments_json or [])}",
                f"Open Questions: {', '.join(project.open_questions_json or [])}",
                f"Next Actions: {', '.join(project.next_actions_json or [])}",
                f"Updated: {project.updated_at.isoformat()}",
            ]
        )
        path.write_text(content)
        exports.append(ExportedItem(result_id=f"project:{project.id}", target_path=str(path), mode="copy"))


def _export_tickets(
    session: Session,
    user: models.User,
    item_ids: list[int],
    destination: Path,
    exports: list[ExportedItem],
) -> None:
    if not item_ids:
        return
    tickets = (
        session.query(models.DevTicket)
        .join(models.ImprovementRequest, models.DevTicket.improvement_id == models.ImprovementRequest.id)
        .filter(models.ImprovementRequest.user_id == user.id)
        .filter(models.DevTicket.id.in_(item_ids))
        .all()
    )
    for ticket in tickets:
        path = destination / f"ticket-{ticket.id}.md"
        content = "\n".join(
            [
                f"# Ticket {ticket.id}: {ticket.title}",
                "",
                ticket.acceptance_criteria_md,
                "",
                "Definition of Done:",
                ticket.dod_checklist_md,
                "",
                f"Status: {ticket.status.value}",
                f"Updated: {ticket.updated_at.isoformat()}",
            ]
        )
        path.write_text(content)
        exports.append(ExportedItem(result_id=f"ticket:{ticket.id}", target_path=str(path), mode="copy"))
