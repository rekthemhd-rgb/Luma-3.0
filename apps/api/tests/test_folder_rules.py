import os
from datetime import datetime, timedelta

TEST_DB_PATH = os.path.abspath("./test_folder_rules.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_folder_rules.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from libs.core import folder_rules, models
from libs.core.database import get_session


def _seed_assets() -> tuple[int, int]:
    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "owner@example.com").first()
        if not user:
            user = models.User(email="owner@example.com", role=models.UserRole.OWNER)
            user.set_password("owner")
            session.add(user)
            session.flush()
        asset = models.FileAsset(
            sha256="rule1",
            original_path="/docs/taxes/report.pdf",
            stored_path="/vault/report.pdf",
            mime="application/pdf",
            size=10,
            owner_user_id=user.id,
            created_at=datetime.utcnow() - timedelta(days=1),
        )
        session.add(asset)
        session.flush()
        session.add(
            models.AssetText(
                asset_id=asset.id,
                text="Tax report 2026 for client.",
                language="en",
                extraction_method="test",
            )
        )
        session.add(models.AssetTag(asset_id=asset.id, tag="taxes", source="test"))
        label = models.PersonLabel(user_id=user.id, display_name="Client A")
        session.add(label)
        session.flush()
        session.add(
            models.FaceInstance(
                asset_id=asset.id,
                face_id=1,
                bbox_json={},
                face_embedding_vector=[],
                person_label_id=label.id,
                created_at=datetime.utcnow(),
            )
        )
        session.flush()
        return user.id, asset.id


def test_matches_rule_all_criteria():
    _, asset_id = _seed_assets()
    with get_session() as session:
        asset = session.get(models.FileAsset, asset_id)
        rule_json = {
            "mime_types": ["application/pdf"],
            "contains_keywords": ["tax", "2026"],
            "tags": ["taxes"],
            "person_label": "Client A",
            "date_range": {
                "start": (datetime.utcnow() - timedelta(days=2)).isoformat(),
                "end": datetime.utcnow().isoformat(),
            },
            "source_path_patterns": ["/docs/*"],
        }
        assert folder_rules.matches_rule(session, asset, rule_json)


def test_propose_rules_for_assets():
    _seed_assets()
    with get_session() as session:
        assets = session.query(models.FileAsset).all()
        proposals = folder_rules.propose_rules_for_assets(session, assets)
        assert proposals
        proposal_names = {proposal["name"] for proposal in proposals}
        assert any("taxes" in name.lower() for name in proposal_names)

