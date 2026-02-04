import base64
import os
from datetime import datetime

os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./test_diagnostics.db"
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")
os.environ.setdefault("RATE_LIMIT_BACKEND", "memory")
os.environ.setdefault("MAPS_PROVIDER", "null")
os.environ["DEFAULT_OWNER_EMAIL"] = "owner@example.com"
os.environ["DEFAULT_OWNER_PASSWORD"] = "owner"
os.environ.setdefault("PASSWORD_HASH_SCHEME", "pbkdf2_sha256")
os.environ.setdefault(
    "ATLAS_MASTER_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("utf-8"),
)

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import Base, engine, get_session


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with get_session() as session:
        session.add(
            models.User(
                email=os.environ["DEFAULT_OWNER_EMAIL"],
                hashed_password="placeholder",
                role=models.UserRole.OWNER,
            )
        )


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "diag@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "diag@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_diagnostics_report() -> None:
    _reset_db()
    os.environ["ALEXA_PROXY_URL"] = "https://alexa.example"

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            assert user
            session.add(
                models.OAuthAccount(
                    provider="google",
                    user_id=user.id,
                    access_token_enc="token",
                    refresh_token_enc=None,
                    scopes=["calendar"],
                    created_at=datetime.utcnow(),
                )
            )
            session.add(
                models.HomeAssistantConfig(
                    user_id=user.id,
                    base_url="http://ha.local",
                    token_enc="token",
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
            )
            session.add(
                models.BrokerAccount(
                    user_id=user.id,
                    provider="paper",
                    token_enc="token",
                    capabilities=["trade"],
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
            )
            device = models.Device(
                user_id=user.id,
                name="Desk",
                device_type="pi_cam",
                created_at=datetime.utcnow(),
            )
            session.add(device)
            session.flush()
            session.add(
                models.DeviceToken(
                    device_id=device.id,
                    token_hash="hash",
                    scopes=["hud:read"],
                    created_at=datetime.utcnow(),
                )
            )
            session.commit()

        response = client.get("/diagnostics", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        assert payload["service_health"]["api"] == "ok"
        assert payload["connectors"]["google"] is True
        assert payload["connectors"]["home_assistant"] is True
        assert payload["connectors"]["alexa"] is True
        assert payload["connectors"]["maps"] is False
        assert payload["connectors"]["broker"] is True
        assert payload["device_tokens"]["count"] == 1
        assert payload["rate_limiting"]["enabled"] is True
        assert "maps" in payload["missing"]
        assert payload["wakeword"]["window_seconds"] == 15


def test_systemstatus_voice_command() -> None:
    _reset_db()

    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.post(
            "/assistant/command",
            headers=headers,
            json={"text": "Atlas, Systemstatus", "channel": "voice", "push_to_talk": True},
        )
        assert response.status_code == 200
        body = response.json()
        assert "System" in body["text"]
