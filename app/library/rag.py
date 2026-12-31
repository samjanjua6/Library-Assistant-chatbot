from __future__ import annotations

import os
import json
import uuid
import shutil
# pyrefly: ignore [missing-import]
import chromadb
from pathlib import Path
import hashlib
import redis
from rank_bm25 import BM25Okapi
from ..core.config import DATA_DIR, settings

# Paths
BASE_DIR = Path(__file__).resolve().parent.parent.parent
KNOWLEDGE_BASE_DIR = BASE_DIR / "knowledge_base"
DATA_DIR.mkdir(parents=True, exist_ok=True)
KNOWLEDGE_BASE_DIR.mkdir(parents=True, exist_ok=True)

# A persistent folder for files uploaded via the Admin Panel
PERSISTENT_KB_DIR = DATA_DIR / "kb_uploads"
PERSISTENT_KB_DIR.mkdir(parents=True, exist_ok=True)

CHROMA_DB_DIR = DATA_DIR / "chroma_db"

# Names of built-in documents an admin has deleted. Every deploy brings the files in
# knowledge_base/ back, so the deletion is remembered here, in the persistent data folder.
DELETED_BUILTINS_FILE = DATA_DIR / "deleted_kb_documents.json"

# Supported file extensions
SUPPORTED_EXTENSIONS = {".txt", ".pdf", ".md", ".csv", ".json", ".docx", ".xlsx"}

# Initialize ChromaDB persistent client
chroma_client = chromadb.PersistentClient(path=str(CHROMA_DB_DIR))

# Get or create the collection
collection = chroma_client.get_or_create_collection(name="library_knowledge_base")

# Private session uploads share this collection with the public knowledge base.
# Every knowledge-base-wide read must apply this filter, or one user's upload
# can surface in another user's answers. Public chunks carry no "scope" key,
# and Chroma's $ne also matches records where the key is missing.
SESSION_DOC_SCOPE = "session_doc"
PUBLIC_KB_FILTER = {"scope": {"$ne": SESSION_DOC_SCOPE}}

# ── BM25 Hybrid Search State ─────────────────────────────────────────────────
_bm25_index = None
_bm25_corpus = []

class NoTextError(ValueError):
    """The file has no text that can be read. The message can be shown to people."""


def rebuild_bm25_index():
    """Rebuilds the in-memory BM25 index from the public (non-session) chunks in ChromaDB."""
    global _bm25_index, _bm25_corpus
    all_data = collection.get(where=PUBLIC_KB_FILTER)
    
    if all_data and all_data.get("documents") and len(all_data["documents"]) > 0:
        _bm25_corpus = [
            {
                "id": all_data["ids"][i],
                "text": all_data["documents"][i],
                "metadata": all_data["metadatas"][i]
            }
            for i in range(len(all_data["documents"]))
        ]
        # Tokenize by splitting on whitespace for BM25
        tokenized = [doc["text"].lower().split() for doc in _bm25_corpus]
        _bm25_index = BM25Okapi(tokenized)
        print(f"[RAG] Rebuilt BM25 index with {len(_bm25_corpus)} documents.")
    else:
        _bm25_index = None
        _bm25_corpus = []
        print("[RAG] Cleared BM25 index (no documents).")

# Initialize BM25 on startup from existing DB chunks
rebuild_bm25_index()

# Initialize Redis client lazily so a Redis outage never crashes the app
_redis_client = None

def get_redis() -> redis.Redis | None:
    """Return a Redis client, or None if Redis is not reachable."""
    global _redis_client
    if _redis_client is not None:
        return _redis_client
    try:
        client = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True, socket_connect_timeout=2)
        client.ping()  # Verify the connection is actually alive
        _redis_client = client
        print(f"[Redis] Connected successfully to {settings.REDIS_URL}")
        return _redis_client
    except Exception as e:
        print(f"[Redis] Could not connect ({e}). Caching disabled — falling back to ChromaDB.")
        return None


# Part of every cache key, so raising it makes all earlier answers unreachable
CACHE_VERSION_KEY = "rag_kb_version"

def _forget_cached_answers():
    """Stop serving cached search results that may quote a removed document."""
    rc = get_redis()
    if rc:
        try:
            rc.incr(CACHE_VERSION_KEY)
        except Exception as e:
            print(f"[Redis Error] Failed to reset the answer cache: {e}")



# ── Text extractors ──────────────────────────────────────────────────────────

def _extract_txt(file_path: Path) -> str:
    """Extract text from a plain text or markdown file."""
    try:
        return file_path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        print(f"[RAG] Error reading {file_path.name}: {e}")
        return ""


def _extract_pdf(file_path: Path) -> str:
    """Extract text from a PDF file using pypdf."""
    try:
        # pyrefly: ignore [missing-import]
        from pypdf import PdfReader
        reader = PdfReader(str(file_path))
        pages = []
        for page in reader.pages:
            text = page.extract_text()
            if text:
                pages.append(text)
        return "\n\n".join(pages)
    except ImportError:
        print("[RAG] pypdf not installed. Cannot process PDF files.")
        return ""
    except Exception as e:
        print(f"[RAG] Error reading PDF {file_path.name}: {e}")
        return ""


def _extract_docx(file_path: Path) -> str:
    """Extract text from a .docx file using python-docx."""
    try:
        # pyrefly: ignore [missing-import]
        from docx import Document
        doc = Document(str(file_path))
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        return "\n\n".join(paragraphs)
    except ImportError:
        print("[RAG] python-docx not installed. Cannot process .docx files.")
        return ""
    except Exception as e:
        print(f"[RAG] Error reading DOCX {file_path.name}: {e}")
        return ""


def _extract_csv(file_path: Path) -> str:
    """Extract text from a CSV file."""
    try:
        import csv
        rows = []
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            reader = csv.reader(f)
            for row in reader:
                rows.append(", ".join(row))
        return "\n".join(rows)
    except Exception as e:
        print(f"[RAG] Error reading CSV {file_path.name}: {e}")
        return ""


def _extract_json(file_path: Path) -> str:
    """Extract text from a JSON file by serializing it as formatted text."""
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
        return json.dumps(data, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[RAG] Error reading JSON {file_path.name}: {e}")
        return ""


def _extract_xlsx(file_path: Path) -> str:
    """Extract text from an Excel .xlsx file using openpyxl."""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(str(file_path), read_only=True, data_only=True)
        all_rows = []
        for sheet in wb.worksheets:
            all_rows.append(f"[Sheet: {sheet.title}]")
            for row in sheet.iter_rows(values_only=True):
                row_text = ", ".join(str(v) for v in row if v is not None)
                if row_text.strip():
                    all_rows.append(row_text)
        return "\n".join(all_rows)
    except ImportError:
        print("[RAG] openpyxl not installed. Cannot process .xlsx files.")
        return ""
    except Exception as e:
        print(f"[RAG] Error reading XLSX {file_path.name}: {e}")
        return ""


def _extract_pptx(file_path: Path) -> str:
    """Extract text from a PowerPoint .pptx file using python-pptx."""
    try:
        from pptx import Presentation
        prs = Presentation(str(file_path))
        text_runs = []
        for slide in prs.slides:
            for shape in slide.shapes:
                if hasattr(shape, "text"):
                    text_runs.append(shape.text)
        return "\n\n".join(text_runs)
    except ImportError:
        print("[RAG] python-pptx not installed. Cannot process .pptx files.")
        return ""
    except Exception as e:
        print(f"[RAG] Error reading PPTX {file_path.name}: {e}")
        return ""


def extract_text(file_path: Path) -> str:
    """Dispatch to the correct extractor based on file extension."""
    ext = file_path.suffix.lower()
    if ext in (".txt", ".md"):
        return _extract_txt(file_path)
    elif ext == ".pdf":
        return _extract_pdf(file_path)
    elif ext == ".docx":
        return _extract_docx(file_path)
    elif ext == ".csv":
        return _extract_csv(file_path)
    elif ext == ".json":
        return _extract_json(file_path)
    elif ext == ".xlsx":
        return _extract_xlsx(file_path)
    elif ext == ".pptx":
        return _extract_pptx(file_path)
    else:
        print(f"[RAG] Unsupported file type: {ext}")
        return ""


# ── Chunking ─────────────────────────────────────────────────────────────────

def sliding_window_chunker(text: str, chunk_size: int = 1000, chunk_overlap: int = 200) -> list[str]:
    """Chunks text using a sliding window based on character count."""
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunks.append(text[start:end])
        if end == len(text):
            break
        start += (chunk_size - chunk_overlap)
    return chunks


# ── Core ingestion ────────────────────────────────────────────────────────────

def _deleted_builtins() -> set[str]:
    if not DELETED_BUILTINS_FILE.exists():
        return set()
    return set(json.loads(DELETED_BUILTINS_FILE.read_text(encoding="utf-8")))


def _builtin_files() -> list[Path]:
    """Documents shipped with the app, without the ones an admin has deleted."""
    deleted = _deleted_builtins()
    return [
        path for path in sorted(KNOWLEDGE_BASE_DIR.iterdir())
        if path.suffix.lower() in SUPPORTED_EXTENSIONS and path.name not in deleted
    ]


def _uploaded_files() -> list[Path]:
    """Documents added in the Admin Panel."""
    return [
        path for path in sorted(PERSISTENT_KB_DIR.iterdir())
        if path.suffix.lower() in SUPPORTED_EXTENSIONS
    ]


def _public_chunks_of(filename: str) -> dict:
    """Filter for a public document's chunks. A member's private upload can have the same name."""
    return {"$and": [{"source": filename}, PUBLIC_KB_FILTER]}


def _index_document(filename: str, content: str, chunk_size: int, chunk_overlap: int) -> int:
    """Replace a public document's chunks in ChromaDB. Returns the number of chunks."""
    ext = Path(filename).suffix.lower()
    documents = []
    metadatas = []
    ids = []

    for i, chunk in enumerate(sliding_window_chunker(content, chunk_size, chunk_overlap)):
        if not chunk.strip():
            continue
        documents.append(chunk)
        metadatas.append({"source": filename, "chunk_index": i, "file_type": ext})
        # The full name keeps faq.txt and faq.pdf from overwriting each other
        ids.append(f"{filename}_{i}")

    if not documents:
        return 0

    old_ids = collection.get(where=_public_chunks_of(filename))["ids"]
    collection.upsert(documents=documents, metadatas=metadatas, ids=ids)
    # Only after the new chunks are in, so a failure never leaves the document missing
    outdated = list(set(old_ids) - set(ids))
    if outdated:
        collection.delete(ids=outdated)
    return len(documents)


def ingest_documents(chunk_size: int = 1000, chunk_overlap: int = 200, include_uploads: bool = False):
    """
    Index the documents in the knowledge_base directory, and with include_uploads also the
    ones added in the Admin Panel. Members' private uploads are never touched.
    Supports: .txt, .md, .pdf, .docx, .csv, .json, .xlsx
    """
    if not KNOWLEDGE_BASE_DIR.exists():
        print(f"Directory not found: {KNOWLEDGE_BASE_DIR}")
        return

    remove_unlisted_chunks()

    uploads = _uploaded_files()
    uploaded_names = {path.name for path in uploads}
    # An upload replaces the built-in document with the same name
    files = [path for path in _builtin_files() if path.name not in uploaded_names]
    if include_uploads:
        files += uploads

    total = 0
    for file_path in files:
        content = extract_text(file_path)
        if not content.strip():
            print(f"[RAG] No content extracted from {file_path.name}, skipping.")
            continue
        total += _index_document(file_path.name, content, chunk_size, chunk_overlap)

    print(f"[RAG] Ingested {total} chunks from {len(files)} documents.")
    rebuild_bm25_index()
    _forget_cached_answers()


def add_document_to_kb(filename: str, content: str, chunk_size: int = 1000, chunk_overlap: int = 200):
    """Chunks a document's content and upserts it into ChromaDB."""
    count = _index_document(filename, content, chunk_size, chunk_overlap)
    if count:
        print(f"[RAG] Added {count} chunks for '{filename}'.")
        rebuild_bm25_index()
        _forget_cached_answers()


def _remove_chunks(filename: str):
    """Remove a public document from the search index and from cached answers."""
    existing = collection.get(where=_public_chunks_of(filename))
    if existing["ids"]:
        collection.delete(ids=existing["ids"])
        print(f"[RAG] Removed {len(existing['ids'])} chunks for '{filename}'.")
        rebuild_bm25_index()
    _forget_cached_answers()


def delete_document(filename: str) -> bool:
    """
    Delete a public document so the assistant no longer uses it, now or after a restart.
    Returns False if there is no such document.
    """
    uploaded_file = PERSISTENT_KB_DIR / filename
    is_builtin = filename in {path.name for path in _builtin_files()}
    if not is_builtin and not uploaded_file.is_file():
        return False

    # Index first: if this fails, the document stays listed and can be deleted again
    _remove_chunks(filename)
    if is_builtin:
        deleted = sorted(_deleted_builtins() | {filename})
        DELETED_BUILTINS_FILE.write_text(json.dumps(deleted, indent=2), encoding="utf-8")
    uploaded_file.unlink(missing_ok=True)
    return True


def delete_all_documents():
    """Delete every public document. Members' private uploads are kept."""
    for filename in {doc["filename"] for doc in list_documents()}:
        delete_document(filename)
    remove_unlisted_chunks()


def remove_unlisted_chunks():
    """Clean up documents that were deleted earlier but stayed in the search index."""
    listed = {doc["filename"] for doc in list_documents()}
    indexed = {meta.get("source") for meta in collection.get(where=PUBLIC_KB_FILTER)["metadatas"]}
    for filename in indexed - listed - {None}:
        print(f"[RAG] '{filename}' is no longer in the knowledge base, removing it from search.")
        _remove_chunks(filename)


def list_documents() -> list[dict]:
    """Return a list of all documents in the knowledge_base directories with metadata."""
    docs = []
    
    # Documents shipped with the app
    for file_path in _builtin_files():
        docs.append({
            "filename": file_path.name,
            "size_bytes": file_path.stat().st_size,
            "file_type": file_path.suffix.lower().lstrip(".").upper(),
            "source": "github"
        })
            
    # Read from Persistent Admin Uploads directory
    for file_path in _uploaded_files():
        docs.append({
            "filename": file_path.name,
            "size_bytes": file_path.stat().st_size,
            "file_type": file_path.suffix.lower().lstrip(".").upper(),
            "source": "admin_upload"
        })
            
    return docs


def clear_knowledge_base():
    """Deletes all documents from the knowledge base collection."""
    existing = collection.get()
    if existing and existing["ids"]:
        collection.delete(ids=existing["ids"])
        rebuild_bm25_index()


# ── Session-Scoped Document RAG ───────────────────────────────────────────────

# Directory for per-session uploads (created lazily)
SESSION_UPLOADS_DIR = DATA_DIR / "session_uploads"
SESSION_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


def ingest_session_document(
    document_id: int,
    session_id: int,
    user_id: int,
    filename: str,
    file_path: Path,
    chunk_size: int = 1000,
    chunk_overlap: int = 200,
) -> int:
    """
    Extract text from *file_path*, chunk it, and upsert into ChromaDB with
    full scoping metadata (document_id, session_id, user_id).

    Chunk IDs are prefixed ``sess_{session_id}_doc_{document_id}_`` so they
    are namespaced away from global-KB chunks and can be bulk-deleted later.

    Returns the number of chunks ingested.
    Does NOT touch the global BM25 index.
    """
    content = extract_text(file_path)
    if not content.strip():
        raise NoTextError(f"No text was found in '{filename}'.")

    chunks = sliding_window_chunker(content, chunk_size=chunk_size, chunk_overlap=chunk_overlap)

    documents: list[str] = []
    metadatas: list[dict] = []
    ids: list[str] = []

    ext = file_path.suffix.lower()
    prefix = f"sess_{session_id}_doc_{document_id}"

    for i, chunk in enumerate(chunks):
        if not chunk.strip():
            continue
        documents.append(chunk)
        metadatas.append({
            "source": filename,
            "chunk_index": i,
            "file_type": ext,
            # Scoping keys — used as ChromaDB where-filters at query time
            "document_id": str(document_id),
            "session_id": str(session_id),
            "user_id": str(user_id),
            "scope": SESSION_DOC_SCOPE,    # differentiates from global KB chunks
        })
        ids.append(f"{prefix}_{i}")

    if documents:
        collection.upsert(documents=documents, metadatas=metadatas, ids=ids)
        print(f"[RAG] Session doc {document_id}: ingested {len(documents)} chunks from '{filename}'.")

    return len(documents)


def search_session_document(
    query: str,
    session_id: int,
    document_id: int,
    n_results: int = 5,
) -> str:
    """
    Vector-only retrieval scoped to a specific session document.

    Uses ChromaDB's metadata ``where`` filter so results are strictly
    isolated to the given document — no cross-session or global-KB bleed.
    BM25 is intentionally skipped because the in-memory global index cannot
    be filtered by metadata.

    Returns a JSON string identical in shape to ``search_knowledge_base``.
    """
    try:
        where_filter = {
            "$and": [
                {"session_id": {"$eq": str(session_id)}},
                {"document_id": {"$eq": str(document_id)}},
                {"scope": {"$eq": "session_doc"}},
            ]
        }

        results = collection.query(
            query_texts=[query],
            n_results=n_results,
            where=where_filter,
        )

        passages = []
        if results and results["documents"] and results["documents"][0]:
            for i, doc_text in enumerate(results["documents"][0]):
                meta = results["metadatas"][0][i]
                distance = results["distances"][0][i] if results.get("distances") else 2.0
                if distance < 1.8:   # slightly more permissive threshold for user docs
                    chunk_idx = meta.get("chunk_index", i)
                    passages.append({
                        "source": meta.get("source", "uploaded file"),
                        "section": f"section {chunk_idx + 1}",
                        "text": doc_text,
                    })

        if passages:
            return json.dumps({"status": "success", "results": passages}, ensure_ascii=False)
        return json.dumps({
            "status": "not_found",
            "message": "No relevant information found in the uploaded document.",
        })

    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)})


def _delete_private_chunks(*conditions: dict) -> int:
    """Remove the private chunks that match. Returns the number of chunks deleted."""
    ids = collection.get(where={"$and": [{"scope": SESSION_DOC_SCOPE}, *conditions]}, include=[])["ids"]
    if ids:
        collection.delete(ids=ids)
        print(f"[RAG] Deleted {len(ids)} private chunks.")
    return len(ids)


def delete_session_document_chunks(document_id: int, session_id: int) -> int:
    """Remove all ChromaDB chunks that belong to a specific session document."""
    return _delete_private_chunks({"document_id": str(document_id)}, {"session_id": str(session_id)})


def delete_session_chunks(session_id: int) -> int:
    """Remove the chunks of every document that was uploaded into a chat session."""
    return _delete_private_chunks({"session_id": str(session_id)})


def indexed_sessions() -> set[int]:
    """The chat sessions that have private chunks."""
    found = collection.get(where={"scope": SESSION_DOC_SCOPE}, include=["metadatas"])
    return {int(meta["session_id"]) for meta in found["metadatas"]}


def search_knowledge_base(query: str, n_results: int = 3) -> str:
    """
    Search the library knowledge base for the given query.
    Returns a JSON string containing the most relevant text passages.
    """
    try:
        # Normalize the query
        normalized_query = query.strip().lower()
        
        # Generate a cache key
        query_hash = hashlib.sha256(normalized_query.encode('utf-8')).hexdigest()
        cache_key = ""
        
        # Check Redis cache (get_redis() returns None if Redis is unavailable)
        rc = get_redis()
        if rc:
            try:
                # v2: older entries may contain text from private session uploads
                cache_key = f"rag_cache:v2:{rc.get(CACHE_VERSION_KEY) or 0}:{query_hash}"
                cached_result = rc.get(cache_key)
                if cached_result:
                    print(f"[Cache Hit] Returning cached result for query: '{query}'")
                    return cached_result
            except Exception as redis_err:
                print(f"[Redis Error] Failed to read from cache: {redis_err}")
            
        print(f"[Cache Miss] Querying Hybrid Search for: '{query}'")
        
        # 1. Vector Search (ChromaDB)
        vector_results = collection.query(
            query_texts=[query],
            n_results=n_results * 2,
            where=PUBLIC_KB_FILTER,
        )
        vector_scores = {}
        if vector_results and vector_results["ids"]:
            for i, doc_id in enumerate(vector_results["ids"][0]):
                distance = vector_results["distances"][0][i]
                if distance < 1.5:  # Semantic distance filter
                    vector_scores[doc_id] = 1.0 / (60 + i + 1)

        # 2. Keyword Search (BM25)
        bm25_scores = {}
        if _bm25_index is not None and len(_bm25_corpus) > 0:
            tokenized_query = query.lower().split()
            bm25_raw_scores = _bm25_index.get_scores(tokenized_query)
            # Get indices of top scores
            top_indices = sorted(range(len(bm25_raw_scores)), key=lambda idx: bm25_raw_scores[idx], reverse=True)[:n_results * 2]
            for rank, idx in enumerate(top_indices):
                if bm25_raw_scores[idx] > 0:
                    doc_id = _bm25_corpus[idx]["id"]
                    bm25_scores[doc_id] = 1.0 / (60 + rank + 1)

        # 3. Reciprocal Rank Fusion (RRF)
        rrf_scores = {}
        all_ids = set(vector_scores.keys()).union(set(bm25_scores.keys()))
        for doc_id in all_ids:
            rrf_scores[doc_id] = vector_scores.get(doc_id, 0.0) + bm25_scores.get(doc_id, 0.0)

        # Sort by RRF score and take top n_results
        sorted_ids = sorted(rrf_scores.keys(), key=lambda k: rrf_scores[k], reverse=True)[:n_results]

        passages = []
        if sorted_ids:
            final_docs = collection.get(ids=sorted_ids)
            # Map retrieved docs back to their sorted order
            id_to_doc = {
                final_docs["ids"][i]: {
                    "source": final_docs["metadatas"][i].get("source", "Unknown"),
                    "text": final_docs["documents"][i]
                }
                for i in range(len(final_docs["ids"]))
            }
            for doc_id in sorted_ids:
                if doc_id in id_to_doc:
                    passages.append(id_to_doc[doc_id])

        if passages:
            response_json = json.dumps({"status": "success", "results": passages}, ensure_ascii=False)
        else:
            response_json = json.dumps({"status": "not_found", "message": "No relevant information found in the knowledge base."})
            
        # Store in Redis with TTL (e.g., 3600 seconds = 1 hour)
        if rc and cache_key:
            try:
                rc.setex(cache_key, 3600, response_json)
            except Exception as redis_err:
                print(f"[Redis Error] Failed to write to cache: {redis_err}")
            
        return response_json

    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)})


if __name__ == "__main__":
    ingest_documents()
