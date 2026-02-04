from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.crypto import encrypt
from libs.core.schemas import ContactRead, ContactUpdate, RelationshipRead

from ..contact_intelligence import list_relationships
from ..deps import get_current_user, get_db

router = APIRouter(prefix="/contacts", tags=["contacts"])
relationships_router = APIRouter(prefix="/relationships", tags=["relationships"])


@router.get("", response_model=list[ContactRead])
def list_contacts(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    contacts = (
        session.query(models.Contact)
        .filter(models.Contact.user_id == user.id)
        .order_by(models.Contact.name.asc())
        .all()
    )
    return [ContactRead.model_validate(contact) for contact in contacts]


@router.patch("/{contact_id}", response_model=ContactRead)
def update_contact(
    contact_id: int,
    payload: ContactUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    contact = session.get(models.Contact, contact_id)
    if not contact or contact.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found")

    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(contact, key, value)
    if contact.primary_email and contact.emails_json is not None:
        if contact.primary_email not in contact.emails_json:
            contact.emails_json.append(contact.primary_email)
    contact.updated_at = datetime.utcnow()
    session.add(contact)

    if contact.phones_json:
        primary_email = contact.primary_email or (contact.emails_json[0] if contact.emails_json else None)
        if primary_email:
            profile = (
                session.query(models.ContactProfile)
                .filter(
                    models.ContactProfile.user_id == user.id,
                    models.ContactProfile.email == primary_email,
                )
                .first()
            )
            encrypted = [encrypt(number).ciphertext for number in contact.phones_json]
            if profile:
                profile.phone_numbers_enc = encrypted
                session.add(profile)
            else:
                session.add(
                    models.ContactProfile(
                        user_id=user.id,
                        email=primary_email,
                        display_name=contact.name,
                        relationship_type=contact.relationship_type.value if hasattr(contact.relationship_type, "value") else str(contact.relationship_type),
                        tone_profile_id=contact.tone_profile_id,
                        preferences_json=None,
                        phone_numbers_enc=encrypted,
                        created_at=datetime.utcnow(),
                    )
                )
    return ContactRead.model_validate(contact)


@relationships_router.get("/{contact_id}", response_model=list[RelationshipRead])
def get_relationships(
    contact_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    contact = session.get(models.Contact, contact_id)
    if not contact or contact.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found")
    relationships = list_relationships(session, user, contact_id)
    return [RelationshipRead.model_validate(rel) for rel in relationships]
