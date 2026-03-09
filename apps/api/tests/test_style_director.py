import os

TEST_DB_PATH = os.path.abspath("./test_style_director.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_style_director.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models, style
from libs.core.database import get_session


def test_validate_tone_scores_forbidden_phrase():
    with get_session() as session:
        tone = style.get_or_create_tone_profile(
            session,
            user_id=1,
            name="test",
            rules_json={
                "greeting_templates": ["Hello {name},"],
                "closing_templates": ["Best regards,"],
                "forbidden_phrases": ["ASAP"],
            },
        )
        result = style.validate_tone("Hello Max,\nASAP response.\nBest regards,", tone)
        assert result.score < 100
        assert result.violations


def test_tone_preview_endpoint():
    with TestClient(app) as client:
        client.post(
            "/auth/register",
            json={"email": "tone@example.com", "password": "secret", "role": "OWNER"},
        )
        login = client.post(
            "/auth/login",
            data={"username": "tone@example.com", "password": "secret"},
        )
        token = login.json()["access_token"]
        res = client.post(
            "/tones/preview",
            headers={"Authorization": f"Bearer {token}"},
            json={"text": "Hello there"},
        )
        assert res.status_code == 200
        assert "score" in res.json()


def test_enforce_response_style_explains_rationale():
    with get_session() as session:
        tone = style.ensure_default_tone_profile(session, user_id=1)
        behavior = models.UserBehaviorModel(
            user_id=1,
            writing_style_json={"more_brief": 3},
            scheduling_preferences_json={},
            response_time_norms_json={},
            common_corrections_json={},
        )
        context = style.ToneContext(situation="work", counterpart_relationship="client")
        enforcement = style.enforce_response_style(
            tone_profile=tone,
            recipient_name="there",
            stance="Follow up on the proposal",
            constraints=None,
            input_text="Following up on the proposal.",
            context=context,
            behavior=behavior,
        )
        assert enforcement.rationale

