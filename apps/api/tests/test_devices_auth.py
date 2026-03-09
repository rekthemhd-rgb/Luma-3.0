import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_devices_auth.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import Base, engine, get_session
from libs.core.security import hash_password


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _create_user(email: str, password: str, role: models.UserRole) -> None:
    with get_session() as session:
        session.add(
            models.User(
                email=email,
                hashed_password=hash_password(password),
                role=role,
            )
        )


def _login(client: TestClient, email: str, password: str) -> dict[str, str]:
    response = client.post("/auth/login", data={"username": email, "password": password})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _create_device(owner_email: str) -> int:
    with get_session() as session:
        owner = session.query(models.User).filter(models.User.email == owner_email).first()
        device = models.Device(user_id=owner.id, name="Admin Device", device_type="cli", state={})
        session.add(device)
        session.flush()
        return device.id


def test_device_list_requires_owner_or_operator() -> None:
    _reset_db()
    client = TestClient(app)
    _create_user("owner@example.com", "owner-pass", models.UserRole.OWNER)
    _create_user("guest@example.com", "guest-pass", models.UserRole.GUEST)

    response = client.get("/devices")
    assert response.status_code == 401

    guest_headers = _login(client, "guest@example.com", "guest-pass")
    response = client.get("/devices", headers=guest_headers)
    assert response.status_code == 403

    owner_headers = _login(client, "owner@example.com", "owner-pass")
    response = client.get("/devices", headers=owner_headers)
    assert response.status_code == 200


def test_device_admin_endpoints_require_owner_or_operator() -> None:
    _reset_db()
    client = TestClient(app)
    _create_user("owner@example.com", "owner-pass", models.UserRole.OWNER)
    _create_user("guest@example.com", "guest-pass", models.UserRole.GUEST)
    device_id = _create_device("owner@example.com")

    guest_headers = _login(client, "guest@example.com", "guest-pass")
    response = client.get(f"/devices/{device_id}", headers=guest_headers)
    assert response.status_code == 403

    response = client.get(f"/devices/{device_id}/state", headers=guest_headers)
    assert response.status_code == 403

    owner_headers = _login(client, "owner@example.com", "owner-pass")
    response = client.get(f"/devices/{device_id}", headers=owner_headers)
    assert response.status_code == 200

