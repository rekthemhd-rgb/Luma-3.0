from __future__ import annotations

import hashlib
import os
import secrets
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from libs.core import (
    email_triage,
    google_oauth,
    guardrails,
    governance,
    learning,
    local_llm,
    models,
    second_brain,
    style,
    user_model,
)
from libs.core.workstyle import get_or_create_work_style
from ..event_bus import event_bus
from ..followup_intelligence import (
    detect_follow_up_from_email,
    detect_follow_up_from_no_response,
    ensure_follow_up,
)
from .hud import create_hud_card
from ..contact_intelligence import upsert_contact_from_email
from libs.core.email_tools import EmailTool
from libs.core.gmail_client import GmailClient
from libs.core.schemas import (
    ApprovalRequestRead,
    DraftDiffCreate,
    DraftDiffRead,
    DraftReplyRequest,
    DraftReplyResponse,
    EmailDraftCreate,
    EmailDraftRead,
    EmailInboxItem,
    EmailSearchResult,
    EmailThreadResponse,
    ProjectContextDetail,
    ProjectContextRead,
    SendDraftRequest,
)

from ..deps import get_current_user, get_db, require_roles

router = APIRouter(prefix="/email", tags=["email"])


def get_gmail_client(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
) -> EmailTool:
    account = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .order_by(models.OAuthAccount.created_at.desc(), models.OAuthAccount.id.desc())
        .first()
    )
    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Google connector not found")
    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
    access_token = google_oauth.ensure_google_access_token(session, account, client_id, client_secret)
    return GmailClient(access_token)


def _get_or_create_contact(session: Session, user: models.User, from_email: str) -> models.Contact:
    contact = upsert_contact_from_email(session, user, from_email)
    if not contact.tone_profile_id:
        tone = style.ensure_default_tone_profile(session, user.id)
        contact.tone_profile_id = tone.id
        session.add(contact)
    return contact


def _suggest_action(snippet: str) -> str:
    if "?" in snippet or "could you" in snippet.lower() or "please" in snippet.lower():
        return "reply"
    if "thanks" in snippet.lower():
        return "wait"
    return "archive_later"


def _extract_facts(snippet: str) -> list[str]:
    facts = []
    if "deadline" in snippet.lower():
        facts.append("Mentions a deadline.")
    if "attach" in snippet.lower():
        facts.append("Mentions attachments.")
    return facts


def _extract_open_questions(snippet: str) -> list[str]:
    if "?" in snippet:
        return ["Open question detected in latest message."]
    return []


def _build_context_capsule(messages: list[dict]) -> str:
    snippets = [message.get("snippet", "") for message in messages if message.get("snippet")]
    if not snippets:
        return "No message content available."
    return " ".join(snippets[:3])


def _extract_keywords(subject: str, snippet: str) -> list[str]:
    stopwords = {
        "the",
        "and",
        "for",
        "with",
        "from",
        "re",
        "fw",
        "frage",
        "update",
        "project",
        "mail",
        "reply",
    }
    words = [
        word.strip(".,:;!?()[]").lower()
        for word in f"{subject} {snippet}".split()
        if len(word) > 3
    ]
    keywords = [word for word in words if word not in stopwords]
    return list(dict.fromkeys(keywords))[:3]


def _participants_for_messages(messages: list) -> list[str]:
    participants: set[str] = set()
    for message in messages:
        participants.add(_extract_email(message.from_email).lower())
        participants.update(_extract_email(addr).lower() for addr in message.to)
    return sorted(participants)


def _project_key(participants: list[str], subject: str, keywords: list[str]) -> str:
    subject_tokens = _extract_keywords(subject, "")
    topic = subject_tokens[0] if subject_tokens else (keywords[0] if keywords else "general")
    return f"{'|'.join(participants)}::{topic}"


def _project_name(participants: list[str], keywords: list[str], open_questions: list[str]) -> str:
    stakeholder = participants[0].split("@")[0].replace(".", " ").title() if participants else "Project"
    keyword = keywords[0].title() if keywords else "Update"
    suffix = "offene Punkte" if open_questions else "Überblick"
    return f"{stakeholder} – {keyword} – {suffix}"


def _build_project_capsule(threads: list[dict]) -> str:
    snippets = [thread["snippet"] for thread in threads if thread.get("snippet")]
    if not snippets:
        return "No project context available."
    return " | ".join(snippets[:5])


def _upsert_thread_capsule(
    session: Session,
    user_id: int,
    thread_id: str,
    capsule: str,
) -> models.ContextCapsule:
    existing = (
        session.query(models.ContextCapsule)
        .filter(
            models.ContextCapsule.user_id == user_id,
            models.ContextCapsule.thread_id == thread_id,
        )
        .first()
    )
    now = datetime.utcnow()
    if existing:
        existing.capsule = capsule
        existing.updated_at = now
        session.add(existing)
        return existing
    capsule_row = models.ContextCapsule(
        user_id=user_id,
        thread_id=thread_id,
        project_id=None,
        capsule=capsule,
        created_at=now,
        updated_at=now,
    )
    session.add(capsule_row)
    session.flush()
    return capsule_row


def _assign_project(
    session: Session,
    user: models.User,
    messages: list,
    open_questions: list[str],
) -> models.ProjectContext:
    participants = _participants_for_messages(messages)
    latest = messages[-1] if messages else None
    subject = latest.subject if latest else ""
    snippet = latest.snippet if latest else ""
    keywords = _extract_keywords(subject, snippet)
    key = _project_key(participants, subject, keywords)
    cutoff = datetime.utcnow() - timedelta(days=21)
    project = (
        session.query(models.ProjectContext)
        .filter(
            models.ProjectContext.user_id == user.id,
            models.ProjectContext.project_key == key,
            models.ProjectContext.updated_at >= cutoff,
        )
        .order_by(models.ProjectContext.updated_at.desc())
        .first()
    )
    summary = _build_context_capsule([_message_to_dict(message) for message in messages])
    commitments = [msg.snippet for msg in messages if "will" in msg.snippet.lower()]
    next_actions = [question for question in open_questions] or ["Reply with next steps."]
    now = datetime.utcnow()
    if project:
        project.summary = summary
        project.stakeholders_json = participants
        project.commitments_json = commitments
        project.open_questions_json = open_questions
        project.next_actions_json = next_actions
        project.updated_at = now
        session.add(project)
    else:
        project = models.ProjectContext(
            user_id=user.id,
            project_key=key,
            name=_project_name(participants, keywords, open_questions),
            summary=summary,
            stakeholders_json=participants,
            commitments_json=commitments,
            open_questions_json=open_questions,
            next_actions_json=next_actions,
            created_at=now,
            updated_at=now,
        )
        session.add(project)
        session.flush()
    return project


def _link_thread_to_project(session: Session, project_id: int, thread_id: str) -> None:
    existing = (
        session.query(models.ProjectThreadLink)
        .filter(
            models.ProjectThreadLink.project_id == project_id,
            models.ProjectThreadLink.thread_id == thread_id,
        )
        .first()
    )
    if existing:
        return
    session.add(
        models.ProjectThreadLink(
            project_id=project_id,
            thread_id=thread_id,
            created_at=datetime.utcnow(),
        )
    )


def _upsert_project_capsule(
    session: Session,
    user_id: int,
    project: models.ProjectContext,
    thread_summaries: list[dict],
) -> models.ContextCapsule:
    capsule_text = _build_project_capsule(thread_summaries)
    existing = (
        session.query(models.ContextCapsule)
        .filter(
            models.ContextCapsule.user_id == user_id,
            models.ContextCapsule.project_id == project.id,
        )
        .first()
    )
    now = datetime.utcnow()
    if existing:
        existing.capsule = capsule_text
        existing.updated_at = now
        session.add(existing)
        return existing
    capsule_row = models.ContextCapsule(
        user_id=user_id,
        project_id=project.id,
        thread_id=None,
        capsule=capsule_text,
        created_at=now,
        updated_at=now,
    )
    session.add(capsule_row)
    session.flush()
    return capsule_row


def _extract_email(address: str) -> str:
    if "<" in address and ">" in address:
        return address.split("<", 1)[1].split(">", 1)[0].strip()
    return address.strip()


def _message_to_dict(message) -> dict:
    return {
        "id": getattr(message, "id", None),
        "thread_id": getattr(message, "thread_id", None),
        "subject": getattr(message, "subject", None),
        "snippet": getattr(message, "snippet", None),
        "from_email": getattr(message, "from_email", None),
        "to": getattr(message, "to", None),
        "received_at": getattr(message, "received_at", None),
        "label_ids": getattr(message, "label_ids", None),
        "headers": getattr(message, "headers", None),
    }


@router.get("/search", response_model=EmailSearchResult)
def search_emails(q: str, tool: EmailTool = Depends(get_gmail_client)):
    messages = tool.search(q)
    return EmailSearchResult(messages=[_message_to_dict(message) for message in messages])


@router.get("/inbox", response_model=list[EmailInboxItem])
def inbox(
    mailbox_query: str = Query("in:inbox", alias="q"),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: EmailTool = Depends(get_gmail_client),
):
    messages = tool.search(mailbox_query)
    items: list[EmailInboxItem] = []
    triaged = email_triage.triage_inbox(session, user, messages, user.email)
    for message, decision in triaged:
        contact = _get_or_create_contact(session, user, message.from_email)
        suggested = decision.action
        if decision.should_reply and decision.action == "keep":
            suggested = "reply"
        if decision.action == "delete" and decision.confidence >= 0.85 and decision.category in {"spam", "newsletter"}:
            tool.trash_message(message.id)
            suggested = "deleted"
        elif decision.action == "archive" and decision.category in {"low", "medium"}:
            tool.archive_message(message.id)
            suggested = "archived"
        item = EmailInboxItem(
            thread_id=message.thread_id,
            subject=message.subject,
            from_email=message.from_email,
            snippet=message.snippet,
            received_at=message.received_at,
            suggested_action=suggested,
            summary=decision.summary or "",
            importance=decision.importance,
            triage_category=decision.category,
            should_reply=decision.should_reply,
            triage_reasons=decision.reasons,
        )
        items.append(item)

        if decision.category == "important":
            if not _recent_auto_draft(session, user.id, message.thread_id):
                thread_messages = tool.thread(message.thread_id)
                options = _auto_draft_reply(session, user, message.thread_id, thread_messages, contact, tool)
                create_hud_card(
                    session,
                    user.id,
                    "important_email",
                    {
                        "thread_id": message.thread_id,
                        "subject": message.subject,
                        "from": message.from_email,
                        "summary": decision.summary,
                        "options": [
                            {key: option[key] for key in ("draft_id", "subject", "tone")} for option in options
                        ],
                    },
                    priority=90,
                )
                session.add(
                    models.AuditLog(
                        actor_id=user.id,
                        action=f"auto_draft:{message.thread_id}",
                        path="/email/inbox",
                        method="AUTO",
                        created_at=datetime.utcnow(),
                    )
                )
        _maybe_create_follow_up(session, user, contact, message)
    return items


def _maybe_create_follow_up(
    session: Session,
    user: models.User,
    contact: models.Contact,
    message,
) -> None:
    received_at = _parse_message_time(message.received_at)
    if not received_at:
        return

    due_at = detect_follow_up_from_email(message.snippet, received_at)
    if due_at:
        ensure_follow_up(
            session,
            user,
            source="email",
            due_at=due_at,
            suggested_action=f"Follow up on {message.subject}",
            contact=contact,
        )
        return

    reminder_at = detect_follow_up_from_no_response(received_at)
    if reminder_at:
        ensure_follow_up(
            session,
            user,
            source="email",
            due_at=reminder_at,
            suggested_action=f"Reminder: no response on {message.subject}",
            contact=contact,
        )



def _recent_auto_draft(session: Session, user_id: int, thread_id: str, window_minutes: int = 180) -> bool:
    since = datetime.utcnow() - timedelta(minutes=window_minutes)
    action = f"auto_draft:{thread_id}"
    existing = (
        session.query(models.AuditLog)
        .filter(
            models.AuditLog.actor_id == user_id,
            models.AuditLog.action == action,
            models.AuditLog.created_at >= since,
        )
        .order_by(models.AuditLog.created_at.desc())
        .first()
    )
    return existing is not None

def _parse_message_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None



def _parse_json(text: str) -> dict | None:
    try:
        import json
        return json.loads(text)
    except Exception:
        pass
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    try:
        import json
        return json.loads(match.group(0))
    except Exception:
        return None


def _auto_draft_reply(
    session: Session,
    user: models.User,
    thread_id: str,
    messages: list,
    contact: models.Contact,
    tool: EmailTool,
) -> list[dict]:
    latest = messages[-1] if messages else None
    if not latest:
        return []
    sender = latest.from_email or "there"
    sender_email = _extract_email(sender)
    subject = latest.subject or "Re:"
    thread_text = "\n".join([msg.snippet for msg in messages if msg.snippet])
    prompt = (
        "Read this email thread and suggest how to reply. Return JSON only. "
        "Fields: stance (short intent), key_points (list), questions (list), language (de/en). "
        "Be specific and avoid generic filler.\n"
        f"From: {sender}\n"
        f"Subject: {subject}\n"
        f"Thread snippets: {thread_text}\n"
    )
    raw = local_llm.generate_response(prompt, language_code="de")
    data = _parse_json(raw or "") or {}
    stance = str(data.get("stance") or "Thanks for the update. I will follow up soon.").strip()
    key_points = [str(item) for item in (data.get("key_points") or []) if str(item).strip()]
    questions = [str(item) for item in (data.get("questions") or []) if str(item).strip()]

    constraints_parts = []
    if key_points:
        constraints_parts.append("Key points: " + "; ".join(key_points[:3]))
    if questions:
        constraints_parts.append("Questions: " + "; ".join(questions[:2]))
    constraints = " ".join(constraints_parts) if constraints_parts else None

    tone = style.ensure_default_tone_profile(session, user.id)
    if contact.tone_profile_id:
        tone = session.get(models.ToneProfile, contact.tone_profile_id) or tone
    work_style = get_or_create_work_style(session, user.id)
    behavior = learning.ensure_behavior_model(session, user.id)
    lang_input = " ".join(filter(None, [stance, constraints, subject]))
    context = style.ToneContext(
        situation=style.infer_situation(lang_input, contact.relationship_type),
        counterpart_relationship=contact.relationship_type,
    )

    options = []
    for label, variant in [("Option A", "safe"), ("Option B", "direct")]:
        enforcement = style.enforce_response_style(
            tone_profile=tone,
            recipient_name=sender,
            stance=stance,
            constraints=constraints,
            input_text=lang_input,
            context=context,
            work_style=work_style,
            behavior=behavior,
            explicit_variant=variant,
        )
        body = enforcement.message
        draft = tool.create_draft([sender_email], subject, body) if sender_email else None
        options.append(
            {
                "draft_id": draft.id if draft else "",
                "subject": subject,
                "body": body,
                "tone": label,
            }
        )

    return options

def _build_draft_constraints(
    thread_capsule: str | None,
    project_capsule: str | None,
    work_style: models.WorkStyleProfile,
    constraints: str | None,
) -> str:
    parts = []
    if thread_capsule:
        parts.append(f"Thread capsule: {thread_capsule}")
    if project_capsule:
        parts.append(f"Project capsule: {project_capsule}")
    parts.append(
        "Work style: "
        f"response_speed={work_style.preferred_response_speed}, "
        f"decision_style={work_style.decision_style}, "
        f"interruption_tolerance={work_style.interruption_tolerance}."
    )
    if constraints:
        parts.append(f"User constraints: {constraints}")
    return " ".join(parts)


@router.get("/thread/{thread_id}/view")
def thread_view(
    thread_id: str,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    rows = (
        session.query(models.EmailHistory)
        .filter(models.EmailHistory.user_id == user.id, models.EmailHistory.thread_id == thread_id)
        .order_by(models.EmailHistory.created_at.asc())
        .limit(30)
        .all()
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Thread not found")
    participants: set[str] = set()
    messages: list[dict] = []
    for row in rows:
        participants.add(row.from_email)
        for addr in row.to_json or []:
            participants.add(addr)
        messages.append(
            {
                "message_id": row.message_id,
                "subject": row.subject,
                "from": row.from_email,
                "to": row.to_json or [],
                "received_at": row.received_at,
                "snippet": row.snippet,
            }
        )
    return {
        "thread_id": thread_id,
        "participants": sorted(participants),
        "message_count": len(messages),
        "messages": messages,
    }


@router.get("/drafts/{draft_id}/view")
def draft_view(
    draft_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    draft = session.get(models.EmailDraft, draft_id)
    if not draft or draft.user_id != user.id:
        raise HTTPException(status_code=404, detail="Draft not found")
    artifact = (
        session.query(models.TaskArtifact)
        .filter(models.TaskArtifact.task_id == draft.task_id, models.TaskArtifact.kind == "email_body")
        .order_by(models.TaskArtifact.created_at.desc())
        .first()
    )
    diff = (
        session.query(models.DraftDiff)
        .filter(models.DraftDiff.user_id == user.id, models.DraftDiff.draft_id == draft.id)
        .order_by(models.DraftDiff.created_at.desc())
        .first()
    )
    return {
        "draft_id": draft.id,
        "external_id": draft.external_id,
        "subject": draft.subject,
        "to": draft.to,
        "status": draft.status,
        "body": artifact.content if artifact else None,
        "diff": {
            "before_text": diff.before_text,
            "after_text": diff.after_text,
            "change_tags": diff.change_tags_json or [],
        }
        if diff
        else None,
    }


@router.get("/projects", response_model=list[ProjectContextRead])
def list_projects(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    projects = (
        session.query(models.ProjectContext)
        .filter(models.ProjectContext.user_id == user.id)
        .order_by(models.ProjectContext.updated_at.desc())
        .all()
    )
    results: list[ProjectContextRead] = []
    for project in projects:
        links = (
            session.query(models.ProjectThreadLink)
            .filter(models.ProjectThreadLink.project_id == project.id)
            .all()
        )
        results.append(
            ProjectContextRead(
                id=project.id,
                name=project.name,
                summary=project.summary,
                stakeholders=project.stakeholders_json,
                commitments=project.commitments_json,
                open_questions=project.open_questions_json,
                next_actions=project.next_actions_json,
                thread_ids=[link.thread_id for link in links],
                updated_at=project.updated_at,
            )
        )
    return results


@router.get("/projects/{project_id}", response_model=ProjectContextDetail)
def get_project(
    project_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    project = session.get(models.ProjectContext, project_id)
    if not project or project.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    links = (
        session.query(models.ProjectThreadLink)
        .filter(models.ProjectThreadLink.project_id == project.id)
        .all()
    )
    capsule = (
        session.query(models.ContextCapsule)
        .filter(
            models.ContextCapsule.user_id == user.id,
            models.ContextCapsule.project_id == project.id,
        )
        .first()
    )
    return ProjectContextDetail(
        id=project.id,
        name=project.name,
        summary=project.summary,
        stakeholders=project.stakeholders_json,
        commitments=project.commitments_json,
        open_questions=project.open_questions_json,
        next_actions=project.next_actions_json,
        thread_ids=[link.thread_id for link in links],
        updated_at=project.updated_at,
        capsule=capsule.capsule if capsule else None,
    )



@router.get("/triage/summary/{thread_id}")
def triage_summary(
    thread_id: str,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: EmailTool = Depends(get_gmail_client),
):
    messages = tool.thread(thread_id)
    if not messages:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")
    latest = messages[-1]
    summary = email_triage.triage_message(session, user, latest, user.email).summary
    return {"thread_id": thread_id, "summary": summary or latest.snippet}

@router.get("/messages/{message_id}")
def read_email(message_id: str, tool: EmailTool = Depends(get_gmail_client)):
    message = tool.read(message_id)
    return _message_to_dict(message)


@router.get("/thread/{thread_id}", response_model=EmailThreadResponse)
def get_thread(
    thread_id: str,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: EmailTool = Depends(get_gmail_client),
):
    messages = tool.thread(thread_id)
    message_dicts = [_message_to_dict(message) for message in messages]
    facts: list[str] = []
    questions: list[str] = []
    for message in messages:
        facts.extend(_extract_facts(message.snippet))
        questions.extend(_extract_open_questions(message.snippet))

    capsule = _build_context_capsule(message_dicts)
    _upsert_thread_capsule(session, user.id, thread_id, capsule)
    project = _assign_project(session, user, messages, questions)
    _link_thread_to_project(session, project.id, thread_id)
    project_threads = (
        session.query(models.ProjectThreadLink)
        .filter(models.ProjectThreadLink.project_id == project.id)
        .all()
    )
    thread_ids = [link.thread_id for link in project_threads]
    capsules = (
        session.query(models.ContextCapsule)
        .filter(
            models.ContextCapsule.user_id == user.id,
            models.ContextCapsule.thread_id.in_(thread_ids),
        )
        .all()
    )
    thread_summaries = [
        {"thread_id": item.thread_id, "snippet": item.capsule} for item in capsules if item.thread_id
    ] or [{"thread_id": thread_id, "snippet": capsule}]
    project_capsule = _upsert_project_capsule(session, user.id, project, thread_summaries)
    graph = (
        session.query(models.ConversationGraph)
        .filter(models.ConversationGraph.user_id == user.id, models.ConversationGraph.thread_id == thread_id)
        .first()
    )
    now = datetime.utcnow()
    if graph:
        graph.nodes_json = [
            {
                "message_id": message.id,
                "thread_id": message.thread_id,
                "participants": [message.from_email] + message.to,
                "subject": message.subject,
                "date": message.received_at,
            }
            for message in messages
        ]
        graph.edges_json = []
        graph.facts_json = facts
        graph.open_questions_json = questions
        graph.updated_at = now
        session.add(graph)
    else:
        graph = models.ConversationGraph(
            user_id=user.id,
            thread_id=thread_id,
            nodes_json=[
                {
                    "message_id": message.id,
                    "thread_id": message.thread_id,
                    "participants": [message.from_email] + message.to,
                    "subject": message.subject,
                    "date": message.received_at,
                }
                for message in messages
            ],
            edges_json=[],
            facts_json=facts,
            open_questions_json=questions,
            created_at=now,
            updated_at=now,
        )
        session.add(graph)

    create_hud_card(
        session,
        user.id,
        "email_thread_summary",
        {"thread_id": thread_id, "context_capsule": capsule},
        priority=70,
    )
    return EmailThreadResponse(
        thread_id=thread_id,
        messages=message_dicts,
        context_capsule=capsule,
        facts=facts,
        open_questions=questions,
        project_id=project.id,
        project_capsule=project_capsule.capsule if project_capsule else None,
    )


@router.post("/draft_reply", response_model=DraftReplyResponse)
def draft_reply(
    payload: DraftReplyRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: EmailTool = Depends(get_gmail_client),
):
    messages = tool.thread(payload.thread_id)
    latest = messages[-1] if messages else None
    sender = latest.from_email if latest else "there"
    sender_email = _extract_email(sender) if latest else ""
    contact = _get_or_create_contact(session, user, sender)
    tone = style.ensure_default_tone_profile(session, user.id)
    if contact.tone_profile_id:
        tone = session.get(models.ToneProfile, contact.tone_profile_id) or tone
    subject = latest.subject if latest else "Re:"
    thread_capsule = (
        session.query(models.ContextCapsule)
        .filter(
            models.ContextCapsule.user_id == user.id,
            models.ContextCapsule.thread_id == payload.thread_id,
        )
        .first()
    )
    if not thread_capsule:
        thread_capsule = _upsert_thread_capsule(
            session,
            user.id,
            payload.thread_id,
            _build_context_capsule([_message_to_dict(message) for message in messages]),
        )
    project_link = (
        session.query(models.ProjectThreadLink)
        .filter(models.ProjectThreadLink.thread_id == payload.thread_id)
        .order_by(models.ProjectThreadLink.created_at.desc())
        .first()
    )
    project_capsule = None
    if project_link:
        project_capsule = (
            session.query(models.ContextCapsule)
            .filter(
                models.ContextCapsule.user_id == user.id,
                models.ContextCapsule.project_id == project_link.project_id,
            )
            .first()
        )
        if not project_capsule:
            project = session.get(models.ProjectContext, project_link.project_id)
            if project:
                project_capsule = _upsert_project_capsule(
                    session,
                    user.id,
                    project,
                    [{"thread_id": payload.thread_id, "snippet": thread_capsule.capsule}],
                )
    work_style = get_or_create_work_style(session, user.id)
    behavior = learning.ensure_behavior_model(session, user.id)
    merged_constraints = _build_draft_constraints(
        thread_capsule.capsule if thread_capsule else None,
        project_capsule.capsule if project_capsule else None,
        work_style,
        payload.constraints,
    )
    lang_input = " ".join(filter(None, [payload.stance, merged_constraints, subject]))
    context = style.ToneContext(
        situation=style.infer_situation(lang_input, contact.relationship_type),
        counterpart_relationship=contact.relationship_type,
    )

    options = []
    warning_options: list[dict] = []
    variant_map = [("Option A", "safe"), ("Option B", "direct"), ("Option C", "warm")]
    for label, variant in variant_map:
        enforcement = style.enforce_response_style(
            tone_profile=tone,
            recipient_name=sender,
            stance=payload.stance,
            constraints=merged_constraints,
            input_text=lang_input,
            context=context,
            work_style=work_style,
            behavior=behavior,
            explicit_variant=variant,
        )
        body = enforcement.message
        draft = tool.create_draft([sender_email], subject, body) if sender_email else None
        option = {
            "draft_id": draft.id if draft else "",
            "subject": subject,
            "body": body,
            "tone": label,
        }
        options.append(option)
        guardrail = guardrails.analyze_message(body)
        if guardrail.reasons:
            warning_options.append(
                {
                    "tone": label,
                    "reasons": guardrail.reasons,
                    "suggestion": guardrail.suggestion,
                    "voice_prompt": guardrail.voice_prompt,
                }
            )
    if options:
        create_hud_card(
            session,
            user.id,
            "draft_options",
            {
                "thread_id": payload.thread_id,
                "options": [
                    {key: option[key] for key in ("draft_id", "subject", "tone")} for option in options
                ],
            },
            priority=70,
        )
        first_draft_id = options[0].get("draft_id")
        if first_draft_id:
            user_model.record_signal(
                session,
                user.id,
                "edited_draft",
                {"draft_id": first_draft_id},
            )
    if warning_options:
        create_hud_card(
            session,
            user.id,
            "communication_warning",
            {
                "thread_id": payload.thread_id,
                "warnings": warning_options,
            },
            priority=85,
        )

    return DraftReplyResponse(options=options)


@router.post("/send_draft", response_model=ApprovalRequestRead)
def send_draft(
    payload: SendDraftRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    draft = session.query(models.EmailDraft).filter(models.EmailDraft.external_id == payload.draft_id).first()
    summary = f"Send draft {payload.draft_id}"
    approval = governance.request_action_intent(
        session,
        user.id,
        "send_email",
        {"draft_id": payload.draft_id, "provider": draft.provider if draft else "google"},
        summary_md=summary,
        expires_at=datetime.utcnow() + timedelta(hours=2),
    )
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"approval_request:send_email:{payload.draft_id}",
            path="/email/send_draft",
            method="POST",
        )
    )
    create_hud_card(
        session,
        user.id,
        "approval_request",
        {"approval_id": approval.id, "summary": summary},
        priority=90,
    )
    event_bus.publish("new_approval", {"approval_id": approval.id, "action_type": "send_email"})
    return ApprovalRequestRead.model_validate(approval)


@router.post("/drafts", response_model=EmailDraftRead)
def create_draft(
    payload: EmailDraftCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: EmailTool = Depends(get_gmail_client),
):
    body = payload.body
    if payload.memory_query:
        _, _, memory_context = second_brain.retrieve_context(
            session,
            user.id,
            payload.memory_query,
            limit=3,
        )
        if memory_context:
            body = f"{body}\n\n---\n{memory_context}"
    draft = tool.create_draft(payload.to, payload.subject, body)
    token = secrets.token_urlsafe(16)
    confirmation_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()

    task = models.Task(
        name="email_draft",
        description="Email draft created",
        goal_type="assistant_command",
        goal_payload={"subject": payload.subject},
        report_md="# Summary\nDraft created\n\n# Actions\n- create_draft\n\n# Results\n- Draft stored\n\n# Recommendations\nReview before sending.",
        confirmed=False,
    )
    session.add(task)
    session.flush()

    run = models.TaskRun(task_id=task.id, status=models.TaskStatus.SUCCESS)
    session.add(run)

    artifact = models.TaskArtifact(
        task_id=task.id,
        kind="email_body",
        content=body,
        content_hash=body_hash,
    )
    session.add(artifact)

    email_draft = models.EmailDraft(
        user_id=user.id,
        provider="google",
        external_id=draft.id,
        to=draft.to,
        subject=draft.subject,
        task_id=task.id,
        status="draft",
        confirmation_hash=confirmation_hash,
    )
    session.add(email_draft)
    session.flush()
    send_intent = governance.create_action_intent(
        session,
        user.id,
        "send_email",
        {"draft_id": email_draft.external_id, "provider": email_draft.provider},
    )
    send_intent.status = models.ActionIntentStatus.APPROVED
    session.add(send_intent)

    guardrail = guardrails.analyze_message(body)
    if guardrail.reasons:
        create_hud_card(
            session,
            user.id,
            "communication_warning",
            {
                "draft_id": email_draft.id,
                "subject": payload.subject,
                "reasons": guardrail.reasons,
                "suggestion": guardrail.suggestion,
                "voice_prompt": guardrail.voice_prompt,
            },
            priority=85,
        )

    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"email_draft:{body_hash}",
            path="/email/drafts",
            method="POST",
        )
    )

    response = EmailDraftRead.model_validate(email_draft)
    response_dict = response.model_dump()
    response_dict["confirmation_token"] = token
    return response_dict


@router.post("/drafts/{draft_id}/send")
def send_draft(
    draft_id: int,
    payload: dict,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER)),
    tool: EmailTool = Depends(get_gmail_client),
):
    token = payload.get("confirmation_token")
    if not token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing confirmation token")

    draft = session.get(models.EmailDraft, draft_id)
    if not draft or draft.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found")

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    if token_hash != draft.confirmation_hash:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid confirmation token")
    try:
        governance.require_approved_action_intent(
            session,
            user.id,
            "send_email",
            {"draft_id": draft.external_id, "provider": draft.provider},
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    tool.send_draft(draft.external_id)
    draft.status = "sent"
    session.add(draft)

    task = session.get(models.Task, draft.task_id)
    if task:
        task.report_md = (
            "# Summary\nDraft sent\n\n# Actions\n- send_draft\n\n# Results\n- Email sent\n\n# Recommendations\nNone"
        )
        session.add(task)

    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"email_send:{draft.external_id}",
            path=f"/email/drafts/{draft_id}/send",
            method="POST",
        )
    )

    return {"status": "sent"}


@router.post("/drafts/{draft_id}/diff", response_model=DraftDiffRead, status_code=status.HTTP_201_CREATED)
def record_draft_diff(
    draft_id: int,
    payload: DraftDiffCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    draft = session.get(models.EmailDraft, draft_id)
    if not draft or draft.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found")
    diff, tags = learning.record_draft_diff(
        session=session,
        user_id=user.id,
        source="email_draft",
        before_text=payload.before_text,
        after_text=payload.after_text,
        change_tags=payload.change_tags,
        draft_id=draft_id,
    )
    learning.propose_profile_update(session, user.id, tags)
    return DraftDiffRead(
        id=diff.id,
        source=diff.source,
        draft_id=diff.draft_id,
        before_text=diff.before_text,
        after_text=diff.after_text,
        change_tags=diff.change_tags_json,
        created_at=diff.created_at,
    )
