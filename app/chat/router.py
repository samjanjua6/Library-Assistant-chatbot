from __future__ import annotations

import json
import logging

# pyrefly: ignore [missing-import]
from fastapi import APIRouter, BackgroundTasks, Depends, Query, WebSocket, WebSocketDisconnect, UploadFile, File, HTTPException
from fastapi.concurrency import run_in_threadpool
# pyrefly: ignore [missing-import]
from sqlalchemy.orm import Session
# pyrefly: ignore [missing-import]
from sqlalchemy import select

from ..core.config import DATA_DIR
from ..core.database import SessionLocal, get_db
from ..core.deps import get_current_user_ws, get_current_user
from ..users.model import User
from .model import ChatSession, ChatMessage, SessionDocument
from .service import TROUBLE, stream_reply, generate_chat_title
from .upload import delete_chat_uploads, delete_upload, index_upload, save_upload, validate_upload


logger = logging.getLogger(__name__)
router = APIRouter(tags=["Chat"])


@router.get("/api/chat/sessions")
def get_sessions(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Get all chat sessions for the current user."""
    sessions = db.scalars(
        select(ChatSession)
        .where(ChatSession.user_id == user.id)
        .order_by(ChatSession.created_at.desc())
    ).all()
    return [{"id": s.id, "title": s.title, "created_at": s.created_at} for s in sessions]


@router.post("/api/chat/sessions")
def create_session(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Create a new chat session."""
    session = ChatSession(user_id=user.id, title="New Chat")
    db.add(session)
    db.commit()
    db.refresh(session)
    return {"id": session.id, "title": session.title, "created_at": session.created_at}


@router.get("/api/chat/sessions/{session_id}/messages")
def get_session_messages(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Get historical messages for a session."""
    # Verify ownership
    session = db.scalar(select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user.id))
    if not session:
        return []
    
    messages = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at.asc())
    ).all()
    return [{"id": m.id, "role": m.role, "content": m.content, "created_at": m.created_at} for m in messages]


@router.delete("/api/chat/sessions/{session_id}")
def delete_session(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete a chat session."""
    session = db.scalar(select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user.id))
    if not session:
        return {"success": False, "error": "Session not found or unauthorized"}
    
    # The files and their indexed text first: if that fails, the chat stays and can be deleted again
    delete_chat_uploads(user.id, session.id)
    # Delete everything associated with the session first to avoid foreign key constraint errors
    db.query(SessionDocument).filter(SessionDocument.session_id == session.id).delete()
    db.query(ChatMessage).filter(ChatMessage.session_id == session.id).delete()
    db.delete(session)
    db.commit()
    return {"success": True}


# ── Session Document Endpoints ────────────────────────────────────────────────

@router.post("/api/chat/sessions/{session_id}/upload")
async def upload_session_document(
    session_id: int,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Upload a document into a chat session.

    Validates ownership, MIME type (via libmagic sniffing), and size (≤ 20 MB).
    Saves the file to disk, then extracts, chunks and indexes it into ChromaDB
    after the response, with full session/user scoping.

    Returns the new ``document_id`` and ``status='pending'``.
    """
    # Verify session ownership
    session = db.scalar(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user.id)
    )
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")

    # Read file bytes
    data = await file.read()

    # Validate (size + extension + MIME sniff)
    ok, err_msg, safe_filename = validate_upload(file.filename or "upload", data)
    if not ok:
        raise HTTPException(status_code=400, detail=err_msg)

    doc = SessionDocument(
        session_id=session_id,
        user_id=user.id,
        original_filename=file.filename or safe_filename,
        stored_filename=safe_filename,
        file_size_bytes=len(data),
        mime_type=file.content_type or "",
        status="pending",
    )
    db.add(doc)
    db.flush()
    # The number keeps two uploads with the same name apart
    doc.stored_filename = f"{doc.id}_{safe_filename}"
    save_upload(data, doc.stored_filename, user.id, session_id)
    db.commit()

    background.add_task(index_upload, doc.id, safe_filename)

    return {
        "document_id": doc.id,
        "original_filename": doc.original_filename,
        "status": doc.status,
        "file_size_bytes": doc.file_size_bytes,
    }


@router.get("/api/chat/sessions/{session_id}/documents")
def list_session_documents(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """List all documents attached to a chat session (ownership enforced)."""
    # Verify session ownership
    session = db.scalar(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user.id)
    )
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")

    docs = db.scalars(
        select(SessionDocument)
        .where(SessionDocument.session_id == session_id, SessionDocument.user_id == user.id)
        .order_by(SessionDocument.created_at.desc())
    ).all()

    return [
        {
            "document_id": d.id,
            "original_filename": d.original_filename,
            "file_size_bytes": d.file_size_bytes,
            "status": d.status,
            "chunk_count": d.chunk_count,
            "error_message": d.error_message,
            "created_at": d.created_at,
        }
        for d in docs
    ]


@router.get("/api/chat/sessions/{session_id}/documents/{doc_id}/status")
def get_document_status(
    session_id: int,
    doc_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Poll the processing status of an uploaded document."""
    doc = db.scalar(
        select(SessionDocument).where(
            SessionDocument.id == doc_id,
            SessionDocument.session_id == session_id,
            SessionDocument.user_id == user.id,
        )
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    return {
        "document_id": doc.id,
        "original_filename": doc.original_filename,
        "status": doc.status,
        "chunk_count": doc.chunk_count,
        "error_message": doc.error_message,
    }


@router.delete("/api/chat/sessions/{session_id}/documents/{doc_id}")
def delete_session_document(
    session_id: int,
    doc_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete an uploaded document and its ChromaDB chunks."""
    doc = db.scalar(
        select(SessionDocument).where(
            SessionDocument.id == doc_id,
            SessionDocument.session_id == session_id,
            SessionDocument.user_id == user.id,
        )
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    delete_upload(doc)
    db.delete(doc)
    db.commit()
    return {"success": True, "message": f"Deleted document '{doc.original_filename}'."}


@router.post("/api/chat/sessions/{session_id}/upload-image")
async def upload_session_image(
    session_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Upload an image for OCR text extraction.
    Returns the extracted text.
    """
    # Verify session ownership
    session = db.scalar(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user.id)
    )
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")

    # Validate it's an image
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Uploaded file must be an image.")

    # Read file bytes
    data = await file.read()
    
    # In a thread: it takes seconds, in which nobody else would get an answer
    from ..library.ocr import extract_text_from_image
    try:
        return {"success": True, "text": await run_in_threadpool(extract_text_from_image, data)}
    except Exception:
        logger.exception("[OCR] Could not read an uploaded image")
        raise HTTPException(status_code=500, detail="The text in this image could not be read.")


# ── WebSocket Chat ─────────────────────────────────────────────────────────────

# An open chat can sit idle for hours. The helpers below each use a database connection only for
# a moment: holding one per chat would use up the pool and stop the whole site from answering.

def _own_chat(db: Session, user_id: int, chat_id: int | None) -> ChatSession | None:
    return db.scalar(select(ChatSession).where(ChatSession.id == chat_id, ChatSession.user_id == user_id))


def _open_chat(token: str | None, chat_id: int | None) -> tuple[User, int | None, list[dict]] | None:
    """The user, their chat if it exists and its history. None if the token is not valid."""
    with SessionLocal() as db:
        user = get_current_user_ws(token, db)
        if user is None:
            return None
        if not _own_chat(db, user.id, chat_id):
            return user, None, []
        messages = db.scalars(
            select(ChatMessage).where(ChatMessage.session_id == chat_id).order_by(ChatMessage.created_at.asc())
        ).all()
        return user, chat_id, [{"role": m.role, "text": m.content} for m in messages]


def _document(user_id: int, chat_id: int | None, document_id: int | None = None) -> dict | None:
    """One document of the chat, or the newest one that is ready to be used."""
    query = select(SessionDocument).where(
        SessionDocument.session_id == chat_id, SessionDocument.user_id == user_id
    )
    if document_id is None:
        query = query.where(SessionDocument.status == "ready").order_by(SessionDocument.id.desc())
    else:
        query = query.where(SessionDocument.id == document_id)
    with SessionLocal() as db:
        doc = db.scalar(query.limit(1))
        return doc and {
            "document_id": doc.id, "filename": doc.original_filename, "status": doc.status,
            "chunk_count": doc.chunk_count, "error_message": doc.error_message,
        }


def _chat_state(user: User, chat_id: int | None) -> tuple[bool, bool, bool]:
    """Whether the user is still signed in, whether the chat exists, and whether it has a title."""
    with SessionLocal() as db:
        current = db.get(User, user.id)
        chat = _own_chat(db, user.id, chat_id)
        signed_in = current is not None and current.token_version == user.token_version
        return signed_in, chat is not None, chat is not None and chat.title != "New Chat"


def _save_question(user_id: int, chat_id: int | None, title: str | None, text: str) -> int:
    """Store the user's message, in a new chat if there is none. Returns the chat's id."""
    with SessionLocal() as db:
        chat = _own_chat(db, user_id, chat_id)
        if chat is None:
            chat = ChatSession(user_id=user_id)
            db.add(chat)
        if title:
            chat.title = title
        db.flush()
        db.add(ChatMessage(session_id=chat.id, role="user", content=text))
        db.commit()
        return chat.id


def _save_reply(user_id: int, chat_id: int, text: str) -> None:
    with SessionLocal() as db:
        if _own_chat(db, user_id, chat_id):  # not deleted while the reply was being written
            db.add(ChatMessage(session_id=chat_id, role="model", content=text))
            db.commit()


@router.websocket("/ws/chat")
async def chat_socket(
    websocket: WebSocket,
    token: str | None = Query(default=None),
    session_id: int | None = Query(default=None),
):
    """Authenticated WebSocket chat endpoint powered by the AI provider."""
    opened = _open_chat(token, session_id)
    # Accepted before it is refused: a browser only sees the reason of a connection that was open
    await websocket.accept()
    if opened is None:
        await websocket.close(code=1008)
        return
    user, chat_id, history = opened

    try:
        # Send welcome message only if it's a completely new chat with no history
        if not history:
            await websocket.send_text(
                f"Hello **{user.username}**! I can find books, check if they are available, and reserve or renew them for you. What are you looking for?"
            )
            await websocket.send_text("[DONE]")

        # If a document is already ready, notify the frontend immediately
        document = _document(user.id, chat_id)
        if document:
            await websocket.send_text(f"[DOC_READY:{json.dumps(document)}]")

        while True:
            user_message = await websocket.receive_text()

            if not user_message.strip():
                continue

            # Handle document status refresh request from frontend
            if user_message.startswith("[CHECK_DOC:"):
                number = user_message.removeprefix("[CHECK_DOC:").removesuffix("]")
                document = _document(user.id, chat_id, int(number)) if number.isdecimal() else None
                if document:
                    await websocket.send_text(f"[DOC_STATUS:{json.dumps(document)}]")
                continue

            signed_in, chat_exists, has_title = _chat_state(user, chat_id)
            if not signed_in:
                await websocket.close(code=1008)
                return
            if not chat_exists:
                history = []  # a new chat, or one that was deleted in the meantime

            title = None if has_title else await generate_chat_title(user_message) or "New Chat"
            chat_id = _save_question(user.id, chat_id, title, user_message)
            if title:
                # Tells the frontend which chat this is, and to refresh the sidebar
                await websocket.send_text(f"[SESSION_ID:{chat_id}]")

            document = _document(user.id, chat_id)

            # Stream the reply token-by-token
            full_reply = ""
            try:
                async for token_chunk in stream_reply(
                    history, user_message, user.id,
                    active_document_id=document["document_id"] if document else None,
                    active_session_id=chat_id,
                ):
                    if not token_chunk.startswith(("[USAGE:", "[STATUS:", "[METRICS:", "[CHUNKS:")):
                        full_reply += token_chunk
                    await websocket.send_text(token_chunk)
            except WebSocketDisconnect:
                raise
            except Exception as e:
                logger.exception("Could not answer a chat message: %s", e)
                err_msg = f"\n\n{TROUBLE}"
                full_reply += err_msg
                await websocket.send_text(err_msg)

            # Saved before [DONE], so that the reply is there if the page is reloaded right after it
            _save_reply(user.id, chat_id, full_reply)

            # Signal to the client that streaming is complete
            await websocket.send_text("[DONE]")

            # Update conversation history
            history.append({"role": "user",  "text": user_message})
            history.append({"role": "model", "text": full_reply})

    except WebSocketDisconnect:
        return
    except Exception as exc:
        import traceback
        with open(DATA_DIR / "crash.log", "a", encoding="utf-8") as f:
            f.write(f"CRASH: {exc}\n{traceback.format_exc()}\n")
        raise
