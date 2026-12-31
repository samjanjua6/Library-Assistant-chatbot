"""Adding books and knowledge base uploads must reject bad input."""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.core.deps import get_current_admin_user
from app.library import rag, router as library_router
from app.library.model import Book
from app.main import app
from app.users.model import User

client = TestClient(app)
BOOKS = "/api/library/admin/books"
KB = "/api/library/admin/knowledge-base"


@pytest.fixture(autouse=True)
def library():
    """Two members and one book with two copies, signed in as an admin."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.add_all(User(id=i, username=f"user{i}", email=f"user{i}@example.com") for i in (1, 2))
        db.add(Book(id=1, title="Dune", author="Frank Herbert", total_copies=2, available_copies=2))
        db.commit()
    app.dependency_overrides[get_current_admin_user] = lambda: None
    yield
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def test_new_book_cannot_have_negative_copies():
    assert client.post(BOOKS, json={"title": "T", "author": "A", "total_copies": -5}).status_code == 422
    assert client.post(BOOKS, json={"title": "T", "author": "A", "total_copies": 5}).status_code == 200


@pytest.fixture
def kb_dirs(monkeypatch, tmp_path):
    uploads = tmp_path / "data" / "kb_uploads"
    uploads.mkdir(parents=True)
    monkeypatch.setattr(library_router, "PERSISTENT_KB_DIR", uploads)
    monkeypatch.setattr(rag, "PERSISTENT_KB_DIR", uploads)
    monkeypatch.setattr(rag, "get_redis", lambda: None)
    monkeypatch.setattr(library_router, "add_document_to_kb", lambda *args: None)
    return uploads


@pytest.mark.parametrize("name", ["../../x.txt", "..\\..\\x.txt", "/x.txt", "C:x.txt"])
def test_upload_cannot_leave_its_folder(kb_dirs, tmp_path, name):
    res = client.post(f"{KB}/upload", files={"file": (name, b"some text", "text/plain")})
    assert res.status_code == 400
    assert not list(tmp_path.rglob("*.txt"))


def test_normal_upload_and_delete_still_work(kb_dirs):
    res = client.post(f"{KB}/upload", files={"file": ("opening hours (new).txt", b"some text", "text/plain")})
    assert res.status_code == 200
    assert (kb_dirs / "opening hours (new).txt").read_text() == "some text"

    assert client.delete(f"{KB}/file/opening hours (new).txt").status_code == 200
    assert not list(kb_dirs.iterdir())


def test_delete_cannot_leave_its_folder(kb_dirs):
    outside = kb_dirs.parent / "keep.txt"
    outside.write_text("keep me")
    assert client.delete(f"{KB}/file/..%5Ckeep.txt").status_code == 400
    assert outside.exists()
