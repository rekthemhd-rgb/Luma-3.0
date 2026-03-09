from pathlib import Path
import base64
import sys

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from libs.core import autonomy, models
from libs.core.database import Base

ROOT_DIR = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT_DIR))

from libs.core import approvals as approvals_core, governance
from apps.api.app.routers import approvals as approvals_router


def _build_session(tmp_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'autonomy.db'}")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def test_classify_risk_high_for_external():
    contract = autonomy.ActionContract(
        action_type="send_email",
        side_effects={autonomy.SideEffect.EXTERNAL},
        reversible=False,
        undo_strategy="none",
        required_scopes=[],
        risk_score=0.3,
    )
    assert autonomy.classify_risk(contract) == autonomy.RiskLevel.HIGH


def test_decide_action_allows_low_risk_allowlisted():
    contract = autonomy.ActionContract(
        action_type="compile_briefing",
        side_effects={autonomy.SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.2,
    )
    decision = autonomy.decide_action(
        contract,
        autonomy.AutonomyLevel.L2_ACT_LOW_RISK,
        allowlist=["compile_briefing"],
    )
    assert decision.allowed is True
    assert decision.requires_approval is False


def test_decide_action_requires_approval_when_not_allowlisted():
    contract = autonomy.ActionContract(
        action_type="compile_briefing",
        side_effects={autonomy.SideEffect.LOCAL},
        reversible=True,
        undo_strategy="noop",
        required_scopes=[],
        risk_score=0.2,
    )
    decision = autonomy.decide_action(
        contract,
        autonomy.AutonomyLevel.L2_ACT_LOW_RISK,
        allowlist=[],
    )
    assert decision.allowed is False
    assert decision.requires_approval is True


def test_undo_last_action_marks_record(tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = models.User(email="owner@example.com", hashed_password="x", role=models.UserRole.OWNER)
        session.add(user)
        session.flush()

        record = autonomy.record_low_risk_action(
            session,
            user.id,
            "compile_briefing",
            {"focus": "ops"},
            "noop",
            undo_payload={},
            source="test",
        )
        assert record.status == models.UndoStatus.PENDING
        undone = autonomy.undo_last_action(session, user.id)
        assert undone is not None
        assert undone.status == models.UndoStatus.UNDONE
    finally:
        session.close()


def test_undo_deletes_memory_item(tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = models.User(email="owner2@example.com", hashed_password="x", role=models.UserRole.OWNER)
        session.add(user)
        session.flush()

        memory = models.MemoryItem(
            user_id=user.id,
            type=models.MemoryType.SEMANTIC,
            content="note",
            source="test",
            tags=["test"],
        )
        session.add(memory)
        session.flush()

        autonomy.record_low_risk_action(
            session,
            user.id,
            "write_memory",
            {"memory_id": memory.id},
            "delete_memory_item",
            undo_payload={"memory_id": memory.id},
            source="test",
        )
        autonomy.undo_last_action(session, user.id)
        remaining = session.query(models.MemoryItem).filter(models.MemoryItem.id == memory.id).first()
        assert remaining is None
    finally:
        session.close()


def test_undo_restores_work_style(tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = models.User(email="owner3@example.com", hashed_password="x", role=models.UserRole.OWNER)
        session.add(user)
        session.flush()

        profile = models.WorkStyleProfile(user_id=user.id)
        session.add(profile)
        session.flush()

        before = {
            "preferred_response_speed": profile.preferred_response_speed,
            "meeting_density_preference": profile.meeting_density_preference,
            "deep_work_blocks": profile.deep_work_blocks,
            "deep_work_block_length": profile.deep_work_block_length,
            "decision_style": profile.decision_style,
            "language_preference_json": profile.language_preference_json,
            "interruption_tolerance": profile.interruption_tolerance,
        }

        profile.preferred_response_speed = "fast"
        profile.interruption_tolerance = "low"
        session.add(profile)

        autonomy.record_low_risk_action(
            session,
            user.id,
            "update_work_style",
            {"profile_id": profile.id},
            "restore_work_style",
            undo_payload={"profile_id": profile.id, "created": False, "before": before},
            source="test",
        )
        autonomy.undo_last_action(session, user.id)
        refreshed = session.get(models.WorkStyleProfile, profile.id)
        assert refreshed.preferred_response_speed == before["preferred_response_speed"]
        assert refreshed.interruption_tolerance == before["interruption_tolerance"]
    finally:
        session.close()


def test_delete_data_approval_removes_memory_item(monkeypatch, tmp_path: Path):
    key = base64.b64encode(b"0" * 32).decode("utf-8")
    monkeypatch.setenv("JARVIS_MASTER_KEY", key)
    session = _build_session(tmp_path)
    try:
        user = models.User(email="owner4@example.com", hashed_password="x", role=models.UserRole.OWNER)
        session.add(user)
        session.flush()

        memory = models.MemoryItem(
            user_id=user.id,
            type=models.MemoryType.SEMANTIC,
            content="temp",
            source="test",
            tags=["test"],
        )
        session.add(memory)
        session.flush()

        intent = governance.create_action_intent(
            session,
            user.id,
            "delete_data",
            {"kind": "memory_item", "memory_id": memory.id},
        )
        approval = models.ApprovalRequest(
            user_id=user.id,
            action_intent_id=intent.id,
            action_type="delete_data",
            action_payload_json=approvals_core.redact_payload({"kind": "memory_item", "memory_id": memory.id}),
            summary_md="Delete memory",
            status=models.ApprovalStatus.PENDING,
        )
        session.add(approval)
        session.flush()

        approvals_router.approve_request(
            approval_id=approval.id,
            session=session,
            user=user,
            device_token=None,
        )
        remaining = session.query(models.MemoryItem).filter(models.MemoryItem.id == memory.id).first()
        assert remaining is None
    finally:
        session.close()

