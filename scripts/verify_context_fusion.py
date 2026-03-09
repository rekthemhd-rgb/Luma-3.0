import os
from pathlib import Path
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
sys.path.insert(0, str(API_DIR))
sys.path.insert(0, str(ROOT))

DB_PATH = Path("./verify_context_fusion.db")
if DB_PATH.exists():
    DB_PATH.unlink()

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./verify_context_fusion.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from app.main import app


def _auth_headers(client: TestClient, email: str) -> dict:
    client.post("/auth/register", json={"email": email, "password": "secret", "role": "OWNER"})
    login = client.post("/auth/login", data={"username": email, "password": "secret"})
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def main() -> None:
    llm_responses = [
        (
            '{"intent":"email_draft","confidence":0.95,"domain":"email","action":"draft_reply",'
            '"args":{"to":["max@example.com"],"subject":"Re: Status","body":"Alles erledigt."},"requires_followup":false}'
        ),
        "not json",
    ]
    with patch("app.routers.assistant_command.local_llm.generate_response", side_effect=llm_responses):
        with TestClient(app) as client:
            headers = _auth_headers(client, "verify-context@example.com")

            first = client.post("/assistant-command", headers=headers, json={"text": "Entwurf an Max"})
            first_body = first.json()
            print("assistant_command_1:", "Entwurf an Max")
            print("action_spec_1:", first_body.get("goal_payload", {}).get("action_spec"))
            print("execution_result_1:", first_body.get("goal_payload", {}).get("execution"))

            second = client.post("/assistant-command", headers=headers, json={"text": "schick das"})
            second_body = second.json()
            print("assistant_command_2:", "schick das")
            print("action_spec_2:", second_body.get("goal_payload", {}).get("action_spec"))
            print("execution_result_2:", second_body.get("goal_payload", {}).get("execution"))


if __name__ == "__main__":
    main()
