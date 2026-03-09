from __future__ import annotations

import re
from typing import Iterable


def extract_entities(text: str) -> list[dict]:
    text = (text or "").replace("\\n", "\n")
    candidates: list[dict] = []
    candidates.extend(_extract_project_tags(text))
    candidates.extend(_extract_document_references(text))
    candidates.extend(_extract_tasks(text))
    candidates.extend(_extract_decisions(text))
    candidates.extend(_extract_people(text))
    return _dedupe(candidates)


def _extract_project_tags(text: str) -> list[dict]:
    tags = {match.lstrip("#") for match in re.findall(r"#([A-Za-z][A-Za-z0-9_-]+)", text)}
    return [
        _entity("ProjectTag", tag, reason="Hashtag mention")
        for tag in sorted(tags)
    ]


def _extract_document_references(text: str) -> list[dict]:
    pattern = r"\b[\w\-]+\.(pdf|docx|pptx|xlsx|txt|md)\b"
    refs = {match.group(0) for match in re.finditer(pattern, text, re.IGNORECASE)}
    return [_entity("DocumentReference", ref, reason="Filename mention") for ref in sorted(refs)]


def _extract_tasks(text: str) -> list[dict]:
    tasks = set()
    for line in text.splitlines():
        lower = line.lower()
        if lower.strip().startswith(("todo:", "to-do:", "action item:", "task:")):
            tasks.add(line.split(":", 1)[1].strip() or line.strip())
    return [_entity("Task", task, reason="Task line") for task in sorted(tasks)]


def _extract_decisions(text: str) -> list[dict]:
    decisions = set()
    for line in text.splitlines():
        lower = line.lower()
        if "decision" in lower or "decided" in lower:
            decisions.add(line.strip())
    return [_entity("Decision", decision, reason="Decision mention") for decision in sorted(decisions)]


def _extract_people(text: str) -> list[dict]:
    names = set()
    for match in re.finditer(r"\b[A-Z][a-z]+\b", text):
        token = match.group(0)
        if token.lower() in {"jarvis", "ich"}:
            continue
        names.add(token)
    return [_entity("Person", name, reason="Capitalized name") for name in sorted(names)]


def _entity(entity_type: str, name: str, reason: str) -> dict:
    return {
        "id": f"{entity_type}:{name}",
        "type": entity_type,
        "name": name,
        "reason": reason,
        "status": "pending",
    }


def _dedupe(entities: Iterable[dict]) -> list[dict]:
    seen = set()
    output = []
    for entity in entities:
        if entity["id"] in seen:
            continue
        seen.add(entity["id"])
        output.append(entity)
    return output

