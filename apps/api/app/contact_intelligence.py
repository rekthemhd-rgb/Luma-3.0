from __future__ import annotations

import re
from datetime import datetime

from libs.core import models


def upsert_contact_from_email(
    session,
    user: models.User,
    raw: str,
    relationship_type: str = "unknown",
) -> models.Contact:
    name, email = _parse_contact_identity(raw)
    if not email:
        raise ValueError("Missing email")

    contact = (
        session.query(models.Contact)
        .filter(models.Contact.user_id == user.id, models.Contact.primary_email == email)
        .first()
    )
    if not contact:
        contact = models.Contact(
            user_id=user.id,
            name=name or email,
            primary_email=email,
            emails_json=[email],
            relationship_type=relationship_type,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        _set_company_from_email(contact, email)
        session.add(contact)
        session.flush()
    else:
        contact.updated_at = datetime.utcnow()
        if name and (not contact.name or contact.name == contact.primary_email):
            contact.name = name
        if contact.emails_json is None:
            contact.emails_json = [email]
        elif email not in contact.emails_json:
            contact.emails_json.append(email)
        if relationship_type and contact.relationship_type == "unknown":
            contact.relationship_type = relationship_type
        session.add(contact)

    _ensure_relationship(session, user, contact, context="email")
    return contact


def upsert_contact_from_name(
    session,
    user: models.User,
    name: str,
    relationship_type: str | None = None,
    tone_profile_id: int | None = None,
    communication_style: str | None = None,
) -> models.Contact:
    contact = (
        session.query(models.Contact)
        .filter(models.Contact.user_id == user.id, models.Contact.name.ilike(name))
        .first()
    )
    if not contact:
        contact = models.Contact(
            user_id=user.id,
            name=name,
            primary_email=None,
            emails_json=None,
            relationship_type=relationship_type or "unknown",
            tone_profile_id=tone_profile_id,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        session.add(contact)
        session.flush()
    else:
        contact.updated_at = datetime.utcnow()
        if relationship_type:
            contact.relationship_type = relationship_type
        if tone_profile_id:
            contact.tone_profile_id = tone_profile_id
        session.add(contact)

    if communication_style:
        _ensure_relationship(
            session,
            user,
            contact,
            context="general",
            communication_style=communication_style,
        )
    else:
        _ensure_relationship(session, user, contact, context="general")
    return contact


def upsert_contacts_from_attendees(session, user: models.User, attendees: list[str]) -> None:
    for attendee in attendees:
        if not attendee:
            continue
        try:
            upsert_contact_from_email(session, user, attendee, relationship_type="colleague")
        except ValueError:
            continue


def list_relationships(session, user: models.User, contact_id: int) -> list[models.Relationship]:
    return (
        session.query(models.Relationship)
        .filter(models.Relationship.user_id == user.id, models.Relationship.contact_id == contact_id)
        .order_by(models.Relationship.created_at.asc())
        .all()
    )


def _ensure_relationship(
    session,
    user: models.User,
    contact: models.Contact,
    context: str,
    communication_style: str | None = None,
) -> models.Relationship:
    relationship = (
        session.query(models.Relationship)
        .filter(
            models.Relationship.user_id == user.id,
            models.Relationship.contact_id == contact.id,
            models.Relationship.context == context,
        )
        .first()
    )
    if relationship:
        if communication_style:
            relationship.communication_style = models.CommunicationStyle(communication_style)
            relationship.updated_at = datetime.utcnow()
            session.add(relationship)
        return relationship

    relationship = models.Relationship(
        user_id=user.id,
        contact_id=contact.id,
        context=context,
        trust_level=3,
        communication_style=models.CommunicationStyle(communication_style or "neutral"),
        notes=None,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(relationship)
    return relationship


def _parse_contact_identity(raw: str) -> tuple[str | None, str | None]:
    if "<" in raw and ">" in raw:
        name = raw.split("<", 1)[0].strip().strip('"')
        email = raw.split("<", 1)[1].split(">", 1)[0].strip()
        return (name or None, email or None)
    match = re.match(r"([^@\s]+)@(.+)", raw)
    if match:
        return (match.group(1), raw.strip())
    return (raw.strip() or None, None)


def _set_company_from_email(contact: models.Contact, email: str) -> None:
    if contact.company:
        return
    if "@" not in email:
        return
    domain = email.split("@", 1)[1]
    contact.company = domain.split(".")[0]
