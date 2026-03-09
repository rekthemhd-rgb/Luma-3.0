import base64
import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_setup.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("RATE_LIMIT_BACKEND", "memory")
os.environ.setdefault("JARVIS_MASTER_KEY", base64.b64encode(b"0123456789abcdef0123456789abcdef").decode())

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import Base, engine, get_session


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def test_setup_flow() -> None:
    _reset_db()
    client = TestClient(app)

    status = client.get("/setup/status").json()
    assert [step["step"] for step in status["steps"]] == [
        "create_owner",
        "pair_device",
        "language_defaults",
        "privacy_policy",
        "diagnostics",
    ]

    response = client.post(
        "/setup/complete_step",
        json={
            "step": "create_owner",
            "owner_email": "owner@example.com",
            "owner_password": "owner",
        },
    )
    assert response.status_code == 200

    response = client.post(
        "/setup/complete_step",
        json={
            "step": "pair_device",
            "device_name": "Phone",
            "device_type": "phone",
        },
    )
    assert response.status_code == 200
    assert response.json()["pairing_token"]

    response = client.post(
        "/setup/complete_step",
        json={"step": "language_defaults", "language": "de"},
    )
    assert response.status_code == 200

    response = client.post(
        "/setup/complete_step",
        json={
            "step": "privacy_policy",
            "store_audio_default": False,
            "store_transcript_default": True,
            "retention_days_transcripts": 10,
            "retention_days_summaries": 20,
            "retention_days_vision_observations": 3,
            "retention_days_vision_snapshots": 4,
        },
    )
    assert response.status_code == 200

    with get_session() as session:
        language = session.query(models.Setting).filter(models.Setting.key == "default_language").first()
        assert language and language.value == "de"

    diagnostics = client.post("/setup/run_diagnostics").json()
    assert "results" in diagnostics
    assert set(diagnostics["results"].keys()) == {"db", "redis", "worker"}

