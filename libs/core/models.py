from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, String, Text, JSON, Float
from sqlalchemy.types import TypeDecorator
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


class UserRole(str, enum.Enum):
    OWNER = "OWNER"
    OPERATOR = "OPERATOR"
    GUEST = "GUEST"


class TaskStatus(str, enum.Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"


class ApprovalStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class ActionIntentStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class UndoStatus(str, enum.Enum):
    PENDING = "pending"
    UNDONE = "undone"
    FAILED = "failed"


class ConversationStatus(str, enum.Enum):
    IDLE = "IDLE"
    REQUEST_CONSENT = "REQUEST_CONSENT"
    CONSENT_GIVEN = "CONSENT_GIVEN"
    CONSENT_DENIED = "CONSENT_DENIED"
    CAPTURING = "CAPTURING"
    WRAP_UP = "WRAP_UP"
    SAVE = "SAVE"
    DISCARD = "DISCARD"


class MemoryType(str, enum.Enum):
    SEMANTIC = "semantic"
    EPISODIC = "episodic"


class MemoryImportance(str, enum.Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


class SearchVector(TypeDecorator):
    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(TSVECTOR())
        return dialect.type_descriptor(Text())


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(Enum(UserRole), default=UserRole.GUEST)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    audit_logs = relationship("AuditLog", back_populates="actor")


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(255))
    device_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    capabilities: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    tokens = relationship("DeviceToken", back_populates="device")


class DeviceToken(Base):
    __tablename__ = "device_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(Integer, ForeignKey("devices.id"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_key_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    device = relationship("Device", back_populates="tokens")


class DevicePairing(Base):
    __tablename__ = "device_pairings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_token_id: Mapped[int] = mapped_column(Integer, ForeignKey("device_tokens.id"))
    pairing_token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    redeemed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DevicePairingCode(Base):
    __tablename__ = "device_pairing_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    redeemed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ActionIntent(Base):
    __tablename__ = "action_intents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    action_type: Mapped[str] = mapped_column(String(50))
    payload_hash: Mapped[str] = mapped_column(String(64), index=True)
    payload_enc: Mapped[str] = mapped_column(Text)
    payload_key_version: Mapped[str] = mapped_column(String(20))
    status: Mapped[ActionIntentStatus] = mapped_column(Enum(ActionIntentStatus), default=ActionIntentStatus.PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    goal_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    goal_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    plan_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    report_md: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    runs = relationship("TaskRun", back_populates="task")


class TaskRun(Base):
    __tablename__ = "task_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(Integer, ForeignKey("tasks.id"))
    status: Mapped[TaskStatus] = mapped_column(Enum(TaskStatus), default=TaskStatus.PENDING)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    task = relationship("Task", back_populates="runs")
    steps = relationship("StepRun", back_populates="task_run")


class TaskArtifact(Base):
    __tablename__ = "task_artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(Integer, ForeignKey("tasks.id"))
    kind: Mapped[str] = mapped_column(String(50))
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class StepRun(Base):
    __tablename__ = "step_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_run_id: Mapped[int] = mapped_column(Integer, ForeignKey("task_runs.id"))
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[TaskStatus] = mapped_column(Enum(TaskStatus), default=TaskStatus.PENDING)
    output: Mapped[str | None] = mapped_column(Text, nullable=True)
    step_index: Mapped[int | None] = mapped_column(Integer, nullable=True)

    task_run = relationship("TaskRun", back_populates="steps")


class MemoryItem(Base):
    __tablename__ = "memory_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    type: Mapped[MemoryType] = mapped_column(
        Enum(
            MemoryType,
            values_callable=lambda enum_cls: [entry.value for entry in enum_cls],
            name="memorytype",
        ),
        default=MemoryType.SEMANTIC,
    )
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    ttl_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    tags: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    search_vector: Mapped[str | None] = mapped_column(SearchVector, nullable=True)
    importance: Mapped[MemoryImportance] = mapped_column(
        Enum(
            MemoryImportance,
            values_callable=lambda enum_cls: [entry.value for entry in enum_cls],
            name="memoryimportance",
        ),
        default=MemoryImportance.NORMAL,
    )
    access_count: Mapped[int] = mapped_column(Integer, default=0)
    last_accessed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    review_prompted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(String(255))
    method: Mapped[str] = mapped_column(String(10))
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    actor = relationship("User", back_populates="audit_logs")


class UndoLog(Base):
    __tablename__ = "undo_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    action_type: Mapped[str] = mapped_column(String(80))
    action_payload_json: Mapped[dict] = mapped_column(JSON)
    undo_strategy: Mapped[str] = mapped_column(String(80))
    undo_payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[UndoStatus] = mapped_column(Enum(UndoStatus), default=UndoStatus.PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class SmalltalkLog(Base):
    __tablename__ = "smalltalk_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    decision: Mapped[str] = mapped_column(String(20))
    style: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Setting(Base):
    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(255), unique=True)
    value: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SetupState(Base):
    __tablename__ = "setup_states"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    step: Mapped[str] = mapped_column(String(100), unique=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class VoiceSession(Base):
    __tablename__ = "voice_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    session_type: Mapped[str] = mapped_column(String(50))
    started_at: Mapped[datetime] = mapped_column(DateTime)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WakewordWindowStatus(str, enum.Enum):
    OPEN = "open"
    COMMAND = "command"
    CANCELED = "canceled"
    MISSED = "missed"


class WakewordWindow(Base):
    __tablename__ = "wakeword_windows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    device_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("devices.id"), nullable=True)
    session_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("voice_sessions.id"), nullable=True)
    wake_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    command_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[WakewordWindowStatus] = mapped_column(
        Enum(
            WakewordWindowStatus,
            values_callable=lambda enum_cls: [entry.value for entry in enum_cls],
            name="wakewordwindowstatus",
        ),
        default=WakewordWindowStatus.OPEN,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class UserLocation(Base):
    __tablename__ = "user_locations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    accuracy_meters: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(50))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class MobilityProfile(Base):
    __tablename__ = "mobility_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    default_mode: Mapped[str] = mapped_column(String(20), default="walk")
    buffer_minutes: Mapped[int] = mapped_column(Integer, default=10)
    preferences_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class NavigationStatus(str, enum.Enum):
    ACTIVE = "active"
    STOPPED = "stopped"


class NavigationSession(Base):
    __tablename__ = "navigation_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    destination: Mapped[str] = mapped_column(String(255))
    origin: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mode: Mapped[str] = mapped_column(String(20), default="walk")
    eta_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_step: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[NavigationStatus] = mapped_column(Enum(NavigationStatus), default=NavigationStatus.ACTIVE)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class HomeAssistantConfig(Base):
    __tablename__ = "home_assistant_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    base_url: Mapped[str] = mapped_column(String(255))
    token_enc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    task_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("tasks.id"), nullable=True)
    step_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    action_intent_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("action_intents.id"), nullable=True)
    action_type: Mapped[str] = mapped_column(String(50))
    action_payload_json: Mapped[dict] = mapped_column(JSON)
    summary_md: Mapped[str] = mapped_column(Text)
    status: Mapped[ApprovalStatus] = mapped_column(
        Enum(
            ApprovalStatus,
            values_callable=lambda enum_cls: [entry.value for entry in enum_cls],
            name="approvalstatus",
        ),
        default=ApprovalStatus.PENDING,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ConversationSession(Base):
    __tablename__ = "conversation_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    channel: Mapped[str] = mapped_column(String(50))
    status: Mapped[ConversationStatus] = mapped_column(Enum(ConversationStatus), default=ConversationStatus.IDLE)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    audio_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    multi_speaker_detected: Mapped[bool] = mapped_column(Boolean, default=False)
    persistence_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    persistence_unlocked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ConsentRecord(Base):
    __tablename__ = "consent_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(Integer, ForeignKey("conversation_sessions.id"))
    consent_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    given_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    channel: Mapped[str] = mapped_column(String(50))
    outcome: Mapped[str] = mapped_column(String(50), default="granted")
    scope: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class BufferConfig(Base):
    __tablename__ = "buffer_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    max_minutes: Mapped[int] = mapped_column(Integer, default=5)
    max_chars: Mapped[int] = mapped_column(Integer, default=8000)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(Integer, ForeignKey("conversation_sessions.id"))
    t_start: Mapped[float] = mapped_column(Float)
    t_end: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)


class ConversationSummary(Base):
    __tablename__ = "conversation_summaries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(Integer, ForeignKey("conversation_sessions.id"), unique=True)
    summary_md: Mapped[str] = mapped_column(Text)
    decisions_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    actions_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    follow_ups_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    entities_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    quotes_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    segment_ids_json: Mapped[list[int]] = mapped_column(JSON, default=list)


class ToneProfile(Base):
    __tablename__ = "tone_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(100))
    rules_json: Mapped[dict] = mapped_column(JSON)
    example_pairs: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ContactProfile(Base):
    __tablename__ = "contact_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    email: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    relationship_type: Mapped[str] = mapped_column(String(50))
    tone_profile_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("tone_profiles.id"), nullable=True)
    preferences_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    phone_numbers_enc: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CommunicationStyle(str, enum.Enum):
    FORMAL = "formal"
    NEUTRAL = "neutral"
    LOOSE = "loose"


class Contact(Base):
    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(255))
    primary_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    emails_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    phones_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    company: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str | None] = mapped_column(String(255), nullable=True)
    relationship_type: Mapped[str] = mapped_column(String(50), default="unknown")
    tone_profile_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("tone_profiles.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Relationship(Base):
    __tablename__ = "relationships"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    contact_id: Mapped[int] = mapped_column(Integer, ForeignKey("contacts.id"))
    context: Mapped[str] = mapped_column(String(100))
    trust_level: Mapped[int] = mapped_column(Integer, default=3)
    communication_style: Mapped[CommunicationStyle] = mapped_column(
        Enum(CommunicationStyle),
        default=CommunicationStyle.NEUTRAL,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ConversationGraph(Base):
    __tablename__ = "conversation_graphs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    thread_id: Mapped[str] = mapped_column(String(255))
    nodes_json: Mapped[list[dict]] = mapped_column(JSON)
    edges_json: Mapped[list[dict]] = mapped_column(JSON)
    facts_json: Mapped[list[str]] = mapped_column(JSON)
    open_questions_json: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class HudCardStatus(str, enum.Enum):
    ACTIVE = "active"
    ACKED = "acked"


class HudCard(Base):
    __tablename__ = "hud_cards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    card_type: Mapped[str] = mapped_column(String(50))
    payload_json: Mapped[dict] = mapped_column(JSON)
    priority: Mapped[int] = mapped_column(Integer, default=50)
    status: Mapped[HudCardStatus] = mapped_column(
        Enum(
            HudCardStatus,
            values_callable=lambda enum_cls: [entry.value for entry in enum_cls],
            name="hudcardstatus",
        ),
        default=HudCardStatus.ACTIVE,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AttentionSnooze(Base):
    __tablename__ = "attention_snoozes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    decision_id: Mapped[int] = mapped_column(Integer, ForeignKey("attention_decisions.id"), unique=True)
    snoozed_until: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class FollowUpStatus(str, enum.Enum):
    OPEN = "open"
    REMINDED = "reminded"
    COMPLETED = "completed"
    DISMISSED = "dismissed"


class FollowUp(Base):
    __tablename__ = "follow_ups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    contact_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("contacts.id"), nullable=True)
    source: Mapped[str] = mapped_column(String(50), default="assistant")
    due_at: Mapped[datetime] = mapped_column(DateTime)
    suggested_action: Mapped[str] = mapped_column(Text)
    status: Mapped[FollowUpStatus] = mapped_column(Enum(FollowUpStatus), default=FollowUpStatus.OPEN)
    priority: Mapped[int] = mapped_column(Integer, default=50)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WorkStyleProfile(Base):
    __tablename__ = "work_style_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    preferred_response_speed: Mapped[str] = mapped_column(String(50), default="normal")
    meeting_density_preference: Mapped[str] = mapped_column(String(50), default="balanced")
    deep_work_blocks: Mapped[bool] = mapped_column(Boolean, default=False)
    deep_work_block_length: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decision_style: Mapped[str] = mapped_column(String(50), default="balanced")
    language_preference_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    interruption_tolerance: Mapped[str] = mapped_column(String(50), default="medium")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class UserBehaviorModel(Base):
    __tablename__ = "user_behavior_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    writing_style_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    scheduling_preferences_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    response_time_norms_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    common_corrections_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ImprovementGoalDirection(str, enum.Enum):
    POSITIVE = "positive"
    NEGATIVE = "negative"


class ImprovementGoal(Base):
    __tablename__ = "improvement_goals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    direction: Mapped[ImprovementGoalDirection] = mapped_column(Enum(ImprovementGoalDirection))
    description: Mapped[str] = mapped_column(Text)
    context: Mapped[str | None] = mapped_column(String(100), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ImprovementRequestStatus(str, enum.Enum):
    CAPTURED = "captured"
    CLARIFIED = "clarified"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class DevTicketStatus(str, enum.Enum):
    OPEN = "open"
    PLANNED = "planned"
    IN_PROGRESS = "in_progress"
    COMPLETE = "complete"


class PatchSetStatus(str, enum.Enum):
    DRAFT = "draft"
    REVIEW = "review"
    APPLIED = "applied"


class ImprovementRequest(Base):
    __tablename__ = "improvement_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[ImprovementRequestStatus] = mapped_column(
        Enum(ImprovementRequestStatus),
        default=ImprovementRequestStatus.CAPTURED,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DevTicket(Base):
    __tablename__ = "dev_tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    improvement_id: Mapped[int] = mapped_column(Integer, ForeignKey("improvement_requests.id"))
    title: Mapped[str] = mapped_column(String(255))
    acceptance_criteria_md: Mapped[str] = mapped_column(Text)
    dod_checklist_md: Mapped[str] = mapped_column(Text)
    plan_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[DevTicketStatus] = mapped_column(Enum(DevTicketStatus), default=DevTicketStatus.OPEN)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PatchSet(Base):
    __tablename__ = "patch_sets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(Integer, ForeignKey("dev_tickets.id"))
    diff: Mapped[str] = mapped_column(Text)
    test_results_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[PatchSetStatus] = mapped_column(Enum(PatchSetStatus), default=PatchSetStatus.DRAFT)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DraftDiff(Base):
    __tablename__ = "draft_diffs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(50))
    draft_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    before_text: Mapped[str] = mapped_column(Text)
    after_text: Mapped[str] = mapped_column(Text)
    change_tags_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ProjectContext(Base):
    __tablename__ = "project_contexts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    project_key: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    summary: Mapped[str] = mapped_column(Text)
    stakeholders_json: Mapped[list[str]] = mapped_column(JSON)
    commitments_json: Mapped[list[str]] = mapped_column(JSON)
    open_questions_json: Mapped[list[str]] = mapped_column(JSON)
    next_actions_json: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ProjectThreadLink(Base):
    __tablename__ = "project_thread_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, ForeignKey("project_contexts.id"))
    thread_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ContextCapsule(Base):
    __tablename__ = "context_capsules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    thread_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    project_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("project_contexts.id"), nullable=True)
    capsule: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PreferenceAdjustmentStatus(str, enum.Enum):
    PENDING = "pending"
    APPLIED = "applied"
    DISMISSED = "dismissed"


class LearningItemType(str, enum.Enum):
    USER_CORRECTION = "user_correction"
    EXECUTION_FAILURE = "execution_failure"
    FACT_ERROR = "fact_error"


class LearningAdjustmentStatus(str, enum.Enum):
    PROPOSED = "proposed"
    APPLIED = "applied"
    AWAITING_APPROVAL = "awaiting_approval"
    ROLLED_BACK = "rolled_back"
    REJECTED = "rejected"


class TruthConsentMode(str, enum.Enum):
    ALWAYS_ASK = "always_ask"
    ASK_IF_SEVERE = "ask_if_severe"
    NEVER = "never"


class TruthGateStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    DECLINED = "declined"
    SUPERSEDED = "superseded"


class AttentionDecisionType(str, enum.Enum):
    SILENT = "silent"
    NOTIFY = "notify"
    ASK = "ask"
    ESCALATE = "escalate"


class AttentionChannel(str, enum.Enum):
    VOICE = "voice"
    HUD = "hud"
    PHONE_PUSH = "phone_push"
    EMAIL_DIGEST = "email_digest"


class AttentionDecisionStatus(str, enum.Enum):
    PENDING = "pending"
    ACKED = "acked"


class UserModelProposalStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class CoachingCategory(str, enum.Enum):
    PRODUCTIVITY = "productivity"
    COMMUNICATION = "communication"
    TRADING = "trading"
    HEALTH = "health"


class CoachingConsentStatus(str, enum.Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"


class PreferenceAdjustment(Base):
    __tablename__ = "preference_adjustments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    what_changed: Mapped[str] = mapped_column(String(100))
    before: Mapped[str] = mapped_column(Text)
    after: Mapped[str] = mapped_column(Text)
    frequency: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[PreferenceAdjustmentStatus] = mapped_column(
        Enum(PreferenceAdjustmentStatus),
        default=PreferenceAdjustmentStatus.PENDING,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TruthConsentPreference(Base):
    __tablename__ = "truth_consent_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    category: Mapped[str] = mapped_column(String(50))
    mode: Mapped[TruthConsentMode] = mapped_column(Enum(TruthConsentMode), default=TruthConsentMode.ALWAYS_ASK)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TruthGateRequest(Base):
    __tablename__ = "truth_gate_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    category: Mapped[str] = mapped_column(String(50))
    payload_json: Mapped[dict] = mapped_column(JSON)
    severity: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[TruthGateStatus] = mapped_column(Enum(TruthGateStatus), default=TruthGateStatus.PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class NotificationPolicy(Base):
    __tablename__ = "notification_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    focus_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    meeting_silence: Mapped[bool] = mapped_column(Boolean, default=True)
    night_silence: Mapped[bool] = mapped_column(Boolean, default=True)
    night_start_hour: Mapped[int] = mapped_column(Integer, default=22)
    night_end_hour: Mapped[int] = mapped_column(Integer, default=7)
    late_risk_threshold_minutes: Mapped[int] = mapped_column(Integer, default=15)
    overload_cooldown_minutes: Mapped[int] = mapped_column(Integer, default=120)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    quiet_hours_json: Mapped[dict] = mapped_column(
        JSON,
        default=lambda: {"start": "22:00", "end": "07:30", "timezone": "Europe/Berlin"},
    )
    max_notifications_per_hour: Mapped[int] = mapped_column(Integer, default=4)
    max_notifications_per_day: Mapped[int] = mapped_column(Integer, default=20)
    per_channel_json: Mapped[dict] = mapped_column(
        JSON,
        default=lambda: {"hud": True, "mobile_push": True, "voice_hint": True},
    )
    cooldowns_json: Mapped[dict] = mapped_column(
        JSON,
        default=lambda: {"calendar": 15, "email": 60, "trading": 120, "system": 10, "files": 30, "health": 30},
    )
    categories_enabled_json: Mapped[dict] = mapped_column(
        JSON,
        default=lambda: {
            "calendar": True,
            "email": True,
            "trading": True,
            "files": True,
            "system": True,
            "health": True,
        },
    )
    minimum_priority_to_notify: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AttentionDecision(Base):
    __tablename__ = "attention_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    snapshot_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("world_state_snapshots.id"), nullable=True)
    decision_type: Mapped[AttentionDecisionType] = mapped_column(Enum(AttentionDecisionType))
    channel: Mapped[AttentionChannel] = mapped_column(Enum(AttentionChannel))
    message: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(String(100))
    urgency_score: Mapped[int] = mapped_column(Integer)
    payload_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    requires_ack: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[AttentionDecisionStatus] = mapped_column(
        Enum(AttentionDecisionStatus),
        default=AttentionDecisionStatus.PENDING,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class UserModel(Base):
    __tablename__ = "user_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    decision_style: Mapped[str] = mapped_column(String(20))
    risk_tolerance: Mapped[str] = mapped_column(String(20))
    interruption_tolerance: Mapped[str] = mapped_column(String(20))
    procrastination_patterns_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    communication_style_defaults_json: Mapped[dict] = mapped_column(JSON, default=dict)
    reliability_metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class UserSignal(Base):
    __tablename__ = "user_signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    event_type: Mapped[str] = mapped_column(String(50))
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class UserModelProposal(Base):
    __tablename__ = "user_model_proposals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    proposal_key: Mapped[str] = mapped_column(String(50))
    proposed_changes_json: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(String(100))
    status: Mapped[UserModelProposalStatus] = mapped_column(
        Enum(UserModelProposalStatus),
        default=UserModelProposalStatus.PENDING,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CoachingSession(Base):
    __tablename__ = "coaching_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    category: Mapped[CoachingCategory] = mapped_column(Enum(CoachingCategory))
    question: Mapped[str] = mapped_column(String(255))
    evidence_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    consent_status: Mapped[CoachingConsentStatus] = mapped_column(
        Enum(CoachingConsentStatus),
        default=CoachingConsentStatus.PENDING,
    )
    response_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_step: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    attention_decision_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("attention_decisions.id"), nullable=True)


class JarvisLoopRun(Base):
    __tablename__ = "jarvis_loop_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20))
    summary_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class DevProject(Base):
    __tablename__ = "dev_projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    repo_url_or_path: Mapped[str] = mapped_column(Text)
    stack: Mapped[str | None] = mapped_column(String(255), nullable=True)
    goals: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    tasks: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DevPlan(Base):
    __tablename__ = "dev_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, ForeignKey("dev_projects.id"))
    architecture_md: Mapped[str] = mapped_column(Text)
    tickets_json: Mapped[list[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DevPatchStatus(str, enum.Enum):
    PENDING = "pending"
    APPLIED = "applied"
    REJECTED = "rejected"


class DevPatch(Base):
    __tablename__ = "dev_patches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, ForeignKey("dev_projects.id"))
    files_json: Mapped[list[str]] = mapped_column(JSON)
    diff: Mapped[str] = mapped_column(Text)
    status: Mapped[DevPatchStatus] = mapped_column(Enum(DevPatchStatus), default=DevPatchStatus.PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DevRun(Base):
    __tablename__ = "dev_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    approval_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("approval_requests.id"), nullable=True)
    command: Mapped[str] = mapped_column(Text)
    stdout: Mapped[str] = mapped_column(Text)
    stderr: Mapped[str] = mapped_column(Text)
    exit_code: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class BackupSnapshot(Base):
    __tablename__ = "backup_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    backup_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    path: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ReleaseStatus(str, enum.Enum):
    PENDING = "pending"
    BUILDING = "building"
    DEPLOYING = "deploying"
    SUCCESS = "success"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"


class DeploymentStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"


class Release(Base):
    __tablename__ = "releases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[str] = mapped_column(String(64))
    status: Mapped[ReleaseStatus] = mapped_column(Enum(ReleaseStatus), default=ReleaseStatus.PENDING)
    artifacts_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DeploymentAttempt(Base):
    __tablename__ = "deployment_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    release_id: Mapped[int] = mapped_column(Integer, ForeignKey("releases.id"))
    status: Mapped[DeploymentStatus] = mapped_column(Enum(DeploymentStatus), default=DeploymentStatus.PENDING)
    logs_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    rollback_performed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class IdeaStatus(str, enum.Enum):
    CAPTURED = "captured"
    EVALUATED = "evaluated"
    DECIDED = "decided"
    CONVERTED = "converted"


class Idea(Base):
    __tablename__ = "ideas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(50), default="text")
    status: Mapped[IdeaStatus] = mapped_column(Enum(IdeaStatus), default=IdeaStatus.CAPTURED)
    evaluation_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DecisionLog(Base):
    __tablename__ = "decision_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    idea_id: Mapped[int] = mapped_column(Integer, ForeignKey("ideas.id"))
    decision: Mapped[str] = mapped_column(String(50))
    rationale: Mapped[str] = mapped_column(Text)
    alternatives_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class OAuthAccount(Base):
    __tablename__ = "oauth_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(50))
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    account_email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    scopes: Mapped[list[str]] = mapped_column(JSON)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class EmailDraft(Base):
    __tablename__ = "email_drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    provider: Mapped[str] = mapped_column(String(50))
    external_id: Mapped[str] = mapped_column(String(255))
    to: Mapped[list[str]] = mapped_column(JSON)
    subject: Mapped[str] = mapped_column(String(255))
    task_id: Mapped[int] = mapped_column(Integer, ForeignKey("tasks.id"))
    status: Mapped[str] = mapped_column(String(50), default="draft")
    confirmation_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CalendarUpdateToken(Base):
    __tablename__ = "calendar_update_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    event_id: Mapped[str] = mapped_column(String(255))
    changes: Mapped[dict] = mapped_column(JSON)
    confirmation_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ResearchReport(Base):
    __tablename__ = "research_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(Integer, ForeignKey("tasks.id"))
    query: Mapped[str] = mapped_column(String(255))
    sources_json: Mapped[list[dict]] = mapped_column(JSON)
    summary_md: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CallRecord(Base):
    __tablename__ = "call_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    call_id: Mapped[str] = mapped_column(String(255))
    to_number_enc: Mapped[str] = mapped_column(Text)
    caller_id_enc: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(50))
    routing_action: Mapped[str | None] = mapped_column(String(50), nullable=True)
    caller_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    consent_required: Mapped[bool] = mapped_column(Boolean, default=True)
    consent_granted: Mapped[bool] = mapped_column(Boolean, default=False)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmation_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CallPolicy(Base):
    __tablename__ = "call_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    vip_numbers_enc: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    blocked_numbers_enc: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    office_hours_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    unknown_action: Mapped[str] = mapped_column(String(50), default="voicemail")
    scheduling_permission: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PrivacyPolicy(Base):
    __tablename__ = "privacy_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    store_audio_default: Mapped[bool] = mapped_column(Boolean, default=False)
    store_transcript_default: Mapped[bool] = mapped_column(Boolean, default=True)
    retention_days_transcripts: Mapped[int] = mapped_column(Integer, default=30)
    retention_days_summaries: Mapped[int] = mapped_column(Integer, default=365)
    retention_days_vision_observations: Mapped[int] = mapped_column(Integer, default=7)
    retention_days_vision_snapshots: Mapped[int] = mapped_column(Integer, default=30)
    auto_purge_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class VisionSession(Base):
    __tablename__ = "vision_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="active")


class VisionObservation(Base):
    __tablename__ = "vision_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(Integer, ForeignKey("vision_sessions.id"))
    ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    objects_json: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    scene_summary: Mapped[str | None] = mapped_column(Text, nullable=True)


class VisionSnapshot(Base):
    __tablename__ = "vision_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(Integer, ForeignKey("vision_sessions.id"))
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    image_path: Mapped[str] = mapped_column(Text)


class StrategyProfile(Base):
    __tablename__ = "strategy_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(255))
    rules_json: Mapped[dict] = mapped_column(JSON)
    watchlist: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    time_horizon: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TradeConfig(Base):
    __tablename__ = "trade_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    max_position_size: Mapped[float] = mapped_column(Float, default=1000.0)
    max_daily_loss: Mapped[float] = mapped_column(Float, default=500.0)
    max_trades_per_day: Mapped[int] = mapped_column(Integer, default=5)
    instrument_whitelist: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    paper_trading_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    trading_mode: Mapped[str] = mapped_column(String(20), default="PAPER")
    live_toggle: Mapped[bool] = mapped_column(Boolean, default=False)
    live_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    live_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class BrokerAccount(Base):
    __tablename__ = "broker_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    provider: Mapped[str] = mapped_column(String(50))
    token_enc: Mapped[str] = mapped_column(Text)
    capabilities: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TradeProposal(Base):
    __tablename__ = "trade_proposals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    strategy_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("strategy_profiles.id"), nullable=True)
    instrument: Mapped[str] = mapped_column(String(50))
    side: Mapped[str] = mapped_column(String(10))
    size: Mapped[float] = mapped_column(Float)
    order_type: Mapped[str] = mapped_column(String(20))
    limit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    rationale_md: Mapped[str] = mapped_column(Text)
    sources_json: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    risk_md: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    uncertainty: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TradeExecution(Base):
    __tablename__ = "trade_executions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    proposal_id: Mapped[int] = mapped_column(Integer, ForeignKey("trade_proposals.id"))
    broker_account_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("broker_accounts.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="prepared")
    order_payload_json: Mapped[dict] = mapped_column(JSON)
    execution_payload_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    paper: Mapped[bool] = mapped_column(Boolean, default=True)
    placed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    filled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    realized_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TradePostmortem(Base):
    __tablename__ = "trade_postmortems"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    execution_id: Mapped[int] = mapped_column(Integer, ForeignKey("trade_executions.id"))
    reason: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(50))
    error_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    suggested_adjustment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class MemoryNode(Base):
    __tablename__ = "memory_nodes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    category: Mapped[str] = mapped_column(String(50))
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class MemoryLink(Base):
    __tablename__ = "memory_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    source_node_id: Mapped[int] = mapped_column(Integer, ForeignKey("memory_nodes.id"))
    target_node_id: Mapped[int] = mapped_column(Integer, ForeignKey("memory_nodes.id"))
    relation: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class FileAsset(Base):
    __tablename__ = "file_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    original_path: Mapped[str] = mapped_column(Text)
    stored_path: Mapped[str] = mapped_column(Text)
    mime: Mapped[str] = mapped_column(String(255))
    size: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    modified_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    owner_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))

class AssetTag(Base):
    __tablename__ = "asset_tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_id: Mapped[int] = mapped_column(Integer, ForeignKey("file_assets.id"))
    tag: Mapped[str] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AssetSummary(Base):
    __tablename__ = "asset_summaries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_id: Mapped[int] = mapped_column(Integer, ForeignKey("file_assets.id"))
    summary: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    source: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AssetFolder(Base):
    __tablename__ = "asset_folders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    rule_json: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AssetText(Base):
    __tablename__ = "asset_texts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_id: Mapped[int] = mapped_column(Integer, ForeignKey("file_assets.id"))
    text: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(50))
    search_vector: Mapped[str | None] = mapped_column(SearchVector, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AssetChunk(Base):
    __tablename__ = "asset_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_id: Mapped[int] = mapped_column(Integer, ForeignKey("file_assets.id"))
    chunk_index: Mapped[int] = mapped_column(Integer)
    chunk_text: Mapped[str] = mapped_column(Text)
    chunk_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ImageEmbedding(Base):
    __tablename__ = "image_embeddings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_id: Mapped[int] = mapped_column(Integer, ForeignKey("file_assets.id"))
    embedding_vector: Mapped[list[float]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PersonLabel(Base):
    __tablename__ = "person_labels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    display_name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class FaceEmbedding(Base):
    __tablename__ = "face_embeddings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_label_id: Mapped[int] = mapped_column(Integer, ForeignKey("person_labels.id"))
    embedding_vector: Mapped[list[float]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class FaceTrack(Base):
    __tablename__ = "face_tracks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(Integer, ForeignKey("vision_sessions.id"))
    track_id: Mapped[str] = mapped_column(String(128))
    last_seen_ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    bbox_json: Mapped[dict] = mapped_column(JSON)
    embedding_vector: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    person_label_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("person_labels.id"), nullable=True)


class FaceInstance(Base):
    __tablename__ = "face_instances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_id: Mapped[int] = mapped_column(Integer, ForeignKey("file_assets.id"))
    face_id: Mapped[int] = mapped_column(Integer)
    bbox_json: Mapped[dict] = mapped_column(JSON)
    face_embedding_vector: Mapped[list[float]] = mapped_column(JSON)
    person_label_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("person_labels.id"), nullable=True)
    frame_time_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class FileEmbedding(Base):
    __tablename__ = "file_embeddings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_id: Mapped[int] = mapped_column(Integer, ForeignKey("file_assets.id"))
    embedding_vector: Mapped[list[float]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class EmailHistory(Base):
    __tablename__ = "email_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    message_id: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    thread_id: Mapped[str] = mapped_column(String(255), index=True)
    subject: Mapped[str] = mapped_column(String(255))
    from_email: Mapped[str] = mapped_column(String(255))
    to_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    received_at: Mapped[str] = mapped_column(String(255))
    snippet: Mapped[str] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    entities_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    embedding_vector: Mapped[list[float]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WorldIndexRun(Base):
    __tablename__ = "world_index_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    index_type: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(50))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stats_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class WorldQueryLog(Base):
    __tablename__ = "world_query_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    query_text: Mapped[str] = mapped_column(Text)
    results_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WorldFeedback(Base):
    __tablename__ = "world_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    query_log_id: Mapped[int] = mapped_column(Integer, ForeignKey("world_query_logs.id"))
    selected_type: Mapped[str] = mapped_column(String(50))
    selected_id: Mapped[str] = mapped_column(String(255))
    feedback: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WorldEntityStat(Base):
    __tablename__ = "world_entity_stats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[str] = mapped_column(String(255))
    score: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class LearningItem(Base):
    __tablename__ = "learning_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    type: Mapped[LearningItemType] = mapped_column(Enum(LearningItemType))
    context_json: Mapped[dict] = mapped_column(JSON, default=dict)
    evidence_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class LearningAdjustment(Base):
    __tablename__ = "learning_adjustments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    learning_item_id: Mapped[int] = mapped_column(Integer, ForeignKey("learning_items.id"))
    proposal_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[LearningAdjustmentStatus] = mapped_column(
        Enum(LearningAdjustmentStatus),
        default=LearningAdjustmentStatus.PROPOSED,
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rollback_ref: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class VideoTranscript(Base):
    __tablename__ = "video_transcripts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_id: Mapped[int] = mapped_column(Integer, ForeignKey("file_assets.id"))
    segments_json: Mapped[list[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class VideoKeyframe(Base):
    __tablename__ = "video_keyframes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_id: Mapped[int] = mapped_column(Integer, ForeignKey("file_assets.id"))
    t: Mapped[float] = mapped_column(Float)
    frame_path: Mapped[str] = mapped_column(Text)
    embedding_vector: Mapped[list[float]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WorldStateSnapshot(Base):
    __tablename__ = "world_state_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    location_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    mobility_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    next_events_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    active_tasks_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    open_incidents_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    home_state_summary_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    comms_summary_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    market_summary_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    derived_risks_json: Mapped[list[str]] = mapped_column(JSON, default=list)


class WorldStateConfig(Base):
    __tablename__ = "world_state_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    refresh_intervals_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class HueBridgeConfig(Base):
    __tablename__ = "hue_bridge_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), unique=True)
    bridge_ip: Mapped[str] = mapped_column(String(255))
    token_enc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
