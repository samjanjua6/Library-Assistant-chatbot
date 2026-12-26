"""Private session uploads must never appear in the shared knowledge base search."""
from __future__ import annotations

import json
import os
import uuid

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import chromadb
import pytest

from app.library import rag

SECRET = "Project Bluebird budget is 4242 rupees, reviewed by Kamran."
QUERY = "What is the project Bluebird budget?"


class FakeRedis(dict):
    def setex(self, key, _ttl, value):
        self[key] = value


@pytest.fixture
def kb(monkeypatch, tmp_path):
    """A throwaway collection holding one public document and one private upload."""
    collection = chromadb.EphemeralClient().create_collection(f"test_{uuid.uuid4().hex}")
    monkeypatch.setattr(rag, "collection", collection)
    monkeypatch.setattr(rag, "_bm25_index", None)
    monkeypatch.setattr(rag, "_bm25_corpus", [])
    monkeypatch.setattr(rag, "get_redis", lambda: None)

    upload = tmp_path / "private.txt"
    upload.write_text(SECRET, encoding="utf-8")
    rag.ingest_session_document(
        document_id=1, session_id=10, user_id=1, filename="private.txt", file_path=upload
    )
    # Added after the upload, so the keyword index is rebuilt with it present.
    rag.add_document_to_kb("rules.txt", "Guests are not allowed inside the library.")
    return collection


def sources(result: str) -> list[str]:
    return [p["source"] for p in json.loads(result).get("results", [])]


def test_vector_search_excludes_private_uploads(kb, monkeypatch):
    monkeypatch.setattr(rag, "_bm25_index", None)
    assert "private.txt" not in sources(rag.search_knowledge_base(QUERY))


def test_keyword_index_excludes_private_uploads(kb):
    assert [d["metadata"]["source"] for d in rag._bm25_corpus] == ["rules.txt"]
    assert "private.txt" not in sources(rag.search_knowledge_base(QUERY))


def test_public_documents_are_still_found(kb):
    assert "rules.txt" in sources(rag.search_knowledge_base("Are guests allowed inside the library?"))


def test_owner_can_still_search_their_upload(kb):
    assert sources(rag.search_session_document(QUERY, session_id=10, document_id=1)) == ["private.txt"]
    assert sources(rag.search_session_document(QUERY, session_id=11, document_id=1)) == []


def test_answers_cached_before_the_fix_are_ignored(kb, monkeypatch):
    import hashlib

    key = hashlib.sha256(QUERY.strip().lower().encode()).hexdigest()
    old = json.dumps({"status": "success", "results": [{"source": "private.txt", "text": SECRET}]})
    cache = FakeRedis({f"rag_cache:{key}": old})
    monkeypatch.setattr(rag, "get_redis", lambda: cache)
    assert "private.txt" not in sources(rag.search_knowledge_base(QUERY))
