"""
Deleting a public document must be final, and re-indexing must not lose any other.
Members' private uploads share the same index and must survive both.
"""
from __future__ import annotations

import json
import os
import subprocess
import uuid

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import chromadb
import pytest
from fastapi.testclient import TestClient

from app.core.deps import get_current_admin_user
from app.library import rag, router as library_router
from app.main import app

client = TestClient(app)
KB = "/api/library/admin/knowledge-base"
QUERY = "When does the zebra lounge open?"
ZEBRA = "The zebra lounge opens at 03:33 every Tuesday."


class FakeRedis(dict):
    def __bool__(self):
        return True  # like a real client, even while the cache is empty

    def setex(self, key, _ttl, value):
        self[key] = value

    def incr(self, key):
        self[key] = str(int(self.get(key, 0)) + 1)


@pytest.fixture(autouse=True)
def kb(monkeypatch, tmp_path):
    """A throwaway knowledge base with two built-in documents, signed in as an admin."""
    builtin, uploads = tmp_path / "knowledge_base", tmp_path / "kb_uploads"
    builtin.mkdir()
    uploads.mkdir()
    (builtin / "zebra.txt").write_text(ZEBRA)
    (builtin / "rules.txt").write_text("Guests are not allowed inside the library.")

    monkeypatch.setattr(rag, "KNOWLEDGE_BASE_DIR", builtin)
    monkeypatch.setattr(rag, "PERSISTENT_KB_DIR", uploads)
    monkeypatch.setattr(library_router, "PERSISTENT_KB_DIR", uploads)
    monkeypatch.setattr(rag, "DELETED_BUILTINS_FILE", tmp_path / "deleted.json")
    monkeypatch.setattr(rag, "collection", chromadb.EphemeralClient().create_collection(f"t_{uuid.uuid4().hex}"))
    monkeypatch.setattr(rag, "_bm25_index", None)
    monkeypatch.setattr(rag, "_bm25_corpus", [])
    monkeypatch.setattr(rag, "get_redis", lambda: None)
    app.dependency_overrides[get_current_admin_user] = lambda: None
    rag.ingest_documents()
    yield tmp_path
    app.dependency_overrides.clear()


def upload(name: str, text: str) -> None:
    assert client.post(f"{KB}/upload", files={"file": (name, text.encode(), "text/plain")}).status_code == 200


def delete(name: str) -> int:
    return client.delete(f"{KB}/file/{name}").status_code


def listed() -> set[str]:
    return {doc["filename"] for doc in client.get(KB).json()["documents"]}


def found(query: str = QUERY) -> set[str]:
    return {p["source"] for p in json.loads(rag.search_knowledge_base(query)).get("results", [])}


def add_private_upload(folder, name: str) -> None:
    path = folder / name
    path.write_text("My private essay about otters.")
    rag.ingest_session_document(document_id=1, session_id=10, user_id=1, filename=name, file_path=path)


def private_upload_found() -> bool:
    return "otters" in rag.search_session_document("otters", session_id=10, document_id=1)


def rechunk(size: int = 1000, overlap: int = 200) -> int:
    return client.post(f"{KB}/reingest", json={"chunk_size": size, "chunk_overlap": overlap}).status_code


def chunks_of(name: str) -> list[str]:
    return rag.collection.get(where={"source": name})["documents"]


# ── Deleting ──────────────────────────────────────────────────────────────────

def test_deleted_builtin_document_is_no_longer_used():
    assert "zebra.txt" in found()
    assert delete("zebra.txt") == 200
    assert "zebra.txt" not in found()
    assert "rules.txt" in found("Are guests allowed inside the library?")
    assert listed() == {"rules.txt"}


def test_deleted_builtin_document_stays_deleted_after_a_restart(kb):
    delete("zebra.txt")
    rag.ingest_documents()  # runs on every start; a deploy also restores the file itself
    assert (kb / "knowledge_base" / "zebra.txt").exists()
    assert "zebra.txt" not in found()


def test_deleted_upload_is_no_longer_used(kb):
    upload("lions.txt", "The lion hall opens at 04:44 every Friday.")
    assert "lions.txt" in found("When does the lion hall open?")
    assert delete("lions.txt") == 200
    assert "lions.txt" not in found("When does the lion hall open?")
    assert not (kb / "kb_uploads" / "lions.txt").exists()


def test_deleted_document_can_be_uploaded_again():
    delete("zebra.txt")
    upload("zebra.txt", "The zebra lounge opens at 05:55 every Monday.")
    assert "05:55" in rag.search_knowledge_base(QUERY)
    assert listed() == {"rules.txt", "zebra.txt"}
    assert delete("zebra.txt") == 200
    assert "zebra.txt" not in found()


def test_deleting_an_unknown_document_is_not_found():
    assert delete("nothing.txt") == 404


def test_cached_answers_do_not_outlive_the_document(monkeypatch):
    cache = FakeRedis()
    monkeypatch.setattr(rag, "get_redis", lambda: cache)
    assert "zebra.txt" in found()
    assert any(ZEBRA in value for value in cache.values())
    delete("zebra.txt")
    assert "zebra.txt" not in found()


def test_document_deleted_before_this_fix_is_cleaned_up_on_start():
    rag.collection.upsert(ids=["old_0"], documents=["The panda room opens at 06:06."], metadatas=[{"source": "old.txt"}])
    rag.ingest_documents()
    assert "old.txt" not in found("When does the panda room open?")


def test_private_upload_with_the_same_name_is_kept(tmp_path):
    add_private_upload(tmp_path, "zebra.txt")
    delete("zebra.txt")
    client.delete(KB)
    rag.ingest_documents()
    assert private_upload_found()


def test_clear_all_removes_everything_for_good():
    upload("lions.txt", "The lion hall opens at 04:44 every Friday.")
    assert client.delete(KB).status_code == 200
    rag.ingest_documents()
    assert found() == found("Are guests allowed inside the library?") == set()
    assert listed() == set()


def test_deleted_documents_do_not_return_when_rechunking():
    upload("lions.txt", "The lion hall opens at 04:44 every Friday.")
    delete("zebra.txt")
    delete("lions.txt")
    assert rechunk() == 200
    assert "zebra.txt" not in found()
    assert "lions.txt" not in found("When does the lion hall open?")


def test_failed_deletion_is_reported_and_can_be_retried(monkeypatch):
    with monkeypatch.context() as broken:
        broken.setattr(rag, "_remove_chunks", lambda _: 1 / 0)
        assert delete("zebra.txt") == 500
        assert "zebra.txt" in listed()
    assert delete("zebra.txt") == 200


def test_deleting_never_runs_git(monkeypatch):
    def refuse(*args, **_):
        raise AssertionError(f"started a program: {args}")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    upload("lions.txt", "The lion hall opens at 04:44 every Friday.")
    assert delete("zebra.txt") == 200
    assert delete("lions.txt") == 200
    assert client.delete(KB).status_code == 200


# ── Re-indexing ───────────────────────────────────────────────────────────────

def test_rechunking_keeps_admin_and_private_uploads(tmp_path):
    upload("lions.txt", "The lion hall opens at 04:44 every Friday.")
    add_private_upload(tmp_path, "lions.txt")
    assert rechunk() == 200
    assert "lions.txt" in found("When does the lion hall open?")
    assert "zebra.txt" in found()
    assert private_upload_found()


def test_rechunking_applies_the_new_size_to_every_document():
    lions = "The lion hall opens at 04:44 every Friday."
    upload("lions.txt", lions)
    for size, overlap in [(10, 2), (30, 0), (1000, 200)]:
        assert rechunk(size, overlap) == 200
        for name, text in {"lions.txt": lions, "zebra.txt": ZEBRA}.items():
            assert sorted(chunks_of(name)) == sorted(rag.sliding_window_chunker(text, size, overlap))


def test_rechunking_brings_back_uploads_lost_from_search(kb):
    (kb / "kb_uploads" / "lions.txt").write_text("The lion hall opens at 04:44 every Friday.")
    assert "lions.txt" not in found("When does the lion hall open?")
    rechunk()
    assert "lions.txt" in found("When does the lion hall open?")


def test_documents_that_differ_only_in_type_are_both_kept():
    upload("zebra.md", "The zebra gift shop closes at 09:09.")
    for _ in range(2):
        assert chunks_of("zebra.txt") == [ZEBRA]
        assert chunks_of("zebra.md") == ["The zebra gift shop closes at 09:09."]
        rechunk()


def test_unreadable_document_keeps_its_old_text(monkeypatch):
    monkeypatch.setattr(rag, "extract_text", lambda path: "" if path.name == "zebra.txt" else path.read_text())
    assert rechunk() == 200
    assert "zebra.txt" in found()


@pytest.mark.parametrize("size, overlap", [(200, 200), (100, 200), (0, 0), (100, -1)])
def test_endless_chunk_settings_are_refused(size, overlap):
    assert rechunk(size, overlap) == 400
    res = client.post(
        f"{KB}/upload",
        files={"file": ("lions.txt", b"The lion hall.", "text/plain")},
        data={"chunk_size": size, "chunk_overlap": overlap},
    )
    assert res.status_code == 400
    assert listed() == {"rules.txt", "zebra.txt"}


def test_restart_keeps_an_upload_that_replaced_a_builtin_document():
    upload("zebra.txt", "The zebra lounge opens at 05:55 every Monday.")
    rag.ingest_documents()
    assert chunks_of("zebra.txt") == ["The zebra lounge opens at 05:55 every Monday."]


def test_restart_replaces_chunks_saved_by_earlier_versions():
    rag.collection.upsert(ids=["zebra_0"], documents=["Old zebra text."], metadatas=[{"source": "zebra.txt"}])
    rag.ingest_documents()
    assert chunks_of("zebra.txt") == [ZEBRA]
