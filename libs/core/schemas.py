from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, EmailStr, Field

from .models import (
    ApprovalStatus,
    ConversationStatus,
    CommunicationStyle,
    FollowUpStatus,
    HudCardStatus,
    ImprovementGoalDirection,
    MemoryType,
    PreferenceAdjustmentStatus,
    TaskStatus,
    UserRole,
)


class GoalType(str, Enum):
    DAILY_BRIEFING = "daily_briefing"
    RESEARCH_BRIEF = "research_brief"
    SYSTEM_HEALTH_CHECK = "system_health_check"
    ACTIVATE_SCENE = "activate_scene"
    ASSISTANT_COMMAND = "assistant_command"
    VISION_QUESTION = "vision_question"
    INBOX_TRIAGE = "inbox_triage"
    DRAFT_REPLY = "draft_reply"
    SCHEDULE_MEETING = "schedule_meeting"
    RESCHEDULE_MEETING = "reschedule_meeting"
    PROPOSE_TIMES = "propose_times"
    IMPROVE_ATLAS = "improve_jarvis"


class RelationshipType(str, Enum):
    BOSS = "boss"
    COLLEAGUE = "colleague"
    CLIENT = "client"
    FRIEND = "friend"
    VENDOR = "vendor"
    UNKNOWN = "unknown"


class PlanStep(BaseModel):
    name: str
    action: str
    params: dict
    retries: int = 0
    timeout_seconds: int = 30
    requires_confirmation: bool = False


class ExecutionPlan(BaseModel):
    steps: list[PlanStep]


class GoalCreate(BaseModel):
    goal_type: GoalType
    payload: dict = Field(default_factory=dict)
    confirmed: bool = False


class UserCreate(BaseModel):
    email: EmailStr
    password: str
    role: UserRole = UserRole.GUEST


class UserRead(BaseModel):
    id: int
    email: EmailStr
    role: UserRole
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True


class DeviceCreate(BaseModel):
    name: str
    description: Optional[str] = None
    entity_id: Optional[str] = None
    location: Optional[str] = None
    capabilities: Optional[list[str]] = None
    state: Optional[dict] = None
    device_type: Optional[str] = None


class DeviceRead(DeviceCreate):
    id: int
    user_id: Optional[int] = None
    created_at: datetime

    class Config:
        from_attributes = True


class DeviceRegisterRequest(BaseModel):
    device_type: str
    name: str
    pairing_code: Optional[str] = None


class DeviceRegisterResponse(BaseModel):
    token: str
    scopes: list[str]
    device: DeviceRead


class DevicePairingStartRequest(BaseModel):
    device_token: str


class DevicePairingStartResponse(BaseModel):
    pairing_token: str
    short_code: str
    qr_payload: str
    expires_at: datetime

class PairingStartResponse(BaseModel):
    pairing_code: str
    expires_at: datetime


class PairingDisableResponse(BaseModel):
    disabled: bool



class DevicePairingCompleteRequest(BaseModel):
    pairing_token: str


class DevicePairingCompleteResponse(BaseModel):
    device_token: str
    scopes: list[str]


class DeviceTokenRotateResponse(BaseModel):
    token: str
    scopes: list[str]
    device: DeviceRead


class DeviceRevokeResponse(BaseModel):
    revoked: bool


class SafeApplyRequest(BaseModel):
    patch_id: str
    run_tests: bool = True
    test_selector: Optional[str] = None
    restart_services: bool = True


class SafeApplyStep(BaseModel):
    name: str
    status: str
    detail: Optional[str] = None


class SafeApplyResponse(BaseModel):
    status: str
    patch_id: str
    backup_id: Optional[str] = None
    rollback: bool = False
    test_output: Optional[str] = None
    error: Optional[str] = None
    steps: list[SafeApplyStep]


class DataQueryFilters(BaseModel):
    collections: Optional[list[str]] = None
    limit: int = 20


class DataQueryRequest(BaseModel):
    q: str
    filters: Optional[DataQueryFilters] = None


class DataQueryResult(BaseModel):
    id: str
    collection: str
    title: str
    snippet: str
    created_at: Optional[datetime] = None
    metadata: Optional[dict] = None


class DataQueryResponse(BaseModel):
    results: list[DataQueryResult]


class DataExportRequest(BaseModel):
    result_ids: list[str]
    target_path: str
    mode: str = "copy"


class DataExportResult(BaseModel):
    result_id: str
    target_path: str
    mode: str


class DataExportResponse(BaseModel):
    results: list[DataExportResult]


class DataItemRead(BaseModel):
    id: str
    collection: str
    title: str
    content: str
    metadata: Optional[dict] = None


class AdminSqlRequest(BaseModel):
    query: str


class AdminSqlResponse(BaseModel):
    columns: list[str]
    rows: list[dict]
    duration_ms: float
    warning: Optional[str] = None


class UserLocationUpdate(BaseModel):
    lat: float
    lon: float
    accuracy: Optional[float] = None
    source: str


class UserLocationRead(BaseModel):
    lat: float
    lon: float
    accuracy: Optional[float] = None
    source: str
    updated_at: datetime

    class Config:
        from_attributes = True


class TaskCreate(BaseModel):
    name: str
    description: Optional[str] = None


class TaskRead(TaskCreate):
    id: int
    goal_type: Optional[str] = None
    goal_payload: Optional[dict] = None
    plan_json: Optional[dict] = None
    report_md: Optional[str] = None
    confirmed: bool = False
    created_at: datetime

    class Config:
        from_attributes = True


class TaskRunCreate(BaseModel):
    task_id: int


class TaskRunRead(BaseModel):
    id: int
    task_id: int
    status: TaskStatus
    started_at: Optional[datetime]
    finished_at: Optional[datetime]

    class Config:
        from_attributes = True


class StepRunCreate(BaseModel):
    task_run_id: int
    name: str


class StepRunRead(BaseModel):
    id: int
    task_run_id: int
    name: str
    status: TaskStatus
    output: Optional[str]

    class Config:
        from_attributes = True


class MemoryItemCreate(BaseModel):
    user_id: Optional[int] = None
    type: MemoryType = MemoryType.SEMANTIC
    content: str
    source: Optional[str] = None
    confidence: Optional[float] = None
    ttl_expires_at: Optional[datetime] = None
    tags: Optional[list[str]] = None


class MemoryItemRead(MemoryItemCreate):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class IncidentCreate(BaseModel):
    title: str
    description: Optional[str] = None


class IncidentRead(IncidentCreate):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class SettingCreate(BaseModel):
    key: str
    value: str


class SettingRead(SettingCreate):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class AutonomySettingsRead(BaseModel):
    autonomy_level: str
    allowed_low_risk_actions: list[str]
    quiet_hours: dict
    action_policies: dict[str, str]
    confidence_thresholds: dict[str, float]


class AutonomySettingsUpdate(BaseModel):
    autonomy_level: Optional[str] = None
    allowed_low_risk_actions: Optional[list[str]] = None
    quiet_hours: Optional[dict] = None
    action_policies: Optional[dict[str, str]] = None
    confidence_thresholds: Optional[dict[str, float]] = None




class AutonomyPolicyRead(BaseModel):
    enabled: bool
    max_level: int
    overrides: dict[str, int]


class AutonomyPolicyUpdate(BaseModel):
    enabled: Optional[bool] = None
    max_level: Optional[int] = None
    overrides: Optional[dict[str, int]] = None

class UndoActionResponse(BaseModel):
    status: str
    action_type: Optional[str] = None
    undo_id: Optional[int] = None


class AutonomyDecisionEvaluateRequest(BaseModel):
    action_type: str
    payload: dict = Field(default_factory=dict)
    confidence: Optional[float] = None
    requires_confirmation: bool = False


class AutonomyDecisionRead(BaseModel):
    allowed: bool
    requires_approval: bool
    risk: str
    reason: Optional[str] = None
    needs_clarification: bool = False
    clarification_question: Optional[str] = None
    confidence_input: Optional[float] = None
    confidence_effective: Optional[float] = None
    confidence_bias: float = 0.0
    preference_bias: float = 0.0
    bias_breakdown: dict[str, float] = Field(default_factory=dict)


class AutonomyFeedbackRequest(BaseModel):
    action_type: str
    outcome: str


class AutonomyFeedbackResponse(BaseModel):
    status: str
    action_type: str
    outcome: str


class SetupStateRead(BaseModel):
    step: str
    completed_at: Optional[datetime] = None
    metadata: Optional[dict] = None
    completed: bool = False


class SetupStatusResponse(BaseModel):
    steps: list[SetupStateRead]


class SetupCompleteRequest(BaseModel):
    step: str
    metadata: Optional[dict] = None
    owner_email: Optional[EmailStr] = None
    owner_password: Optional[str] = None
    device_name: Optional[str] = None
    device_type: Optional[str] = None
    device_scopes: Optional[list[str]] = None
    language: Optional[str] = None
    wakeword: Optional[str] = None
    store_audio_default: Optional[bool] = None
    store_transcript_default: Optional[bool] = None
    retention_days_transcripts: Optional[int] = None
    retention_days_summaries: Optional[int] = None
    retention_days_vision_observations: Optional[int] = None
    retention_days_vision_snapshots: Optional[int] = None


class SetupCompleteResponse(BaseModel):
    state: SetupStateRead
    device_token: Optional[str] = None
    pairing_token: Optional[str] = None
    pairing_expires_at: Optional[datetime] = None


class SetupDiagnosticsResponse(BaseModel):
    ok: bool
    results: dict

class AuditLogRead(BaseModel):
    id: int
    actor_id: Optional[int]
    action: str
    path: str
    method: str
    correlation_id: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class SmalltalkSetting(BaseModel):
    enabled: bool


class SmalltalkLogRead(BaseModel):
    id: int
    user_id: Optional[int]
    decision: str
    style: str
    text: str
    confidence: float
    reason: str
    created_at: datetime

    class Config:
        from_attributes = True


class DeviceActionRequest(BaseModel):
    capability: str
    state: dict
    confirmed: bool = False


class SceneActivateRequest(BaseModel):
    scene: str
    confirmed: bool = False


class MemorySearchResult(BaseModel):
    items: list[MemoryItemRead]


class MemoryNodeCreate(BaseModel):
    category: str
    title: Optional[str] = None
    content: str
    tags: Optional[list[str]] = None


class MemoryNodeRead(BaseModel):
    id: int
    category: str
    title: Optional[str] = None
    content: str
    tags: Optional[list[str]] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class MemoryLinkCreate(BaseModel):
    source_node_id: int
    target_node_id: int
    relation: str


class MemoryLinkRead(BaseModel):
    id: int
    source_node_id: int
    target_node_id: int
    relation: str
    created_at: datetime

    class Config:
        from_attributes = True


class MemoryRetrieveRequest(BaseModel):
    query: str
    categories: Optional[list[str]] = None
    limit: int = 5


class MemoryRetrieveResponse(BaseModel):
    nodes: list[MemoryNodeRead]
    links: list[MemoryLinkRead]
    context_md: str


class FileAssetRead(BaseModel):
    id: int
    sha256: str
    original_path: str
    stored_path: str
    mime: str
    size: int
    created_at: datetime
    modified_at: datetime

    class Config:
        from_attributes = True



class AssetSummaryRead(BaseModel):
    id: int
    summary: str
    language: Optional[str] = None
    source: str
    created_at: datetime

    class Config:
        from_attributes = True


class AssetTagRead(BaseModel):
    id: int
    tag: str
    source: str
    created_at: datetime

    class Config:
        from_attributes = True


class FileAssetDetail(FileAssetRead):
    tags: list[AssetTagRead] = []
    summary: AssetSummaryRead | None = None


class AssetFolderCreate(BaseModel):
    name: str
    rule_json: dict


class AssetFolderUpdate(BaseModel):
    name: Optional[str] = None
    rule_json: Optional[dict] = None


class AssetFolderRead(BaseModel):
    id: int
    name: str
    rule_json: dict
    created_at: datetime

    class Config:
        from_attributes = True


class FolderRuleProposal(BaseModel):
    name: str
    rule_json: dict
    reason: str


class DevProjectCreate(BaseModel):
    name: str
    repo_url_or_path: str
    stack: Optional[str] = None
    goals: Optional[list[str]] = None
    tasks: Optional[list[dict]] = None


class DevProjectRead(BaseModel):
    id: int
    name: str
    repo_url_or_path: str
    stack: Optional[str] = None
    goals: Optional[list[str]] = None
    tasks: Optional[list[dict]] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DevPlanRequest(BaseModel):
    goals: list[str]


class DevPlanRead(BaseModel):
    id: int
    project_id: int
    architecture_md: str
    tickets_json: list[dict]
    created_at: datetime

    class Config:
        from_attributes = True


class DevPatchCreate(BaseModel):
    project_id: int
    files: list[str]
    diff: str


class DevPatchRead(BaseModel):
    id: int
    project_id: int
    files_json: list[str]
    diff: str
    status: str
    created_at: datetime

    class Config:
        from_attributes = True


class DevRunRequest(BaseModel):
    command: str


class DevRunResult(BaseModel):
    id: Optional[int] = None
    approval_id: Optional[int] = None
    command: str
    stdout: str
    stderr: str
    exit_code: int

    class Config:
        from_attributes = True


class DevRunRead(DevRunResult):
    created_at: datetime


class BackupSnapshotRead(BaseModel):
    id: int
    backup_id: str
    path: str
    metadata_json: dict
    created_at: datetime

    class Config:
        from_attributes = True


class ReleaseRead(BaseModel):
    id: int
    version: str
    status: str
    artifacts_json: Optional[dict] = None
    created_at: datetime

    class Config:
        from_attributes = True


class DeploymentAttemptRead(BaseModel):
    id: int
    release_id: int
    status: str
    logs_json: list[dict]
    rollback_performed: bool
    created_at: datetime

    class Config:
        from_attributes = True


class ReleaseDeployRequest(BaseModel):
    version: str
    use_built_images_only: bool = False


class IdeaCreate(BaseModel):
    title: str
    description: str
    source: Optional[str] = "text"


class IdeaEvaluation(BaseModel):
    value: str
    feasibility: str
    risk: str
    next_steps: list[str]


class IdeaRead(BaseModel):
    id: int
    title: str
    description: str
    source: str
    status: str
    evaluation_json: Optional[dict] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DecisionLogCreate(BaseModel):
    decision: str
    rationale: str
    alternatives: Optional[list[str]] = None


class DecisionLogRead(BaseModel):
    id: int
    idea_id: int
    decision: str
    rationale: str
    alternatives_json: Optional[list[str]] = None
    decided_at: datetime

    class Config:
        from_attributes = True


class VaultExportRequest(BaseModel):
    asset_ids: list[int]
    target_path: str
    mode: str
    approval_id: Optional[int] = None


class VaultStructuredExportRequest(BaseModel):
    asset_ids: list[int]
    topic: str
    base_path: Optional[str] = None
    mode: str
    approval_id: Optional[int] = None


class VaultExportResult(BaseModel):
    asset_id: int
    target_path: str
    mode: str


class AssetTextRead(BaseModel):
    id: int
    asset_id: int
    text: str
    language: Optional[str] = None
    extraction_method: str
    created_at: datetime

    class Config:
        from_attributes = True


class AssetChunkRead(BaseModel):
    id: int
    asset_id: int
    chunk_index: int
    chunk_text: str
    chunk_hash: str
    created_at: datetime

    class Config:
        from_attributes = True


class VaultSearchResult(BaseModel):
    asset_id: int
    snippet: str
    score: Optional[float] = None
    metadata: Optional[dict] = None


class VaultSearchResponse(BaseModel):
    results: list[VaultSearchResult]


class VaultPreviewResponse(BaseModel):
    asset_id: int
    preview_text: str
    language: Optional[str] = None
    extraction_method: Optional[str] = None


class ImageEmbeddingRead(BaseModel):
    id: int
    asset_id: int
    embedding_vector: list[float]
    created_at: datetime

    class Config:
        from_attributes = True


class FaceInstanceRead(BaseModel):
    id: int
    asset_id: int
    face_id: int
    bbox_json: dict
    person_label_id: Optional[int] = None
    created_at: datetime

    class Config:
        from_attributes = True


class PersonLabelCreate(BaseModel):
    display_name: str


class PersonLabelRead(BaseModel):
    id: int
    display_name: str
    created_at: datetime

    class Config:
        from_attributes = True


class PersonAssignRequest(BaseModel):
    asset_id: int
    face_id: int
    person_label_id: int


class PersonAssignCurrentFaceRequest(BaseModel):
    session_id: int
    display_name: Optional[str] = None
    person_label_id: Optional[int] = None


class PersonPersistLabelRequest(BaseModel):
    person_label_id: int


class PersonForgetResponse(BaseModel):
    deleted_embeddings: int


class FaceTrackUpsertRequest(BaseModel):
    track_id: str
    last_seen_ts: Optional[datetime] = None
    bbox_json: dict
    embedding_vector: Optional[list[float]] = None
    person_label_id: Optional[int] = None


class FaceTrackRead(BaseModel):
    session_id: int
    track_id: str
    last_seen_ts: datetime
    bbox_json: dict
    person_label_id: Optional[int] = None

    class Config:
        from_attributes = True


class VideoTranscriptRead(BaseModel):
    asset_id: int
    segments_json: list[dict]
    created_at: datetime

    class Config:
        from_attributes = True


class VideoKeyframeRead(BaseModel):
    asset_id: int
    t: float
    frame_path: str
    created_at: datetime

    class Config:
        from_attributes = True


class VideoClipRead(BaseModel):
    t_start: float
    t_end: float
    text: str


class VideoClipResponse(BaseModel):
    asset_id: int
    clips: list[VideoClipRead]


class VideoExportRequest(BaseModel):
    t_start: float
    t_end: float
    target_path: str

class MemoryForget(BaseModel):
    type: Optional[MemoryType] = None
    source: Optional[str] = None
    tag: Optional[str] = None


class OAuthAccountRead(BaseModel):
    id: int
    provider: str
    user_id: int
    account_email: Optional[str] = None
    scopes: list[str]
    expires_at: Optional[datetime]
    created_at: datetime

    class Config:
        from_attributes = True


class EmailSearchResult(BaseModel):
    messages: list[dict]


class EmailDraftCreate(BaseModel):
    to: list[str]
    subject: str
    body: str
    memory_query: Optional[str] = None


class EmailDraftRead(BaseModel):
    id: int
    provider: str
    external_id: str
    to: list[str]
    subject: str
    status: str
    task_id: int
    created_at: datetime
    confirmation_token: Optional[str] = None

    class Config:
        from_attributes = True


class CalendarEventRead(BaseModel):
    id: str
    title: str
    start: str
    end: str
    location: Optional[str] = None
    attendees: list[str]


class CalendarEventCreate(BaseModel):
    title: str
    start: str
    end: str
    location: Optional[str] = None
    attendees: list[str] = Field(default_factory=list)


class CalendarEventUpdate(BaseModel):
    changes: dict
    confirmation_token: Optional[str] = None


class CalendarFreeResponse(BaseModel):
    slots: list[dict]


class CalendarProposeRequest(BaseModel):
    time_from: str = Field(alias="from")
    time_to: str = Field(alias="to")
    duration_minutes: int = 30
    preference: str = "any"
    max_options: int = 4


class CalendarProposeOption(BaseModel):
    start: str
    end: str
    label: str


class CalendarProposeResponse(BaseModel):
    options: list[CalendarProposeOption]
    preference: str = "any"


class ResearchReportCreate(BaseModel):
    query: str


class ResearchReportRead(BaseModel):
    id: int
    task_id: int
    query: str
    sources_json: list[dict]
    summary_md: str
    created_at: datetime

    class Config:
        from_attributes = True


class CallStartRequest(BaseModel):
    to_number: str
    caller_id: str
    confirmation_token: Optional[str] = None


class CallStatusRead(BaseModel):
    id: int
    call_id: str
    status: str
    created_at: datetime

    class Config:
        from_attributes = True


class CallTranscriptRead(BaseModel):
    transcript: Optional[str]


class CallSummaryRead(BaseModel):
    summary: Optional[str]


class CallRecordRead(BaseModel):
    id: int
    call_id: str
    to_number: str
    caller_id: str
    status: str
    routing_action: Optional[str] = None
    caller_name: Optional[str] = None
    consent_required: Optional[bool] = None
    consent_granted: Optional[bool] = None
    consent_note: Optional[str] = None
    transcript: Optional[str] = None
    summary: Optional[str] = None
    created_at: datetime


class CallStartResponse(CallRecordRead):
    confirmation_token: str


class CallPolicyRead(BaseModel):
    vip_numbers: Optional[list[str]] = None
    blocked_numbers: Optional[list[str]] = None
    office_hours: Optional[dict] = None
    unknown_action: str
    scheduling_permission: bool


class CallPolicyUpdate(BaseModel):
    vip_numbers: Optional[list[str]] = None
    blocked_numbers: Optional[list[str]] = None
    office_hours: Optional[dict] = None
    unknown_action: Optional[str] = None
    scheduling_permission: Optional[bool] = None


class PrivacyPolicyRead(BaseModel):
    store_audio_default: bool
    store_transcript_default: bool
    retention_days_transcripts: int
    retention_days_summaries: int
    retention_days_vision_observations: int
    retention_days_vision_snapshots: int
    auto_purge_enabled: bool


class PrivacyPolicyUpdate(BaseModel):
    store_audio_default: Optional[bool] = None
    store_transcript_default: Optional[bool] = None
    retention_days_transcripts: Optional[int] = None
    retention_days_summaries: Optional[int] = None
    retention_days_vision_observations: Optional[int] = None
    retention_days_vision_snapshots: Optional[int] = None
    auto_purge_enabled: Optional[bool] = None


class PrivacyPurgeResponse(BaseModel):
    deleted_transcript_segments: int
    deleted_summaries: int
    deleted_vision_observations: int
    deleted_vision_snapshots: int


class VisionSessionRead(BaseModel):
    id: int
    status: str
    started_at: datetime
    ended_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class VisionSessionStartResponse(BaseModel):
    session_id: int
    status: str
    started_at: datetime


class VisionSessionStopRequest(BaseModel):
    session_id: int


class VisionObservationRead(BaseModel):
    session_id: int
    ts: datetime
    ocr_text: Optional[str] = None
    objects_json: Optional[list[dict]] = None
    scene_summary: Optional[str] = None


class VisionSnapshotCreate(BaseModel):
    approval_id: int
    image_base64: str
    ts: Optional[datetime] = None


class VisionSnapshotRead(BaseModel):
    id: int
    session_id: int
    ts: datetime
    image_path: str

    class Config:
        from_attributes = True


class CaptureSegmentCreate(BaseModel):
    text: str
    ts: Optional[datetime] = None


class CaptureStatusRead(BaseModel):
    listening: bool
    multi_speaker: bool
    persistence_locked: bool
    unlock_pending: bool
    buffer_entries: int
    buffer_chars: int
    last_persisted_at: Optional[datetime] = None


class CapturePersistRequest(BaseModel):
    mode: str


class CapturePersistResponse(BaseModel):
    session_id: int
    summary: ConversationSummaryRead
    persisted_at: datetime


class CaptureWipeResponse(BaseModel):
    wiped: bool

    class Config:
        from_attributes = True


class VisionObservationCreate(BaseModel):
    ts: Optional[datetime] = None
    ocr_text: Optional[str] = None
    objects_json: Optional[list[dict]] = None
    scene_summary: Optional[str] = None


class CallResolveRequest(BaseModel):
    record_id: Optional[int] = None
    call_id: Optional[str] = None
    action: str
    reason: Optional[str] = None
    transcript: Optional[str] = None
    follow_up_in_days: Optional[int] = None
    schedule_window: Optional[dict] = None
    schedule_title: Optional[str] = None
    schedule_attendees: Optional[list[str]] = None
    schedule_duration_minutes: Optional[int] = None
    schedule_preference: Optional[str] = None
    schedule_options_requested: Optional[int] = None


class SessionCreate(BaseModel):
    type: str
    started_at: Optional[datetime] = None


class SessionRead(BaseModel):
    id: int
    type: str = Field(alias="session_type")
    started_at: datetime
    language: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True
        populate_by_name = True


class AssistantCommandRequest(BaseModel):
    session_id: Optional[int] = None
    text: str
    channel: str = "voice"
    push_to_talk: bool = False
    device_id: Optional[int] = None
    language: Optional[str] = None
    response_language: Optional[str] = None


class WakewordEventRequest(BaseModel):
    session_id: Optional[int] = None
    device_id: Optional[int] = None


class WakewordEventResponse(BaseModel):
    expires_at: datetime


class AssistantQueryRequest(BaseModel):
    text: str
    limit: int = 10


class AssistantCard(BaseModel):
    id: Optional[int] = None
    card_type: str
    payload: dict
    priority: int = 50


class AssistantResponse(BaseModel):
    text: str
    language: str = "en"
    cards: list[AssistantCard] = Field(default_factory=list)


class MobilityProfileUpdate(BaseModel):
    default_mode: Optional[str] = None
    buffer_minutes: Optional[int] = None
    preferences_json: Optional[dict] = None


class MobilityProfileRead(BaseModel):
    default_mode: str
    buffer_minutes: int
    preferences_json: Optional[dict] = None
    updated_at: datetime

    class Config:
        from_attributes = True


class NavigationStartRequest(BaseModel):
    destination: str


class NavigationSessionRead(BaseModel):
    id: int
    destination: str
    origin: Optional[str] = None
    mode: str
    eta_minutes: Optional[int] = None
    next_step: Optional[str] = None
    status: str
    started_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class HomeAssistantConfigUpdate(BaseModel):
    base_url: str
    token: str


class HomeAssistantConfigRead(BaseModel):
    base_url: str
    updated_at: datetime

    class Config:
        from_attributes = True


class HueBridge(BaseModel):
    id: str | None = None
    ip: str


class HueConfigUpdate(BaseModel):
    bridge_ip: str
    username: str


class HueConfigRead(BaseModel):
    bridge_ip: str
    updated_at: datetime

    class Config:
        from_attributes = True


class HueLight(BaseModel):
    id: str
    name: str
    is_on: bool
    brightness: int | None = None


class HueScene(BaseModel):
    id: str
    name: str


class HueActionRequest(BaseModel):
    light_id: str | None = None
    scene_id: str | None = None
    on: bool | None = None


class SmartHomeActionRequest(BaseModel):
    entity_id: str
    domain: str
    service: str


class AlexaCommandRequest(BaseModel):
    command: str
    parameters: dict = Field(default_factory=dict)


class AlexaCommandResponse(BaseModel):
    status: str
    request_id: Optional[str] = None
    detail: Optional[str] = None
    payload: Optional[dict] = None


class AlexaSkillRequest(BaseModel):
    utterance: str
    session_id: Optional[int] = None


class AlexaSkillResponse(BaseModel):
    response_text: str


class StrategyProfileCreate(BaseModel):
    name: str
    rules_json: dict
    watchlist: Optional[list[str]] = None
    time_horizon: Optional[str] = None
    notes: Optional[str] = None


class StrategyProfileUpdate(BaseModel):
    name: Optional[str] = None
    rules_json: Optional[dict] = None
    watchlist: Optional[list[str]] = None
    time_horizon: Optional[str] = None
    notes: Optional[str] = None


class StrategyProfileRead(BaseModel):
    id: int
    name: str
    rules_json: dict
    watchlist: Optional[list[str]] = None
    time_horizon: Optional[str] = None
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class TradeConfigUpdate(BaseModel):
    max_position_size: Optional[float] = None
    max_daily_loss: Optional[float] = None
    max_trades_per_day: Optional[int] = None
    instrument_whitelist: Optional[list[str]] = None
    paper_trading_enabled: Optional[bool] = None
    trading_mode: Optional[str] = None
    live_toggle: Optional[bool] = None


class TradeConfigRead(BaseModel):
    max_position_size: float
    max_daily_loss: float
    max_trades_per_day: int
    instrument_whitelist: Optional[list[str]] = None
    paper_trading_enabled: bool
    trading_mode: str
    live_toggle: bool
    live_enabled: bool
    live_confirmed_at: Optional[datetime] = None
    updated_at: datetime

    class Config:
        from_attributes = True




class BacktestRequest(BaseModel):
    instrument: str
    strategy_id: Optional[int] = None
    strategy_type: Optional[str] = None
    lookback_days: Optional[int] = 90


class BacktestMetrics(BaseModel):
    instrument: str
    strategy: str
    trades: int
    win_rate: float
    total_return: float
    average_return: float
    max_drawdown: float


class TradePostmortemRead(BaseModel):
    id: int
    execution_id: int
    reason: str
    outcome: str
    error_type: Optional[str] = None
    suggested_adjustment: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True

class BrokerAccountCreate(BaseModel):
    provider: str
    token: str
    capabilities: Optional[list[str]] = None


class BrokerAccountRead(BaseModel):
    id: int
    provider: str
    capabilities: Optional[list[str]] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class TradeProposalCreate(BaseModel):
    strategy_id: Optional[int] = None
    instrument: str
    side: str
    order_type: str
    limit_price: Optional[float] = None
    thesis: str
    entry: str
    exit: str
    stop: Optional[str] = None
    target: Optional[str] = None
    position_sizing: Optional[str] = None
    size: Optional[float] = None
    risk_limits: str
    confidence: float
    uncertainty: str
    invalidation: Optional[str] = None
    research_query: Optional[str] = None
    memory_query: Optional[str] = None


class TradeProposalRead(BaseModel):
    id: int
    strategy_id: Optional[int] = None
    instrument: str
    side: str
    size: float
    order_type: str
    limit_price: Optional[float] = None
    rationale_md: str
    sources_json: Optional[list[dict]] = None
    risk_md: str
    confidence: float
    uncertainty: str
    status: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class TradeApprovalRequest(BaseModel):
    explicit_command: bool


class TradeExecutionRead(BaseModel):
    id: int
    proposal_id: int
    broker_account_id: Optional[int] = None
    status: str
    order_payload_json: dict
    execution_payload_json: Optional[dict] = None
    paper: bool
    placed_at: Optional[datetime] = None
    filled_at: Optional[datetime] = None
    realized_pnl: Optional[float] = None
    created_at: datetime

    class Config:
        from_attributes = True


class MarketIntelResponse(BaseModel):
    query: str
    summary_md: str
    sources: list[dict]


class MarketDataResponse(BaseModel):
    ticker: str
    price: Optional[float] = None
    source: str


class BrokerPositionRead(BaseModel):
    instrument: str
    quantity: float
    realized_pnl: float
    average_price: Optional[float] = None


class CognitiveMirrorMetric(BaseModel):
    label: str
    value: int


class CognitiveMirrorReport(BaseModel):
    summary_md: str
    metrics: list[CognitiveMirrorMetric]
    examples: list[str]


class FireTvCommandRequest(BaseModel):
    command: str
    entity_id: Optional[str] = None
    parameters: dict = Field(default_factory=dict)
    delay_minutes: Optional[int] = None
    activity: Optional[str] = None


class FireTvCommandResponse(BaseModel):
    status: str
    scheduled_for: Optional[datetime] = None
    commands: Optional[list[dict]] = None


class PcControlActionRequest(BaseModel):
    action: str
    params: dict = Field(default_factory=dict)
    summary_md: Optional[str] = None


class PcControlActionResponse(BaseModel):
    status: str
    approval_id: int
    action_type: str


class PcControlPlanRequest(BaseModel):
    steps: list[dict] = Field(default_factory=list)
    summary_md: Optional[str] = None
    rollback_on_failure: bool = True


class ApprovalRequestCreate(BaseModel):
    task_id: Optional[int] = None
    step_index: Optional[int] = None
    action_type: str
    action_payload_json: dict
    summary_md: str
    expires_at: Optional[datetime] = None


class ApprovalRequestRead(BaseModel):
    id: int
    task_id: Optional[int] = None
    step_index: Optional[int] = None
    action_intent_id: Optional[int] = None
    action_type: str
    action_payload_json: dict
    summary_md: str
    status: ApprovalStatus
    created_at: datetime
    expires_at: Optional[datetime] = None
    approved_at: Optional[datetime] = None
    rejected_at: Optional[datetime] = None
    risk_label: Optional[str] = None
    rollback_hint: Optional[str] = None
    approval_tier: Optional[str] = None
    execution_feedback: Optional[dict] = None

    class Config:
        from_attributes = True


class ApprovalDecision(BaseModel):
    reason: Optional[str] = None
    approval_code: Optional[str] = None


class ConversationStartRequest(BaseModel):
    channel: str


class ConversationStartResponse(BaseModel):
    session_id: int
    status: ConversationStatus
    prompt_text: str


class ConversationConsentRequest(BaseModel):
    session_id: int
    granted: bool
    given_by: str = "user"
    consent_text: Optional[str] = None
    channel: str = "voice"
    scope: Optional[str] = None


class ConversationSegmentCreate(BaseModel):
    session_id: int
    t_start: float
    t_end: float
    text: str


class ConversationStopRequest(BaseModel):
    session_id: int


class ConversationSaveRequest(BaseModel):
    session_id: int
    confirm: bool = False
    summary_md: Optional[str] = None
    decisions: list[dict] = Field(default_factory=list)
    action_items: list[dict] = Field(default_factory=list)
    follow_ups: list[dict] = Field(default_factory=list)
    entities: list[dict] = Field(default_factory=list)
    confirm_entities: bool = False


class ConversationDiscardRequest(BaseModel):
    session_id: int


class ConversationEntityDecisionRequest(BaseModel):
    accepted_ids: list[str] = Field(default_factory=list)
    rejected_ids: list[str] = Field(default_factory=list)


class ConsentRecordRead(BaseModel):
    id: int
    consent_text: Optional[str] = None
    given_by: Optional[str] = None
    channel: str
    outcome: str
    scope: Optional[str] = None
    ts: datetime

    class Config:
        from_attributes = True


class TranscriptSegmentRead(BaseModel):
    id: int
    t_start: float
    t_end: float
    text: str

    class Config:
        from_attributes = True


class ConversationSummaryRead(BaseModel):
    summary_md: str
    decisions_json: list[dict]
    actions_json: list[dict]
    follow_ups_json: list[dict]
    entities_json: list[dict]
    quotes_json: list[str]
    segment_ids_json: list[int]

    class Config:
        from_attributes = True


class ConversationSessionRead(BaseModel):
    id: int
    channel: str
    status: ConversationStatus
    started_at: datetime
    ended_at: Optional[datetime] = None
    audio_enabled: bool
    multi_speaker_detected: bool = False
    persistence_locked: bool = False
    persistence_unlocked_at: Optional[datetime] = None
    consent_records: list[ConsentRecordRead] = Field(default_factory=list)
    transcript_segments: list[TranscriptSegmentRead] = Field(default_factory=list)
    summary: Optional[ConversationSummaryRead] = None

    class Config:
        from_attributes = True


class ToneProfileCreate(BaseModel):
    name: str
    rules_json: dict
    example_pairs: Optional[list[dict]] = None


class ToneProfileUpdate(BaseModel):
    name: Optional[str] = None
    rules_json: Optional[dict] = None
    example_pairs: Optional[list[dict]] = None


class ToneProfileRead(BaseModel):
    id: int
    name: str
    rules_json: dict
    example_pairs: Optional[list[dict]] = None

    class Config:
        from_attributes = True


class ContactProfileRead(BaseModel):
    id: int
    email: str
    display_name: Optional[str] = None
    relationship_type: RelationshipType
    tone_profile_id: Optional[int] = None
    preferences_json: Optional[dict] = None

    class Config:
        from_attributes = True


class ContactRead(BaseModel):
    id: int
    name: str
    primary_email: Optional[str] = None
    emails_json: Optional[list[str]] = None
    phones_json: Optional[list[str]] = None
    company: Optional[str] = None
    role: Optional[str] = None
    relationship_type: RelationshipType = RelationshipType.UNKNOWN
    tone_profile_id: Optional[int] = None

    class Config:
        from_attributes = True


class ContactUpdate(BaseModel):
    name: Optional[str] = None
    primary_email: Optional[str] = None
    emails_json: Optional[list[str]] = None
    phones_json: Optional[list[str]] = None
    company: Optional[str] = None
    role: Optional[str] = None
    relationship_type: Optional[RelationshipType] = None
    tone_profile_id: Optional[int] = None


class RelationshipRead(BaseModel):
    id: int
    contact_id: int
    context: str
    trust_level: int
    communication_style: CommunicationStyle
    notes: Optional[str] = None

    class Config:
        from_attributes = True


class FollowUpRead(BaseModel):
    id: int
    contact_id: Optional[int] = None
    source: str
    due_at: datetime
    suggested_action: str
    status: FollowUpStatus
    priority: int
    created_at: datetime

    class Config:
        from_attributes = True


class FollowUpUpdate(BaseModel):
    due_at: Optional[datetime] = None
    suggested_action: Optional[str] = None
    status: Optional[FollowUpStatus] = None
    priority: Optional[int] = None


class WorkStyleRead(BaseModel):
    id: int
    preferred_response_speed: str
    meeting_density_preference: str
    deep_work_blocks: bool
    deep_work_block_length: Optional[int] = None
    decision_style: str
    language_preference_json: Optional[dict] = None
    interruption_tolerance: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class WorkStyleUpdate(BaseModel):
    preferred_response_speed: Optional[str] = None
    meeting_density_preference: Optional[str] = None
    deep_work_blocks: Optional[bool] = None
    deep_work_block_length: Optional[int] = None
    decision_style: Optional[str] = None
    language_preference_json: Optional[dict] = None
    interruption_tolerance: Optional[str] = None


class PreferenceAdjustmentRead(BaseModel):
    id: int
    what_changed: str
    before: str
    after: str
    frequency: int
    status: PreferenceAdjustmentStatus
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class PreferenceAdjustmentUpdate(BaseModel):
    status: PreferenceAdjustmentStatus


class UserBehaviorModelRead(BaseModel):
    writing_style_json: Optional[dict] = None
    scheduling_preferences_json: Optional[dict] = None
    response_time_norms_json: Optional[dict] = None
    common_corrections_json: Optional[dict] = None
    updated_at: datetime

    class Config:
        from_attributes = True


class ImprovementGoalCreate(BaseModel):
    direction: ImprovementGoalDirection
    description: str
    context: Optional[str] = None


class ImprovementGoalRead(BaseModel):
    id: int
    direction: ImprovementGoalDirection
    description: str
    context: Optional[str] = None
    active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ImprovementGoalUpdate(BaseModel):
    description: Optional[str] = None
    context: Optional[str] = None
    active: Optional[bool] = None


class DraftDiffCreate(BaseModel):
    source: str = "draft"
    draft_id: Optional[int] = None
    before_text: str
    after_text: str
    change_tags: Optional[list[str]] = None


class DraftDiffRead(BaseModel):
    id: int
    source: str
    draft_id: Optional[int] = None
    before_text: str
    after_text: str
    change_tags: Optional[list[str]] = None
    created_at: datetime

    class Config:
        from_attributes = True


class ConversationGraphRead(BaseModel):
    thread_id: str
    nodes: list[dict]
    edges: list[dict]
    facts: list[str]
    open_questions: list[str]


class EmailInboxItem(BaseModel):
    thread_id: str
    subject: str
    from_email: str
    snippet: str
    received_at: str
    suggested_action: str
    summary: str
    importance: int | None = None
    triage_category: str | None = None
    should_reply: bool | None = None
    triage_reasons: list[str] | None = None


class EmailThreadResponse(BaseModel):
    thread_id: str
    messages: list[dict]
    context_capsule: str
    facts: list[str]
    open_questions: list[str]
    project_id: Optional[int] = None
    project_capsule: Optional[str] = None


class ProjectContextRead(BaseModel):
    id: int
    name: str
    summary: str
    stakeholders: list[str]
    commitments: list[str]
    open_questions: list[str]
    next_actions: list[str]
    thread_ids: list[str] = Field(default_factory=list)
    updated_at: datetime

    class Config:
        from_attributes = True


class ProjectContextDetail(ProjectContextRead):
    capsule: Optional[str] = None


class DraftReplyRequest(BaseModel):
    thread_id: str
    stance: str
    constraints: Optional[str] = None


class DraftReplyOption(BaseModel):
    draft_id: str
    subject: str
    body: str
    tone: str


class DraftReplyResponse(BaseModel):
    options: list[DraftReplyOption]


class SendDraftRequest(BaseModel):
    draft_id: str


class TonePreviewRequest(BaseModel):
    text: str
    tone_profile_id: Optional[int] = None
    rules_json: Optional[dict] = None


class TonePreviewResponse(BaseModel):
    score: int
    violations: list[str]
    suggested_edits: list[str]


class CallFollowUpRead(BaseModel):
    note: str
    score: int
    violations: list[str]


class HudCardRead(BaseModel):
    id: int
    card_type: str
    payload_json: dict
    priority: int
    status: HudCardStatus
    created_at: datetime
    acknowledged_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class HudStateRead(BaseModel):
    active_cards: int
    pending_approvals: int


class HudAckRequest(BaseModel):
    card_id: int


class HudPinRequest(BaseModel):
    card_id: int




class WorldFileIndexRequest(BaseModel):
    roots: list[str]
    enable_ocr: bool = False


class WorldEmailIndexRequest(BaseModel):
    limit: int = 200


class WorldImageIndexRequest(BaseModel):
    roots: list[str]


class OnboardingRootsRequest(BaseModel):
    roots: list[str] = Field(default_factory=list)


class OnboardingEmailIndexRequest(BaseModel):
    max_messages: int = 500
    since_days: int = 365


class OnboardingPreferencesRequest(BaseModel):
    default_language: Optional[str] = None
    timezone: Optional[str] = None
    tone_preset: Optional[str] = None


class WorldIndexJobRead(BaseModel):
    id: int
    type: str
    status: str
    started_at: datetime
    finished_at: Optional[datetime] = None
    progress_json: dict = Field(default_factory=dict)
    error: Optional[str] = None


class ResolveQueryRequest(BaseModel):
    query: str
    session_id: Optional[str] = None
    device_id: Optional[str] = None


class ResolveOption(BaseModel):
    label: str
    ref: str


class ResolveHit(BaseModel):
    type: str
    id: str
    title: str
    score: float
    why: str


class ResolveQueryResponse(BaseModel):
    answer: str
    hits: list[ResolveHit] = Field(default_factory=list)
    needs_disambiguation: bool = False
    options: list[ResolveOption] = Field(default_factory=list)


class ResolveFeedbackRequest(BaseModel):
    query: str
    chosen_ref: str


class WorldIndexStatusRead(BaseModel):
    index_type: str
    status: str
    started_at: datetime
    finished_at: Optional[datetime] = None
    stats: Optional[dict] = None


class EmailHistoryRead(BaseModel):
    message_id: str
    thread_id: str
    subject: str
    from_email: str
    to: list[str]
    received_at: str
    summary: Optional[str] = None
    entities: Optional[list[str]] = None


class WorldQueryRequest(BaseModel):
    query: str
    limit: int = 5


class WorldQueryResponse(BaseModel):
    files: list[dict]
    emails: list[dict]
    people: list[dict]
    summary: str
    query_log_id: int


class WorldFeedbackRequest(BaseModel):
    query_log_id: int
    selected_type: str
    selected_id: str
    feedback: str

class WorldStateSnapshotRead(BaseModel):
    id: int
    user_id: int
    ts: datetime
    location: Optional[dict] = None
    mobility_mode: Optional[str] = None
    next_events: list[dict] = Field(default_factory=list)
    active_tasks: list[dict] = Field(default_factory=list)
    open_incidents: list[dict] = Field(default_factory=list)
    home_state_summary: Optional[dict] = None
    comms_summary: Optional[dict] = None
    market_summary: Optional[dict] = None
    derived_risks: list[str] = Field(default_factory=list)


class WorldStateConfigUpdate(BaseModel):
    refresh_intervals: dict[str, int] = Field(default_factory=dict)


class WorldStateConfigRead(BaseModel):
    id: int
    user_id: int
    refresh_intervals: dict[str, int]
    created_at: datetime
    updated_at: datetime


class NotificationPolicyUpdate(BaseModel):
    enabled: Optional[bool] = None
    quiet_hours: Optional[dict] = None
    max_notifications_per_hour: Optional[int] = None
    max_notifications_per_day: Optional[int] = None
    per_channel: Optional[dict] = None
    cooldowns: Optional[dict] = None
    categories_enabled: Optional[dict] = None
    minimum_priority_to_notify: Optional[int] = Field(default=None, ge=0, le=3)
    focus_mode: Optional[bool] = None
    meeting_silence: Optional[bool] = None
    night_silence: Optional[bool] = None
    night_start_hour: Optional[int] = None
    night_end_hour: Optional[int] = None
    late_risk_threshold_minutes: Optional[int] = None
    overload_cooldown_minutes: Optional[int] = None


class NotificationPolicyRead(BaseModel):
    id: int
    user_id: int
    enabled: bool
    quiet_hours: dict
    max_notifications_per_hour: int
    max_notifications_per_day: int
    per_channel: dict
    cooldowns: dict
    categories_enabled: dict
    minimum_priority_to_notify: int
    focus_mode: bool
    meeting_silence: bool
    night_silence: bool
    night_start_hour: int
    night_end_hour: int
    late_risk_threshold_minutes: int
    overload_cooldown_minutes: int
    created_at: datetime
    updated_at: datetime


class AttentionDecisionRead(BaseModel):
    id: int
    snapshot_id: Optional[int] = None
    decision_type: str
    channel: str
    message: str
    reason: str
    urgency_score: int
    requires_ack: bool
    payload: dict | None = None
    actions: list[dict] = Field(default_factory=list)
    snoozed_until: Optional[datetime] = None
    status: str
    created_at: datetime
    acknowledged_at: Optional[datetime] = None


class AttentionAckRequest(BaseModel):
    decision_id: int


class AttentionSnoozeRequest(BaseModel):
    decision_id: int
    minutes: int = 30


class AttentionApprovalRequest(BaseModel):
    decision_id: int



class UserModelRead(BaseModel):
    id: int
    user_id: int
    decision_style: str
    risk_tolerance: str
    interruption_tolerance: str
    procrastination_patterns: list[str] = Field(default_factory=list)
    communication_style_defaults: dict = Field(default_factory=dict)
    reliability_metrics: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class UserSignalRead(BaseModel):
    id: int
    event_type: str
    payload: dict
    created_at: datetime


class UserModelProposalRead(BaseModel):
    id: int
    proposal_key: str
    proposed_changes: dict
    reason: str
    status: str
    created_at: datetime
    updated_at: datetime
    applied_at: Optional[datetime] = None


class UserModelResponse(BaseModel):
    model: UserModelRead
    proposals: list[UserModelProposalRead] = Field(default_factory=list)


class UserModelApplyRequest(BaseModel):
    proposal_id: int


class PersonalProfileRead(BaseModel):
    core_projects_json: list[dict] = Field(default_factory=list)
    short_term_goals_json: list[dict] = Field(default_factory=list)
    long_term_goals_json: list[dict] = Field(default_factory=list)
    risk_profile_json: dict = Field(default_factory=dict)
    decision_style_json: dict = Field(default_factory=dict)
    productivity_pattern_json: dict = Field(default_factory=dict)
    recurring_issues_json: list[dict] = Field(default_factory=list)
    preferred_communication_style_json: dict = Field(default_factory=dict)
    blindspots_json: list[dict] = Field(default_factory=list)
    summary_json: dict = Field(default_factory=dict)
    update_timestamp: Optional[datetime] = None


class PersonalProfilePatch(BaseModel):
    core_projects_json: Optional[list[dict]] = None
    short_term_goals_json: Optional[list[dict]] = None
    long_term_goals_json: Optional[list[dict]] = None
    risk_profile_json: Optional[dict] = None
    decision_style_json: Optional[dict] = None
    productivity_pattern_json: Optional[dict] = None
    recurring_issues_json: Optional[list[dict]] = None
    preferred_communication_style_json: Optional[dict] = None
    blindspots_json: Optional[list[dict]] = None


class ProfileOnboardingQuestion(BaseModel):
    id: str
    module: str
    order: int
    question: str
    answer_type: str
    target_field: str


class ProfileOnboardingQuestionsResponse(BaseModel):
    module: str
    next_index: int
    total: int
    questions: list[ProfileOnboardingQuestion] = Field(default_factory=list)
    completed: bool = False
    answered: int = 0
    remaining: int = 0
    completeness_score: int = 0
    next_question_id: Optional[str] = None


class ProfileOnboardingAnswerRequest(BaseModel):
    question_id: str
    answer: str | list[str] | dict


class CoachingAskResponse(BaseModel):
    session_id: int
    category: str
    question: str
    evidence: list[dict] = Field(default_factory=list)


class CoachingConsentRequest(BaseModel):
    session_id: int
    consent: bool


class CoachingHistoryRead(BaseModel):
    id: int
    category: str
    question: str
    consent_status: str
    response_message: Optional[str] = None
    next_step: Optional[str] = None
    evidence: list[dict] = Field(default_factory=list)
    created_at: datetime
    responded_at: Optional[datetime] = None



