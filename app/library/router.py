from __future__ import annotations
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File, Form
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload
import logging
import shutil
from pathlib import Path

from ..core.config import settings
from ..core.database import get_db
from ..core.deps import get_current_user, get_current_admin_user
from ..users.model import User
from .model import Book, Hold, Loan
from . import circulation
from .desk import BookDetails, book_info, copy_info
from .service import best_first, closest_books, loan_info, matching_books, member_account
from .rag import (
    add_document_to_kb, delete_all_documents, delete_document, list_documents,
    extract_text, PERSISTENT_KB_DIR, SUPPORTED_EXTENSIONS,
    ingest_documents
)

class ReingestPayload(BaseModel):
    chunk_size: int = 1000
    chunk_overlap: int = 200

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Library"])

# --- Pydantic Schemas for Requests/Responses ---

class BookCreate(BookDetails):
    total_copies: int = Field(default=1, ge=0, le=500)
    first_accession_no: Optional[int] = Field(default=None, ge=1, le=2_000_000_000)


# --- User Endpoints ---

@router.get("/api/library/site")
def get_site():
    """What the pages need to know before anyone has signed in."""
    return {"library": settings.LIBRARY_NAME, "google_sign_in": bool(settings.GOOGLE_CLIENT_ID)}


@router.get("/api/library/books")
def find_books(
    q: str = Query("", max_length=200), skip: int = Query(0, ge=0, le=100_000_000), limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    """Search the catalogue, and tell members which of the books they have or are waiting for."""
    q = q.strip()
    query = matching_books(db, q) if q else db.query(Book)
    total, closest = query.count(), False
    if q and not total:
        query, closest = closest_books(db, q), True
        total = query.count()
    query = best_first(query, q) if q else query.order_by(Book.title, Book.id)
    mine = {book_id: status for book_id, status in db.query(Hold.book_id, Hold.status).filter(
        Hold.user_id == user.id, Hold.status.in_(["active", "ready"]))}
    mine.update({book_id: status for book_id, status in db.query(Loan.book_id, Loan.status).filter(
        Loan.user_id == user.id, Loan.status == "borrowed")})
    fields = ("id", "title", "author", "alt_title", "alt_author", "genre", "call_number", "year", "language", "total_copies", "available_copies")
    return {"total": total, "closest": closest, "books": [
        {**{field: getattr(book, field) for field in fields}, "mine": mine.get(book.id)}
        for book in query.offset(skip).limit(limit)
    ]}


@router.post("/api/library/books/{book_id}/reserve")
def reserve_book(book_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Join the queue for a book that is not available."""
    hold = circulation.place_hold(db, user, book_id)
    db.commit()
    news = "We will email you" if settings.reminders_on else "It will show on your My books page"
    return {"message": f"You reserved '{hold.book.title}'. {news} when a copy is ready to collect."}


@router.get("/api/library/account")
def get_my_library_account(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """The member's loans, holds, fines and borrowing limits."""
    return member_account(db, user)


@router.get("/api/library/account/history")
def get_my_past_loans(
    skip: int = Query(0, ge=0, le=100_000_000), limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    """Books the member had before, the latest first."""
    past = db.query(Loan).options(joinedload(Loan.book)).filter(
        Loan.user_id == user.id, Loan.status != "borrowed"
    ).order_by(Loan.borrowed_at.desc(), Loan.id.desc())
    return {"total": past.count(), "loans": [
        {"id": loan.id, "title": loan.book.title, "author": loan.book.author, "status": loan.status,
         "returned_at": loan.returned_at.isoformat() if loan.returned_at else None}
        for loan in past.offset(skip).limit(limit)
    ]}


@router.post("/api/library/loans/{loan_id}/renew")
def renew_my_loan(loan_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Extend one of the member's own loans. Returning a book is done at the desk."""
    loan = db.query(Loan).filter(Loan.id == loan_id, Loan.user_id == user.id).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Loan not found.")
    circulation.renew(db, loan)
    db.commit()
    return member_account(db, user)


@router.post("/api/library/holds/{hold_id}/cancel")
def cancel_my_hold(hold_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Cancel one of the member's own holds."""
    hold = db.query(Hold).filter(Hold.id == hold_id, Hold.user_id == user.id).first()
    if not hold:
        raise HTTPException(status_code=404, detail="Hold not found.")
    circulation.cancel_hold(db, hold)
    db.commit()
    return member_account(db, user)


# --- Admin Endpoints ---

@router.get("/api/library/admin/books")
def admin_get_books(
    skip: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=100),
    search: Optional[str] = Query(None),
    db: Session = Depends(get_db), 
    admin: User = Depends(get_current_admin_user)
):
    """Get all books with pagination and search."""
    circulation.release_expired_holds(db)
    query = db.query(Book)
    if search:
        query = matching_books(db, search)
    
    total = query.count()
    books = query.order_by(Book.id.desc()).offset(skip).limit(limit).all()
    
    return {
        "books": [book_info(book) for book in books],
        "total": total
    }


@router.post("/api/library/admin/books")
def admin_add_book(book_in: BookCreate, db: Session = Depends(get_db), admin: User = Depends(get_current_admin_user)):
    """Add a new book with numbered copies."""
    book = Book(**book_in.model_dump(include=set(BookDetails.model_fields)), total_copies=0, available_copies=0)
    db.add(book)
    db.flush()
    if book_in.total_copies:
        circulation.add_copies(db, book, book_in.total_copies, book_in.first_accession_no)
    db.commit()
    return {**book_info(book), "copies": [copy_info(copy) for copy in book.copies]}


@router.get("/api/library/admin/loans")
def admin_get_all_loans(db: Session = Depends(get_db), admin: User = Depends(get_current_admin_user)):
    """Get all active loans across all users."""
    loans = db.query(Loan).filter(Loan.status == "borrowed").order_by(Loan.due_date.asc()).all()
    
    return [
        {**loan_info(db, loan), "user_id": loan.user_id, "username": loan.user.username}
        for loan in loans
    ]


# ── Knowledge Base Endpoints ──────────────────────────────────────────────────

def _check_kb_filename(filename: Optional[str]) -> str:
    """Accept plain file names only, so a path like ../../x.txt cannot leave the upload folder."""
    if not filename or filename != Path(filename).name or any(c in filename for c in "/\\:\0"):
        raise HTTPException(status_code=400, detail="Invalid file name.")
    return filename


def _check_chunk_settings(chunk_size: int, chunk_overlap: int) -> None:
    """Refuse settings that would make splitting a document never end."""
    if chunk_size < 1 or not 0 <= chunk_overlap < chunk_size:
        raise HTTPException(status_code=400, detail="Chunk overlap must be smaller than chunk size.")


@router.get("/api/library/admin/knowledge-base")
def admin_list_kb(admin: User = Depends(get_current_admin_user)):
    """List all documents in the knowledge base."""
    return {"documents": list_documents()}


@router.post("/api/library/admin/knowledge-base/upload")
async def admin_upload_kb(
    file: UploadFile = File(...),
    chunk_size: int = Form(1000),
    chunk_overlap: int = Form(200),
    admin: User = Depends(get_current_admin_user)
):
    """
    Upload any supported document to the knowledge base and ingest it into ChromaDB.
    Supported: .txt, .pdf, .md, .docx, .csv, .json, .xlsx
    """
    _check_kb_filename(file.filename)
    _check_chunk_settings(chunk_size, chunk_overlap)
    ext = Path(file.filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    # Save file to persistent knowledge_base directory
    dest = PERSISTENT_KB_DIR / file.filename
    try:
        contents = await file.read()
        with open(dest, "wb") as f:
            f.write(contents)
    except Exception:
        logger.exception("Could not save %s", file.filename)
        raise HTTPException(status_code=500, detail="The document could not be saved. Please try again.")

    # Extract text and ingest
    try:
        text = extract_text(dest)
        if not text.strip():
            dest.unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail="No text was found in this document.")

        add_document_to_kb(file.filename, text, chunk_size, chunk_overlap)
        
        return {
            "success": True,
            "message": f"'{file.filename}' ingested successfully.",
            "chunks": len(text) // chunk_size + 1
        }
    except HTTPException:
        raise
    except Exception:
        logger.exception("Could not index %s", file.filename)
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="The document could not be read. Please try another file.")


@router.delete("/api/library/admin/knowledge-base/file/{filename}")
def admin_delete_kb_file(filename: str, admin: User = Depends(get_current_admin_user)):
    """Delete a document so the assistant stops using it."""
    _check_kb_filename(filename)

    try:
        deleted = delete_document(filename)
    except Exception:
        logger.exception("Could not delete %s", filename)
        raise HTTPException(status_code=500, detail="The document could not be deleted. Please try again.")
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found.")

    return {"status": "success", "message": f"Deleted {filename} from knowledge base."}


@router.delete("/api/library/admin/knowledge-base")
def admin_clear_kb(admin: User = Depends(get_current_admin_user)):
    """Delete all public documents. Members' private uploads are kept."""
    try:
        delete_all_documents()
        return {"success": True, "message": "Knowledge base cleared."}
    except Exception:
        logger.exception("Could not clear the knowledge base")
        raise HTTPException(status_code=500, detail="The documents could not be deleted. Please try again.")


@router.post("/api/library/admin/knowledge-base/reingest")
def admin_reingest_kb(payload: ReingestPayload, admin: User = Depends(get_current_admin_user)):
    """Index every public document again with new chunk settings. Private uploads are not touched."""
    _check_chunk_settings(payload.chunk_size, payload.chunk_overlap)
    try:
        ingest_documents(
            chunk_size=payload.chunk_size,
            chunk_overlap=payload.chunk_overlap,
            include_uploads=True,
        )
        return {"success": True, "message": "Knowledge base rebuilt successfully."}
    except Exception:
        logger.exception("Could not rebuild the knowledge base")
        raise HTTPException(status_code=500, detail="The documents could not be read again. Please try once more.")

