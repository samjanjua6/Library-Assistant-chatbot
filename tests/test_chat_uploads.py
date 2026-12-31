"""Files that members upload into a chat: indexing, deleting, and reading text from images."""
from __future__ import annotations

import json
import os
import uuid

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import chromadb
import pytest
from fastapi.testclient import TestClient

from app.chat import upload
from app.chat.model import ChatSession, SessionDocument
from app.core.database import Base, SessionLocal, engine
from app.library import ocr, rag
from app.main import app
from app.worker.worker import WorkerSettings
from scripts import clean_deleted_chats

client = TestClient(app)
NOTE = b"Project Bluebird has a budget of 4242 rupees."


@pytest.fixture(autouse=True)
def library(monkeypatch, tmp_path):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(rag, "collection", chromadb.EphemeralClient().create_collection(f"test_{uuid.uuid4().hex}"))
    monkeypatch.setattr(rag, "SESSION_UPLOADS_DIR", tmp_path)
    monkeypatch.setattr(upload, "_sniff_mime", lambda data: None)
    client.post("/signup", json={"username": "ali", "email": "ali@example.com", "password": "password123"})
    login = client.post("/login", json={"username_or_email": "ali", "password": "password123"}).json()
    client.headers["Authorization"] = f"Bearer {login['access_token']}"
    yield tmp_path
    del client.headers["Authorization"]
    Base.metadata.drop_all(bind=engine)


def _new_chat() -> int:
    return client.post("/api/chat/sessions").json()["id"]


def _upload(chat: int, data: bytes = NOTE, name: str = "note.txt") -> int:
    res = client.post(f"/api/chat/sessions/{chat}/upload", files={"file": (name, data, "text/plain")})
    assert res.json()["status"] == "pending"
    return res.json()["document_id"]


def _status(chat: int, document: int) -> dict:
    return client.get(f"/api/chat/sessions/{chat}/documents/{document}/status").json()


def _search(chat: int, document: int) -> dict:
    return json.loads(rag.search_session_document("What is the Bluebird budget?", chat, document))


def _files(folder) -> list[str]:
    return [path.name for path in folder.rglob("*") if path.is_file()]


def test_uploaded_file_can_be_searched_and_is_not_kept(library):
    chat = _new_chat()
    document = _upload(chat)
    assert _status(chat, document)["status"] == "ready"
    assert "4242" in _search(chat, document)["results"][0]["text"]
    assert _files(library) == []


def test_worker_does_not_index_files():
    """ChromaDB's files cannot be shared: the web process could not read what the worker added."""
    assert [job.__name__ for job in WorkerSettings.functions] == ["generate_and_email_report"]


def test_two_files_with_the_same_name_stay_apart():
    chat = _new_chat()
    first, second = _upload(chat), _upload(chat, b"Bluebird was cancelled.")
    assert "4242" in _search(chat, first)["results"][0]["text"]
    assert "cancelled" in _search(chat, second)["results"][0]["text"]


def test_file_without_text_is_reported_as_failed(library):
    chat = _new_chat()
    document = _upload(chat, b"   ")
    assert _status(chat, document)["status"] == "failed"
    assert "No text" in _status(chat, document)["error_message"]
    assert _files(library) == []


def test_deleting_a_chat_deletes_its_files_and_nothing_else(library):
    chat, other_chat = _new_chat(), _new_chat()
    _upload(chat)
    kept = _upload(other_chat)
    folder = library / "user_1" / f"session_{chat}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "from_before.txt").write_bytes(NOTE)

    assert client.delete(f"/api/chat/sessions/{chat}").json()["success"]

    assert rag.indexed_sessions() == {other_chat}
    assert _files(library) == []
    with SessionLocal() as db:
        assert [doc.id for doc in db.query(SessionDocument)] == [kept]


def test_deleting_one_file_keeps_the_others():
    chat = _new_chat()
    first, second = _upload(chat), _upload(chat)
    assert client.delete(f"/api/chat/sessions/{chat}/documents/{first}").json()["success"]
    assert _search(chat, first)["status"] == "not_found"
    assert _search(chat, second)["status"] == "success"


def test_chat_deleted_while_its_file_is_being_indexed_leaves_nothing(monkeypatch):
    chat = _new_chat()
    index = rag.ingest_session_document

    def delete_meanwhile(*args):
        client.delete(f"/api/chat/sessions/{chat}")
        return index(*args)

    path_read = rag.extract_text
    monkeypatch.setattr(rag, "extract_text", lambda path: path_read(path) or NOTE.decode())
    monkeypatch.setattr(rag, "ingest_session_document", delete_meanwhile)
    _upload(chat)
    assert rag.indexed_sessions() == set()


def test_cleanup_script_removes_only_what_deleted_chats_left_behind(library):
    kept = _new_chat()
    for chat in (kept, 999):
        folder = library / "user_1" / f"session_{chat}"
        folder.mkdir(parents=True)
        (folder / "note.txt").write_bytes(NOTE)
        rag.ingest_session_document(chat, chat, 1, "note.txt", folder / "note.txt")

    clean_deleted_chats.main(delete=False)
    assert rag.indexed_sessions() == {kept, 999}
    assert len(_files(library)) == 2

    clean_deleted_chats.main(delete=True)
    assert rag.indexed_sessions() == {kept}
    assert [folder.name for folder in library.glob("user_*/*")] == [f"session_{kept}"]


def test_cleanup_script_removes_nothing_when_the_database_is_empty(library):
    (library / "user_1" / "session_5").mkdir(parents=True)
    (library / "user_1" / "session_5" / "note.txt").write_bytes(NOTE)
    clean_deleted_chats.main(delete=True)
    assert _files(library) == ["note.txt"]


def test_startup_reports_files_whose_indexing_was_interrupted():
    chat = _new_chat()
    with SessionLocal() as db:
        db.add(SessionDocument(session_id=chat, user_id=1, original_filename="a", stored_filename="a", status="processing"))
        db.commit()
    upload.fail_interrupted_uploads()
    assert "upload it again" in _status(chat, 1)["error_message"]


# ── Text in images ────────────────────────────────────────────────────────────

def _upload_image():
    return client.post(f"/api/chat/sessions/{_new_chat()}/upload-image", files={"file": ("a.png", b"x", "image/png")})


def test_text_in_an_image_is_read(monkeypatch):
    class Engine:
        def predict(self, path):
            return [{"input_path": path, "rec_texts": ["The Hobbit", "J.R.R. Tolkien"], "rec_scores": [0.99, 0.98]}]

    monkeypatch.setattr(ocr, "_ocr_engine", Engine())
    assert _upload_image().json() == {"success": True, "text": "The Hobbit\nJ.R.R. Tolkien"}


def test_unreadable_image_is_an_error_and_not_text(monkeypatch):
    class Engine:
        def predict(self, path):
            raise RuntimeError(f"cannot open {path}")

    monkeypatch.setattr(ocr, "_ocr_engine", Engine())
    res = _upload_image()
    assert res.status_code == 500
    assert res.json()["detail"] == "The text in this image could not be read."
