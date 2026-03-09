import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

TEST_DB_PATH = os.path.abspath("./test_vault.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_vault.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

import pytest
from fastapi.testclient import TestClient

from app.main import app
from libs.core import knowledge_vault, models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict:
    client.post(
        "/auth/register",
        json={"email": email, "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": email, "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_vault_ingest_and_export_flow():
    with tempfile.TemporaryDirectory() as tempdir:
        os.environ["VAULT_OBJECT_STORE_PATH"] = str(Path(tempdir) / "object_store")
        inbox = Path(tempdir) / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        sample = inbox / "sample.txt"
        sample.write_text("Jarvis Knowledge Vault sample.")

        with TestClient(app) as client:
            headers = _auth_headers(client, "vault@example.com")
            with get_session() as session:
                user = session.query(models.User).filter(models.User.email == "vault@example.com").first()
                asset = knowledge_vault.ingest_file(session, user.id, sample)
                session.commit()
                asset_id = asset.id

            assets = client.get("/vault/assets", headers=headers)
            assert assets.status_code == 200
            assert any(item["id"] == asset_id for item in assets.json())

            detail = client.get(f"/vault/assets/{asset_id}", headers=headers)
            assert detail.status_code == 200
            assert detail.json()["id"] == asset_id

            reindex = client.post(f"/vault/reindex/{asset_id}", headers=headers)
            assert reindex.status_code == 200

            export_dir = Path(tempdir) / "exports"
            export = client.post(
                "/vault/export",
                headers=headers,
                json={"asset_ids": [asset_id], "target_path": str(export_dir), "mode": "copy"},
            )
            assert export.status_code == 200
            exported_path = Path(export.json()[0]["target_path"])
            assert exported_path.exists()


def test_vault_search_and_preview_text():
    with tempfile.TemporaryDirectory() as tempdir:
        os.environ["VAULT_OBJECT_STORE_PATH"] = str(Path(tempdir) / "object_store")
        inbox = Path(tempdir) / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        sample = inbox / "search.txt"
        sample.write_text("Jarvis vault search content.")

        with TestClient(app) as client:
            headers = _auth_headers(client, "vault-search@example.com")
            with get_session() as session:
                user = session.query(models.User).filter(models.User.email == "vault-search@example.com").first()
                asset = knowledge_vault.ingest_file(session, user.id, sample)
                session.commit()
                asset_id = asset.id

            preview = client.get(f"/vault/assets/{asset_id}/preview", headers=headers)
            assert preview.status_code == 200
            assert "Jarvis vault search content" in preview.json()["preview_text"]

            search = client.get("/vault/search?q=vault", headers=headers)
            assert search.status_code == 200
            results = search.json()["results"]
            assert any(result["asset_id"] == asset_id for result in results)


def test_vault_docx_extraction():
    if not importlib.util.find_spec("docx"):
        pytest.skip("python-docx not available")
    docx = importlib.import_module("docx")
    with tempfile.TemporaryDirectory() as tempdir:
        os.environ["VAULT_OBJECT_STORE_PATH"] = str(Path(tempdir) / "object_store")
        inbox = Path(tempdir) / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        sample = inbox / "sample.docx"
        document = docx.Document()
        document.add_paragraph("Jarvis DOCX content.")
        document.save(sample)

        with TestClient(app) as client:
            headers = _auth_headers(client, "vault-docx@example.com")
            with get_session() as session:
                user = session.query(models.User).filter(models.User.email == "vault-docx@example.com").first()
                asset = knowledge_vault.ingest_file(session, user.id, sample)
                session.commit()
                asset_id = asset.id

            preview = client.get(f"/vault/assets/{asset_id}/preview", headers=headers)
            assert preview.status_code == 200
            assert "Jarvis DOCX content" in preview.json()["preview_text"]


def test_vault_pdf_extraction():
    if not importlib.util.find_spec("fitz"):
        pytest.skip("PyMuPDF not available")
    fitz = importlib.import_module("fitz")
    with tempfile.TemporaryDirectory() as tempdir:
        os.environ["VAULT_OBJECT_STORE_PATH"] = str(Path(tempdir) / "object_store")
        inbox = Path(tempdir) / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        sample = inbox / "sample.pdf"
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 72), "Jarvis PDF content.")
        doc.save(sample)
        doc.close()

        with TestClient(app) as client:
            headers = _auth_headers(client, "vault-pdf@example.com")
            with get_session() as session:
                user = session.query(models.User).filter(models.User.email == "vault-pdf@example.com").first()
                asset = knowledge_vault.ingest_file(session, user.id, sample)
                session.commit()
                asset_id = asset.id

            preview = client.get(f"/vault/assets/{asset_id}/preview", headers=headers)
            assert preview.status_code == 200
            assert "Jarvis PDF content" in preview.json()["preview_text"]


def test_vault_scan_ocr_extraction():
    if not importlib.util.find_spec("pytesseract") or not importlib.util.find_spec("PIL"):
        pytest.skip("OCR dependencies not available")
    if not shutil.which("tesseract"):
        pytest.skip("tesseract binary not available")
    pil_image = importlib.import_module("PIL.Image")
    pil_draw = importlib.import_module("PIL.ImageDraw")

    with tempfile.TemporaryDirectory() as tempdir:
        os.environ["VAULT_OBJECT_STORE_PATH"] = str(Path(tempdir) / "object_store")
        os.environ["VAULT_ENABLE_OCR"] = "true"
        inbox = Path(tempdir) / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        sample = inbox / "scan.png"
        image = pil_image.new("RGB", (300, 100), color="white")
        drawer = pil_draw.Draw(image)
        drawer.text((10, 40), "Jarvis OCR", fill="black")
        image.save(sample)

        with TestClient(app) as client:
            headers = _auth_headers(client, "vault-ocr@example.com")
            with get_session() as session:
                user = session.query(models.User).filter(models.User.email == "vault-ocr@example.com").first()
                asset = knowledge_vault.ingest_file(session, user.id, sample)
                session.commit()
                asset_id = asset.id

            preview = client.get(f"/vault/assets/{asset_id}/preview", headers=headers)
            assert preview.status_code == 200
            assert "Jarvis" in preview.json()["preview_text"]
        os.environ.pop("VAULT_ENABLE_OCR", None)


def test_vault_image_search():
    if not importlib.util.find_spec("torch") or not importlib.util.find_spec("transformers"):
        pytest.skip("CLIP dependencies not available")
    if not importlib.util.find_spec("PIL"):
        pytest.skip("Pillow not available")
    pil_image = importlib.import_module("PIL.Image")
    with tempfile.TemporaryDirectory() as tempdir:
        os.environ["VAULT_OBJECT_STORE_PATH"] = str(Path(tempdir) / "object_store")
        inbox = Path(tempdir) / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        sample = inbox / "beach.png"
        image = pil_image.new("RGB", (200, 200), color="blue")
        image.save(sample)

        with TestClient(app) as client:
            headers = _auth_headers(client, "vault-image@example.com")
            with get_session() as session:
                user = session.query(models.User).filter(models.User.email == "vault-image@example.com").first()
                asset = knowledge_vault.ingest_file(session, user.id, sample)
                session.commit()
                asset_id = asset.id

            search = client.get("/vault/search?q=beach&type=image", headers=headers)
            assert search.status_code == 200
            results = search.json()["results"]
            assert any(result["asset_id"] == asset_id for result in results)


def test_people_label_assignment():
    with TestClient(app) as client:
        headers = _auth_headers(client, "people@example.com")
        label = client.post("/people/labels", headers=headers, json={"display_name": "Alex"})
        assert label.status_code == 201
        label_id = label.json()["id"]

        with tempfile.TemporaryDirectory() as tempdir:
            os.environ["VAULT_OBJECT_STORE_PATH"] = str(Path(tempdir) / "object_store")
            inbox = Path(tempdir) / "inbox"
            inbox.mkdir(parents=True, exist_ok=True)
            sample = inbox / "face.txt"
            sample.write_text("placeholder")

            with get_session() as session:
                user = session.query(models.User).filter(models.User.email == "people@example.com").first()
                asset = knowledge_vault.ingest_file(session, user.id, sample)
                session.add(
                    models.FaceInstance(
                        asset_id=asset.id,
                        face_id=0,
                        bbox_json={"top": 0, "right": 1, "bottom": 1, "left": 0},
                        face_embedding_vector=[0.0, 0.1],
                        person_label_id=None,
                    )
                )
                session.commit()
                asset_id = asset.id

            assign = client.post(
                "/people/assign",
                headers=headers,
                json={"asset_id": asset_id, "face_id": 0, "person_label_id": label_id},
            )
            assert assign.status_code == 200


def test_vault_video_indexing_and_search():
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not available")
    with tempfile.TemporaryDirectory() as tempdir:
        os.environ["VAULT_OBJECT_STORE_PATH"] = str(Path(tempdir) / "object_store")
        inbox = Path(tempdir) / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        video_path = inbox / "clip.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2:size=320x240:rate=10",
                "-pix_fmt",
                "yuv420p",
                str(video_path),
                "-y",
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        with TestClient(app) as client:
            headers = _auth_headers(client, "video@example.com")
            with get_session() as session:
                user = session.query(models.User).filter(models.User.email == "video@example.com").first()
                asset = knowledge_vault.ingest_file(session, user.id, video_path)
                session.commit()
                asset_id = asset.id

            search = client.get("/vault/search?q=test&type=video", headers=headers)
            assert search.status_code == 200

            clips = client.get(f"/vault/videos/{asset_id}/clips?query=test", headers=headers)
            assert clips.status_code == 200

            export_path = Path(tempdir) / "exported.mp4"
            export = client.post(
                f"/vault/videos/{asset_id}/export_clip",
                headers=headers,
                json={"t_start": 0.0, "t_end": 1.0, "target_path": str(export_path)},
            )
            assert export.status_code == 200

