from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from sqlalchemy import or_, func

from . import local_llm, models

PROFILE_KEYS = [
    "core_projects_json",
    "short_term_goals_json",
    "long_term_goals_json",
    "risk_profile_json",
    "decision_style_json",
    "productivity_pattern_json",
    "recurring_issues_json",
    "preferred_communication_style_json",
    "blindspots_json",
]

DEFAULT_PROFILE = {
    "core_projects_json": [],
    "short_term_goals_json": [],
    "long_term_goals_json": [],
    "risk_profile_json": {},
    "decision_style_json": {},
    "productivity_pattern_json": {},
    "recurring_issues_json": [],
    "preferred_communication_style_json": {},
    "blindspots_json": [],
    "summary_json": {},
    "update_timestamp": None,
}


def get_profile(session: Session, user_id: int) -> dict[str, Any]:
    profile = dict(DEFAULT_PROFILE)
    for key in PROFILE_KEYS:
        profile[key] = _load_json(session, _field_key(user_id, key), profile[key])
    profile["summary_json"] = _load_json(session, _summary_key(user_id), {})
    profile["update_timestamp"] = _load_text(session, _updated_key(user_id))
    return _normalize_profile_shape(profile)


def patch_profile(session: Session, user_id: int, updates: dict[str, Any]) -> dict[str, Any]:
    for key, value in updates.items():
        if key not in PROFILE_KEYS:
            continue
        _save_json(session, _field_key(user_id, key), value)
    _save_text(session, _updated_key(user_id), datetime.utcnow().isoformat() + "Z")
    refresh = get_profile(session, user_id)
    refresh["summary_json"] = generate_summary(refresh)
    _save_json(session, _summary_key(user_id), refresh["summary_json"])
    return refresh


def onboarding_questions() -> list[dict[str, Any]]:
    return [
        {
            "id": "work_projects",
            "module": "work_projects",
            "order": 1,
            "question": "Nenne deine 1 bis 3 wichtigsten Projekte, jeweils mit dem konkreten Ergebnis bis zu einem Datum.",
            "answer_type": "list",
            "target_field": "core_projects_json",
        },
        {
            "id": "work_success",
            "module": "work_projects",
            "order": 2,
            "question": "Woran erkennst du in 14 Tagen messbar, dass Projekt 1 auf Kurs ist?",
            "answer_type": "map",
            "target_field": "short_term_goals_json",
        },
        {
            "id": "work_struggles",
            "module": "work_projects",
            "order": 3,
            "question": "Was blockiert dich dabei aktuell am staerksten?",
            "answer_type": "list",
            "target_field": "recurring_issues_json",
        },
        {
            "id": "decision_speed_precision",
            "module": "decision_style",
            "order": 4,
            "question": "Wenn Daten unvollstaendig sind: lieber eine schnelle 80%-Entscheidung oder auf 95% Sicherheit warten?",
            "answer_type": "choice",
            "target_field": "decision_style_json",
        },
        {
            "id": "decision_risk",
            "module": "decision_style",
            "order": 5,
            "question": "Welchen maximalen Rueckschlag pro Monat akzeptierst du ohne Stress (z. B. in Prozent oder Euro)?",
            "answer_type": "choice",
            "target_field": "risk_profile_json",
        },
        {
            "id": "decision_regret",
            "module": "decision_style",
            "order": 6,
            "question": "Was belastet dich mehr: verpasste Chancen oder falsche Entscheidungen?",
            "answer_type": "choice",
            "target_field": "decision_style_json",
        },
        {
            "id": "productivity_peak",
            "module": "productivity",
            "order": 7,
            "question": "In welchem Zeitfenster arbeitest du am schaerfsten (z. B. 08-11 Uhr)?",
            "answer_type": "text",
            "target_field": "productivity_pattern_json",
        },
        {
            "id": "productivity_distractions",
            "module": "productivity",
            "order": 8,
            "question": "Was reisst dich im Alltag am haeufigsten aus dem Fokus?",
            "answer_type": "list",
            "target_field": "productivity_pattern_json",
        },
        {
            "id": "productivity_procrastination",
            "module": "productivity",
            "order": 9,
            "question": "Welche Aufgabe schiebst du regelmaessig auf, obwohl sie wichtig ist?",
            "answer_type": "list",
            "target_field": "productivity_pattern_json",
        },
        {
            "id": "blindspots_repeated_mistakes",
            "module": "blindspots",
            "order": 10,
            "question": "Welchen wiederkehrenden Fehler willst du als Erstes abstellen?",
            "answer_type": "list",
            "target_field": "blindspots_json",
        },
        {
            "id": "blindspots_emotional",
            "module": "blindspots",
            "order": 11,
            "question": "In welchen Situationen reagierst du manchmal zu schnell emotional?",
            "answer_type": "text",
            "target_field": "blindspots_json",
        },
        {
            "id": "blindspots_overestimate",
            "module": "blindspots",
            "order": 12,
            "question": "Wobei ueberschaetzt du dich am ehesten: Zeit, Fokus oder Risiko?",
            "answer_type": "text",
            "target_field": "blindspots_json",
        },
    ]


def bootstrap_from_chatgpt_assets(
    session: Session,
    user_id: int,
    *,
    max_assets: int = 20,
    max_chars: int = 120_000,
) -> dict[str, Any]:
    query = (
        session.query(models.AssetText.text, models.FileAsset.original_path)
        .join(models.FileAsset, models.AssetText.asset_id == models.FileAsset.id)
        .filter(models.FileAsset.owner_user_id == user_id)
        .filter(
            or_(
                func.lower(models.FileAsset.original_path).like("%chatgpt%"),
                func.lower(models.FileAsset.original_path).like("%conversation%"),
                models.AssetText.text.like("Conversation:%"),
            )
        )
        .order_by(models.AssetText.created_at.desc())
        .limit(max(1, min(max_assets, 100)))
    )
    rows = query.all()
    snippets: list[str] = []
    for text, path in rows:
        if not text:
            continue
        clean = str(text).strip()
        if not clean:
            continue
        snippets.append(f"### SOURCE: {path}\n{clean}")
        if sum(len(item) for item in snippets) >= max_chars:
            break
    corpus = "\n\n".join(snippets)
    if len(corpus) > max_chars:
        corpus = corpus[:max_chars]

    profile = get_profile(session, user_id)
    if not corpus.strip():
        _seed_onboarding_progress(session, user_id, profile)
        return {
            "applied": False,
            "assets_used": 0,
            "inferred_fields": [],
            "profile": profile,
        }

    inferred = _infer_profile_from_corpus(corpus)
    patch: dict[str, Any] = {}
    inferred_fields: list[str] = []
    for key in PROFILE_KEYS:
        value = inferred.get(key)
        if not _has_signal(value):
            continue
        existing = profile.get(key)
        if _has_signal(existing):
            continue
        patch[key] = value
        inferred_fields.append(key)

    if patch:
        profile = patch_profile(session, user_id, patch)
    else:
        profile = get_profile(session, user_id)
    _seed_onboarding_progress(session, user_id, profile)
    return {
        "applied": bool(patch),
        "assets_used": len(rows),
        "inferred_fields": inferred_fields,
        "profile": profile,
    }


def get_onboarding_state(session: Session, user_id: int) -> dict[str, Any]:
    progress = _load_json(session, _progress_key(user_id), {"next_index": 0, "answers": {}})
    if not isinstance(progress, dict):
        return {"next_index": 0, "answers": {}}
    progress.setdefault("next_index", 0)
    progress.setdefault("answers", {})
    return progress


def answer_onboarding_question(
    session: Session,
    user_id: int,
    question_id: str,
    answer: Any,
) -> dict[str, Any]:
    questions = onboarding_questions()
    mapping = {item["id"]: item for item in questions}
    if question_id not in mapping:
        raise ValueError("unknown_question")
    question = mapping[question_id]
    structured = _normalize_answer(question_id, answer)
    progress = get_onboarding_state(session, user_id)
    answers = progress.get("answers") or {}
    # Persist only a compact "answered" marker to avoid Setting.value length overflow.
    answers[question_id] = True
    progress["answers"] = answers
    current_idx = int(progress.get("next_index") or 0)
    question_idx = next((idx for idx, item in enumerate(questions) if item["id"] == question_id), current_idx)
    progress["next_index"] = max(current_idx, question_idx + 1)
    _save_json(session, _progress_key(user_id), progress)

    current_profile = get_profile(session, user_id)
    _merge_answer_into_profile(current_profile, question_id, structured, question["target_field"])
    patch = {key: current_profile.get(key) for key in PROFILE_KEYS}
    updated = patch_profile(session, user_id, patch)
    _seed_onboarding_progress(session, user_id, updated)
    return {"progress": progress, "profile": updated}


def get_onboarding_prompt(
    session: Session,
    user_id: int,
    *,
    max_questions: int = 3,
) -> dict[str, Any]:
    questions = onboarding_questions()
    profile = get_profile(session, user_id)
    _seed_onboarding_progress(session, user_id, profile)
    state = get_onboarding_state(session, user_id)
    answers = state.get("answers") or {}
    total = len(questions)
    answered_count = len([item for item in questions if item["id"] in answers])
    completeness_score = int(round((answered_count / total) * 100)) if total else 100

    next_index = total
    for idx, item in enumerate(questions):
        if item["id"] not in answers:
            next_index = idx
            break

    if next_index >= total:
        return {
            "module": "completed",
            "next_index": next_index,
            "total": total,
            "questions": [],
            "completed": True,
            "completeness_score": 100,
            "answered": answered_count,
            "remaining": 0,
            "next_question_id": None,
        }

    module = questions[next_index]["module"]
    module_questions = [item for item in questions if item["module"] == module and item["order"] >= questions[next_index]["order"]]
    if len(module_questions) > max(1, max_questions):
        module_questions = module_questions[: max(1, max_questions)]
    return {
        "module": module,
        "next_index": next_index,
        "total": total,
        "questions": module_questions,
        "completed": False,
        "completeness_score": completeness_score,
        "answered": answered_count,
        "remaining": max(0, total - answered_count),
        "next_question_id": str(questions[next_index]["id"]),
    }


def generate_summary(profile: dict[str, Any]) -> dict[str, Any]:
    projects = profile.get("core_projects_json") or []
    risk = profile.get("risk_profile_json") or {}
    productivity = profile.get("productivity_pattern_json") or {}
    blindspots = profile.get("blindspots_json") or []
    return {
        "top_projects": projects[:3],
        "risk_attitude": risk.get("financial_risk") if isinstance(risk, dict) else None,
        "peak_time": productivity.get("sharpest_time") if isinstance(productivity, dict) else None,
        "caution_points": blindspots[:3] if isinstance(blindspots, list) else [],
        "updated_at": datetime.utcnow().isoformat() + "Z",
    }


def _infer_profile_from_corpus(corpus: str) -> dict[str, Any]:
    prompt = (
        "Extract a personal profile from the following ChatGPT conversation corpus.\n"
        "Return STRICT JSON only with these keys:\n"
        "{"
        "\"core_projects_json\":[],"
        "\"short_term_goals_json\":[],"
        "\"long_term_goals_json\":[],"
        "\"risk_profile_json\":{},"
        "\"decision_style_json\":{},"
        "\"productivity_pattern_json\":{},"
        "\"recurring_issues_json\":[],"
        "\"preferred_communication_style_json\":{},"
        "\"blindspots_json\":[]"
        "}\n"
        "Use only evidence from text. If unknown keep empty list/object.\n\n"
        "Corpus:\n"
        f"{corpus}"
    )
    raw = local_llm.generate_response(prompt, "en")
    parsed = _safe_profile_json(raw or "")
    if parsed:
        return parsed
    return _heuristic_profile_from_corpus(corpus)


def _safe_profile_json(raw: str) -> dict[str, Any]:
    raw = (raw or "").strip()
    if not raw:
        return {}
    candidate = raw
    if "{" in raw and "}" in raw:
        candidate = raw[raw.find("{") : raw.rfind("}") + 1]
    try:
        payload = json.loads(candidate)
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for key in PROFILE_KEYS:
        value = payload.get(key)
        if key.endswith("_json") and isinstance(DEFAULT_PROFILE.get(key), list):
            cleaned[key] = value if isinstance(value, list) else []
        elif key.endswith("_json") and isinstance(DEFAULT_PROFILE.get(key), dict):
            cleaned[key] = value if isinstance(value, dict) else {}
    return cleaned


def _heuristic_profile_from_corpus(corpus: str) -> dict[str, Any]:
    text = corpus.lower()
    projects: list[dict[str, str]] = []
    if "jarvis" in text:
        projects.append({"name": "Jarvis"})
    if "trading" in text or "backtest" in text:
        projects.append({"name": "Trading"})
    if "gmail" in text or "email" in text:
        projects.append({"name": "Email Intelligence"})
    risk = {}
    if re.search(r"\blow risk\b|\bconservative\b|niedriges? risiko", text):
        risk["financial_risk"] = "low"
    elif re.search(r"\bhigh risk\b|\baggressive\b|hohes? risiko", text):
        risk["financial_risk"] = "high"
    productivity = {}
    if re.search(r"\bmorning\b|morgens|vormittag", text):
        productivity["sharpest_time"] = "morning"
    elif re.search(r"\bevening\b|abends|nacht", text):
        productivity["sharpest_time"] = "evening"
    return {
        "core_projects_json": projects[:3],
        "short_term_goals_json": [],
        "long_term_goals_json": [],
        "risk_profile_json": risk,
        "decision_style_json": {},
        "productivity_pattern_json": productivity,
        "recurring_issues_json": [],
        "preferred_communication_style_json": {},
        "blindspots_json": [],
    }


def _normalize_answer(question_id: str, answer: Any) -> Any:
    if isinstance(answer, dict):
        return answer
    if isinstance(answer, list):
        return [str(item).strip() for item in answer if str(item).strip()]
    text = str(answer).strip()
    if "," in text:
        items = [part.strip() for part in text.split(",") if part.strip()]
        if len(items) > 1:
            return items
    return text


def _has_signal(value: Any) -> bool:
    if isinstance(value, dict):
        return len(value) > 0
    if isinstance(value, list):
        return len(value) > 0
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None


def _seed_onboarding_progress(session: Session, user_id: int, profile: dict[str, Any]) -> None:
    questions = onboarding_questions()
    progress = get_onboarding_state(session, user_id)
    answers = progress.get("answers") or {}

    def set_answer(question_id: str, value: Any) -> None:
        if question_id in answers:
            return
        if _has_signal(value):
            # Keep onboarding progress compact; values are persisted in profile fields already.
            answers[question_id] = True

    projects = profile.get("core_projects_json") or []
    if isinstance(projects, list) and projects:
        set_answer("work_projects", [str(item.get("name") or "") for item in projects if isinstance(item, dict) and str(item.get("name") or "").strip()])
    goals = profile.get("short_term_goals_json") or []
    if isinstance(goals, list) and goals:
        mapping: dict[str, Any] = {}
        for item in goals:
            if isinstance(item, dict):
                key = str(item.get("project") or item.get("name") or "").strip()
                val = str(item.get("success") or item.get("goal") or "").strip()
                if key and val:
                    mapping[key] = val
        set_answer("work_success", mapping if mapping else goals)
    issues = profile.get("recurring_issues_json") or []
    if isinstance(issues, list) and issues:
        set_answer("work_struggles", [str(item.get("issue") or item) for item in issues])

    decision = profile.get("decision_style_json") or {}
    if isinstance(decision, dict):
        set_answer("decision_speed_precision", decision.get("speed_vs_precision"))
        set_answer("decision_regret", decision.get("regret_bias"))
    risk = profile.get("risk_profile_json") or {}
    if isinstance(risk, dict):
        set_answer("decision_risk", risk.get("financial_risk"))
    productivity = profile.get("productivity_pattern_json") or {}
    if isinstance(productivity, dict):
        set_answer("productivity_peak", productivity.get("sharpest_time"))
        set_answer("productivity_distractions", productivity.get("distractions"))
        set_answer("productivity_procrastination", productivity.get("procrastination_topics"))
    blindspots = profile.get("blindspots_json") or []
    if isinstance(blindspots, list) and blindspots:
        vals = [str(item.get("item") or item) for item in blindspots]
        set_answer("blindspots_repeated_mistakes", vals[:3])

    progress["answers"] = answers
    next_index = len(questions)
    for idx, item in enumerate(questions):
        if item["id"] not in answers:
            next_index = idx
            break
    progress["next_index"] = next_index
    _save_json(session, _progress_key(user_id), progress)


def _merge_answer_into_profile(profile: dict[str, Any], question_id: str, structured: Any, target_field: str) -> None:
    if target_field == "core_projects_json":
        if isinstance(structured, list):
            profile[target_field] = [{"name": item} for item in structured[:3]]
        else:
            profile[target_field] = [{"name": str(structured)}]
        return
    if question_id == "work_success":
        if isinstance(structured, dict):
            profile["short_term_goals_json"] = [{"project": k, "success": v} for k, v in structured.items()]
        elif isinstance(structured, list):
            profile["short_term_goals_json"] = [{"success": item} for item in structured]
        else:
            profile["short_term_goals_json"] = [{"success": str(structured)}]
        return
    if question_id == "work_struggles":
        values = structured if isinstance(structured, list) else [structured]
        profile["recurring_issues_json"] = [{"issue": str(item)} for item in values]
        return
    if question_id == "decision_speed_precision":
        payload = profile.get("decision_style_json") or {}
        payload["speed_vs_precision"] = structured
        profile["decision_style_json"] = payload
        return
    if question_id == "decision_risk":
        payload = profile.get("risk_profile_json") or {}
        payload["financial_risk"] = structured
        profile["risk_profile_json"] = payload
        return
    if question_id == "decision_regret":
        payload = profile.get("decision_style_json") or {}
        payload["regret_bias"] = structured
        profile["decision_style_json"] = payload
        return
    if question_id == "productivity_peak":
        payload = profile.get("productivity_pattern_json") or {}
        payload["sharpest_time"] = structured
        profile["productivity_pattern_json"] = payload
        return
    if question_id == "productivity_distractions":
        payload = profile.get("productivity_pattern_json") or {}
        payload["distractions"] = structured if isinstance(structured, list) else [structured]
        profile["productivity_pattern_json"] = payload
        return
    if question_id == "productivity_procrastination":
        payload = profile.get("productivity_pattern_json") or {}
        payload["procrastination_topics"] = structured if isinstance(structured, list) else [structured]
        profile["productivity_pattern_json"] = payload
        return
    if question_id in {"blindspots_repeated_mistakes", "blindspots_emotional", "blindspots_overestimate"}:
        current = profile.get("blindspots_json") or []
        if not isinstance(current, list):
            current = []
        values = structured if isinstance(structured, list) else [structured]
        current.extend({"item": str(item)} for item in values if str(item).strip())
        profile["blindspots_json"] = current[:10]


def _field_key(user_id: int, field: str) -> str:
    return f"profile:{user_id}:{field}"


def _summary_key(user_id: int) -> str:
    return f"profile:{user_id}:summary"


def _progress_key(user_id: int) -> str:
    return f"profile:{user_id}:onboarding_progress"


def _updated_key(user_id: int) -> str:
    return f"profile:{user_id}:updated_at"


def _load_json(session: Session, key: str, default: Any) -> Any:
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row or not row.value:
        return default
    try:
        return json.loads(row.value)
    except json.JSONDecodeError:
        return default


def _load_text(session: Session, key: str) -> str | None:
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    return row.value if row and row.value else None


def _save_json(session: Session, key: str, value: Any) -> None:
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=True)
    if len(text) > 250:
        compact = _compact_value(value)
        text = json.dumps(compact, separators=(",", ":"), ensure_ascii=True)
    if len(text) > 250:
        text = json.dumps({"value": str(value)[:120]}, separators=(",", ":"), ensure_ascii=True)
    _save_text(session, key, text)


def _save_text(session: Session, key: str, value: str) -> None:
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = value
        session.add(row)
        return
    session.add(models.Setting(key=key, value=value))


def _compact_value(value: Any) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in list(value.items())[:5]:
            if isinstance(item, str):
                out[str(key)] = item[:60]
            elif isinstance(item, list):
                out[str(key)] = [str(part)[:40] for part in item[:3]]
            elif isinstance(item, dict):
                out[str(key)] = {str(k): str(v)[:40] for k, v in list(item.items())[:3]}
            else:
                out[str(key)] = item
        return out
    if isinstance(value, list):
        return [str(item)[:60] if not isinstance(item, (dict, list)) else _compact_value(item) for item in value[:3]]
    if isinstance(value, str):
        return value[:120]
    return value


def _normalize_profile_shape(profile: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(profile)
    normalized["core_projects_json"] = _as_project_list(normalized.get("core_projects_json"))
    normalized["short_term_goals_json"] = _as_dict_list(normalized.get("short_term_goals_json"), "goal")
    normalized["long_term_goals_json"] = _as_dict_list(normalized.get("long_term_goals_json"), "goal")
    normalized["recurring_issues_json"] = _as_dict_list(normalized.get("recurring_issues_json"), "issue")
    normalized["blindspots_json"] = _as_dict_list(normalized.get("blindspots_json"), "item")
    normalized["risk_profile_json"] = normalized.get("risk_profile_json") if isinstance(normalized.get("risk_profile_json"), dict) else {}
    normalized["decision_style_json"] = normalized.get("decision_style_json") if isinstance(normalized.get("decision_style_json"), dict) else {}
    normalized["productivity_pattern_json"] = normalized.get("productivity_pattern_json") if isinstance(normalized.get("productivity_pattern_json"), dict) else {}
    normalized["preferred_communication_style_json"] = (
        normalized.get("preferred_communication_style_json")
        if isinstance(normalized.get("preferred_communication_style_json"), dict)
        else {}
    )
    normalized["summary_json"] = normalized.get("summary_json") if isinstance(normalized.get("summary_json"), dict) else {}
    return normalized


def _as_project_list(value: Any) -> list[dict]:
    if not isinstance(value, list):
        return []
    out: list[dict] = []
    for item in value:
        if isinstance(item, dict):
            name = str(item.get("name") or item.get("project") or "").strip()
            if name:
                out.append({"name": name})
        else:
            text = str(item).strip()
            if text:
                out.append({"name": text})
    return out[:10]


def _as_dict_list(value: Any, key: str) -> list[dict]:
    if not isinstance(value, list):
        return []
    out: list[dict] = []
    for item in value:
        if isinstance(item, dict):
            out.append(item)
        else:
            text = str(item).strip()
            if text:
                out.append({key: text})
    return out[:20]
