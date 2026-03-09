import json
from contextlib import contextmanager

from apps.worker import worker as worker_mod


def test_mission_resume_tick_disabled(monkeypatch):
    monkeypatch.setenv("MISSION_RESUME_ENABLED", "false")
    result = worker_mod.mission_resume_tick()
    assert result["status"] == "disabled"
    assert result["resumed"] == 0


def test_mission_resume_tick_resumes_accepted_stale_mission(monkeypatch):
    monkeypatch.setenv("MISSION_RESUME_ENABLED", "true")
    monkeypatch.setenv("MISSION_RESUME_MAX_PER_TICK", "5")
    monkeypatch.setenv("MISSION_RESUME_MIN_AGE_SECONDS", "30")
    calls: list[str] = []

    class FakeSetting:
        def __init__(self, key: str, value: str):
            self.key = key
            self.value = value

    class FakeUser:
        def __init__(self, user_id: int, is_active: bool = True):
            self.id = user_id
            self.is_active = is_active

    class FakeQuery:
        def __init__(self, rows):
            self.rows = rows

        def filter(self, *_args, **_kwargs):
            return self

        def all(self):
            return list(self.rows)

    class FakeSession:
        def __init__(self):
            self.rows = []
            self.users = {}

        def query(self, model):
            if model is worker_mod.models.Setting:
                return FakeQuery(self.rows)
            return FakeQuery([])

        def get(self, model, key):
            if model is worker_mod.models.User:
                return self.users.get(int(key))
            return None

        def add(self, _row):
            return None

    fake_session = FakeSession()
    user_id = 7
    fake_session.users[user_id] = FakeUser(user_id=user_id, is_active=True)
    fake_session.rows.append(
        FakeSetting(
            key=f"{worker_mod.ACTIVE_MISSION_PREFIX}{user_id}",
            value=json.dumps(
                {
                    "mission_id": "abc123",
                    "goal_text": "Bitte pruef den systemstatus",
                    "status": "accepted",
                    "phase": "planning",
                    "updated_at_unix": 0,
                    "created_at_unix": 0,
                },
                separators=(",", ":"),
                ensure_ascii=True,
            ),
        )
    )

    @contextmanager
    def fake_get_session():
        yield fake_session

    def fake_run(payload, _session, _user, _tool):
        calls.append(str(payload.get("text") or ""))
        return None

    monkeypatch.setattr(worker_mod, "get_session", fake_get_session)
    monkeypatch.setattr(worker_mod, "_run_assistant_command", fake_run)

    result = worker_mod.mission_resume_tick()
    assert result["status"] == "ok"
    assert result["resumed"] == 1
    assert calls == ["Bitte pruef den systemstatus"]
