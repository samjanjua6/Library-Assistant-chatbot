"""
app/chat/upload.py
──────────────────
Validating, saving, indexing and deleting user-uploaded chat-session documents.

MIME sniffing strategy
──────────────────────
We use ``python-magic`` to read the first 2 KiB of the file and compare the
detected MIME type against an allow-list.  If ``libmagic`` is not installed
(common on Windows dev boxes), we fall back to extension-only sniffing with a
warning — this is acceptable in development but the Docker image always has
libmagic so production is fully protected.
"""
from __future__ import annotations

import re
import logging
import shutil
from pathlib import Path

from ..core.database import SessionLocal
from ..library import rag
from .model import SessionDocument

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

MAX_FILE_SIZE = 20 * 1024 * 1024  # 20 MB

# Extension → canonical MIME type
ALLOWED_EXTENSIONS: dict[str, str] = {
    ".pdf":  "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt":  "text/plain",
    ".md":   "text/plain",
    ".csv":  "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".json": "application/json",
}

# Allowed MIME type prefixes (magic may return slight variants)
ALLOWED_MIME_PREFIXES: set[str] = {
    "application/pdf",
    "application/vnd.openxmlformats",
    "application/zip",   # OOXML (docx/xlsx) is actually a zip
    "text/",
    "application/json",
    "application/octet-stream",  # generic fallback — extension check still applies
}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _sanitise_filename(name: str) -> str:
    """Strip path separators and replace unsafe characters."""
    # Take only the basename
    name = Path(name).name
    # Replace anything that isn't alphanumeric, dash, underscore, dot
    name = re.sub(r"[^\w.\-]", "_", name)
    # Collapse consecutive underscores/dashes
    name = re.sub(r"[_\-]{2,}", "_", name)
    return name[:200]  # cap length


def _sniff_mime(data: bytes) -> str | None:
    """
    Return the MIME type detected by libmagic, or None if unavailable.
    Never raises — always returns a string or None.
    """
    try:
        import magic  # python-magic
        mime = magic.from_buffer(data, mime=True)
        return mime
    except ImportError:
        logger.warning(
            "[Upload] python-magic not installed — falling back to extension-only "
            "MIME validation. Install `python-magic` + `libmagic1` for full sniffing."
        )
        return None
    except Exception as exc:
        logger.warning(f"[Upload] MIME sniff failed: {exc}")
        return None


def validate_upload(
    filename: str,
    data: bytes,
) -> tuple[bool, str, str]:
    """
    Validate file size, extension, and MIME type.

    Returns (ok: bool, error_message: str, safe_filename: str).
    On success error_message is empty.
    """
    # 1. Size check
    if len(data) > MAX_FILE_SIZE:
        size_mb = len(data) / (1024 * 1024)
        return False, f"File too large ({size_mb:.1f} MB). Maximum is 20 MB.", ""

    # 2. Extension check
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        return False, f"This kind of file cannot be read. Choose one of these: {allowed}", ""

    # 3. MIME sniff (best-effort)
    detected_mime = _sniff_mime(data[:2048])
    if detected_mime is not None:
        mime_ok = any(detected_mime.startswith(prefix) for prefix in ALLOWED_MIME_PREFIXES)
        if not mime_ok:
            return (
                False,
                "What is inside this file does not match its name. Please choose another file.",
                "",
            )

    safe_name = _sanitise_filename(filename)
    return True, "", safe_name


def _folder(user_id: int, session_id: int) -> Path:
    return rag.SESSION_UPLOADS_DIR / f"user_{user_id}" / f"session_{session_id}"


def save_upload(data: bytes, stored_filename: str, user_id: int, session_id: int) -> None:
    folder = _folder(user_id, session_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / stored_filename).write_bytes(data)


def index_upload(document_id: int, filename: str) -> None:
    """
    Make an uploaded file searchable, then delete the file. Runs after the upload's response.

    This has to happen in the web process and not in the ARQ worker: ChromaDB's files cannot be
    shared, and the web process gets errors for everything another process adds to them.
    """
    with SessionLocal() as db:
        doc = db.get(SessionDocument, document_id)
        if not doc:
            return
        session_id, user_id = doc.session_id, doc.user_id
        path = _folder(user_id, session_id) / doc.stored_filename
        doc.status = "processing"
        db.commit()

    result = {}
    try:
        chunk_count = rag.ingest_session_document(document_id, session_id, user_id, filename, path)
        result = {"status": "ready", "chunk_count": chunk_count}
    except rag.NoTextError as exc:
        result = {"status": "failed", "error_message": str(exc)}
    except Exception:
        logger.exception(f"[Upload] Could not index document {document_id}")
        result = {"status": "failed", "error_message": "This file could not be read. Please try another one."}
    finally:
        path.unlink(missing_ok=True)

    with SessionLocal() as db:
        updated = db.query(SessionDocument).filter(SessionDocument.id == document_id).update(result)
        db.commit()
    if not updated:  # deleted while it was being indexed
        rag.delete_session_document_chunks(document_id, session_id)


def delete_upload(doc: SessionDocument) -> None:
    """Delete an uploaded file and its indexed text."""
    rag.delete_session_document_chunks(doc.id, doc.session_id)
    (_folder(doc.user_id, doc.session_id) / doc.stored_filename).unlink(missing_ok=True)


def delete_chat_uploads(user_id: int, session_id: int) -> None:
    """Delete all files that were uploaded into a chat and their indexed text."""
    rag.delete_session_chunks(session_id)
    folder = _folder(user_id, session_id)
    if folder.exists():
        shutil.rmtree(folder)


def fail_interrupted_uploads() -> None:
    """At startup: nothing is indexing these files any more, so stop showing them as in progress."""
    with SessionLocal() as db:
        db.query(SessionDocument).filter(SessionDocument.status.in_(["pending", "processing"])).update(
            {"status": "failed", "error_message": "Reading this file was interrupted. Please upload it again."}
        )
        db.commit()
