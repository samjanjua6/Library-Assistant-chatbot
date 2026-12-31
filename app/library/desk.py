"""Endpoints of the librarian desk. All of them require an administrator."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field, ValidationInfo, field_validator
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload, selectinload, undefer

from ..core.config import settings
from ..core.database import get_db
from ..core.deps import get_current_admin_user
from ..core.security import hash_password
from ..users.model import User
from . import circulation, importing, marc, photos, printing, stocktaking
from .circulation import LibraryError, money
from .model import Book, Copy, Fine, Hold, Loan, MemberCategory, MemberPhoto
from .reports import REPORTS, run_report, summary, to_csv
from .service import matching_books, member_account

router = APIRouter(
    prefix="/api/library/desk",
    tags=["Librarian desk"],
    dependencies=[Depends(get_current_admin_user)],
)

# Which part of a long list to send
Skip = Annotated[int, Query(ge=0, le=100_000_000)]
Limit = Annotated[int, Query(ge=1, le=100)]
MAX_LABELS = 1000
# The largest whole number the database can store
AccessionNo = Field(ge=1, le=2_147_483_647)
Money = Field(ge=0, le=99_999_999, max_digits=10, decimal_places=2)


# --- Requests ---

class _Details(BaseModel):
    """Forms send empty text for fields that were left blank."""
    @field_validator("*", mode="before")
    @classmethod
    def blank_is_empty(cls, value, info: ValidationInfo):
        if not isinstance(value, str) or info.field_name == "password" and value:
            return value
        return value.strip() or None


class BookDetails(_Details):
    title: str
    author: str
    alt_title: Optional[str] = None
    alt_author: Optional[str] = None
    genre: Optional[str] = None
    isbn: Optional[str] = None
    publisher: Optional[str] = None
    place: Optional[str] = None
    year: Optional[int] = Field(default=None, ge=0, le=9999)
    edition: Optional[str] = None
    pages: Optional[str] = None
    language: Optional[str] = None
    call_number: Optional[str] = None
    keywords: Optional[str] = None
    price: Optional[Decimal] = Field(default=None, ge=0, le=99_999_999, max_digits=10, decimal_places=2)

    @field_validator("language")
    @classmethod
    def usual_name(cls, value):
        return marc.language_name(value)


class NewCopies(BaseModel):
    count: int = Field(ge=1, le=500)
    first_accession_no: Optional[int] = Field(default=None, ge=1, le=2_000_000_000)


class CopyStatus(BaseModel):
    status: Literal["available", "missing", "lost", "withdrawn"]


class MemberDetails(_Details):
    full_name: Optional[str] = Field(default=None, max_length=255)
    roll_no: Optional[str] = Field(default=None, max_length=50)
    phone: Optional[str] = Field(default=None, max_length=50)
    category_id: Optional[int] = None
    expires_on: Optional[date] = None
    is_blocked: bool = False


class NewMember(MemberDetails):
    username: str = Field(min_length=3, max_length=50)
    email: str = Field(min_length=5, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: Optional[str] = Field(default=None, min_length=6, max_length=128)


class CategoryDetails(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    max_books: int = Field(ge=0, le=1000)
    loan_days: int = Field(ge=1, le=3650)
    max_renewals: int = Field(ge=0, le=100)
    fine_per_day: Decimal = Money


class IssueRequest(BaseModel):
    member_id: int
    accession_no: int = AccessionNo


class ScannedCopy(BaseModel):
    accession_no: int = AccessionNo


class NewFine(BaseModel):
    member_id: int
    loan_id: Optional[int] = None
    reason: Literal["damage", "other"]
    amount: Decimal = Field(gt=0, le=99_999_999, max_digits=10, decimal_places=2)
    note: Optional[str] = Field(default=None, max_length=255)


class Settlement(BaseModel):
    settled_as: Literal["paid", "waived"]


class FinishStocktake(BaseModel):
    mark_missing: bool


# --- Helpers ---

def _find(db: Session, model, item_id: int, name: str):
    item = db.get(model, item_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"{name} not found.")
    return item


def book_info(book: Book) -> dict[str, Any]:
    return {
        "id": book.id,
        **{field: getattr(book, field) for field in BookDetails.model_fields if field != "price"},
        "price": None if book.price is None else float(book.price),
        "total_copies": book.total_copies,
        "available_copies": book.available_copies,
    }


def copy_info(copy: Copy) -> dict[str, Any]:
    return {"accession_no": copy.accession_no, "status": copy.status, "title": copy.book.title,
            "book_id": copy.book_id, "added_at": copy.added_at.isoformat()}


def _holder(user: User, until: datetime) -> dict[str, Any]:
    return {"member_id": user.id, "member_no": user.member_no, "name": user.full_name or user.username,
            "until": until.isoformat()}


def _holders(db: Session, book: Book) -> dict[int, dict[str, Any]]:
    """Who each copy is lent to or set aside for."""
    loans = db.query(Loan).options(joinedload(Loan.user)).filter(Loan.book_id == book.id, Loan.status == "borrowed")
    holds = db.query(Hold).options(joinedload(Hold.user)).filter(Hold.book_id == book.id, Hold.status == "ready")
    return {
        **{hold.copy_id: _holder(hold.user, circulation.pick_up_by(hold)) for hold in holds},
        **{loan.copy_id: _holder(loan.user, loan.due_date) for loan in loans},
    }


def category_info(category: MemberCategory) -> dict[str, Any]:
    return {
        "id": category.id,
        "name": category.name,
        "max_books": category.max_books,
        "loan_days": category.loan_days,
        "max_renewals": category.max_renewals,
        "fine_per_day": float(category.fine_per_day),
    }


def _update_member(db: Session, user: User, details: MemberDetails) -> None:
    if details.category_id is not None:
        _find(db, MemberCategory, details.category_id, "Member category")
    if details.roll_no and db.query(User.id).filter(User.roll_no == details.roll_no, User.id != user.id).first():
        raise LibraryError(f"Roll number {details.roll_no} belongs to another member.")
    for field in MemberDetails.model_fields:
        setattr(user, field, getattr(details, field))


def _parse_numbers(text: str) -> list[int]:
    """Read '1-24, 30' as the numbers it means, in order and without repeats."""
    numbers: dict[int, None] = {}
    for part in filter(None, (p.strip() for p in text.split(","))):
        match = re.fullmatch(r"(\d{1,9})(?:\s*-\s*(\d{1,9}))?", part)
        if not match:
            raise LibraryError(f"'{part}' is not a number or a range like 1-24.")
        first, last = int(match[1]), int(match[2] or match[1])
        if last < first or last - first >= MAX_LABELS:
            raise LibraryError(f"The range {part} is not valid. Print at most {MAX_LABELS} at a time.")
        numbers.update(dict.fromkeys(range(first, last + 1)))
    if not 0 < len(numbers) <= MAX_LABELS:
        raise LibraryError(f"Choose between 1 and {MAX_LABELS} numbers.")
    return list(numbers)


def _download(content: bytes, media_type: str, filename: str) -> Response:
    return Response(content, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/summary")
def get_summary(db: Session = Depends(get_db)):
    circulation.release_expired_holds(db)
    return {"library": settings.LIBRARY_NAME, "currency": settings.CURRENCY, **summary(db)}


# --- Issue and return ---

@router.post("/issue")
def issue_book(request: IssueRequest, db: Session = Depends(get_db)):
    """Lend the scanned copy to a member."""
    user = _find(db, User, request.member_id, "Member")
    loan = circulation.issue(db, user, request.accession_no)
    db.commit()
    return {
        "message": f"Issued '{loan.book.title}' ({request.accession_no}). Due {circulation.in_words(loan.due_date)}.",
        "member": member_account(db, user),
    }


@router.post("/return")
def return_book(request: ScannedCopy, db: Session = Depends(get_db)):
    """Take a copy back from whoever borrowed it."""
    loan, fine, hold = circulation.return_copy(db, request.accession_no)
    db.commit()
    notes = []
    if fine:
        notes.append(f"Late fee: {money(fine.amount)} ({fine.note}).")
    if hold:
        notes.append(f"Keep it at the desk: it is reserved for {hold.user.full_name or hold.user.username} "
                     f"({hold.user.member_no}).")
    if db.query(Fine).filter(Fine.loan_id == loan.id, Fine.reason == "lost", Fine.settled_at.is_(None)).first():
        notes.append("The member still has a charge for losing this book. Waive it if it no longer applies.")
    return {
        "message": f"Returned '{loan.book.title}' ({request.accession_no}).",
        "notes": notes,
        "loan_id": loan.id,
        "member": member_account(db, loan.user),
    }


@router.post("/renew")
def renew_book(request: ScannedCopy, db: Session = Depends(get_db)):
    loan = circulation.renew(db, circulation.loan_of_copy(db, request.accession_no))
    db.commit()
    return {"message": f"Renewed '{loan.book.title}'. Now due {circulation.in_words(loan.due_date)}.",
            "member": member_account(db, loan.user)}


@router.post("/lost")
def report_lost(request: ScannedCopy, db: Session = Depends(get_db)):
    """The member lost the copy they borrowed."""
    fine = circulation.mark_lost(db, request.accession_no)
    db.commit()
    return {"message": f"Marked {request.accession_no} as lost and charged {money(fine.amount)}.",
            "member": member_account(db, fine.user)}


@router.post("/holds/{hold_id}/cancel")
def cancel_member_hold(hold_id: int, db: Session = Depends(get_db)):
    hold = _find(db, Hold, hold_id, "Hold")
    circulation.cancel_hold(db, hold)
    db.commit()
    return {"message": f"Cancelled the hold on '{hold.book.title}'.", "member": member_account(db, hold.user)}


# --- Fines ---

@router.post("/fines")
def add_fine(request: NewFine, db: Session = Depends(get_db)):
    user = _find(db, User, request.member_id, "Member")
    if request.loan_id is not None and _find(db, Loan, request.loan_id, "Loan").user_id != user.id:
        raise LibraryError("This loan belongs to another member.")
    db.add(Fine(user_id=user.id, loan_id=request.loan_id, reason=request.reason,
                amount=request.amount, note=request.note))
    db.commit()
    return {"message": f"Charged {money(request.amount)}.", "member": member_account(db, user)}


@router.post("/fines/{fine_id}/settle")
def settle_fine(fine_id: int, request: Settlement, db: Session = Depends(get_db)):
    fine = _find(db, Fine, fine_id, "Fine")
    circulation.settle_fine(db, fine, request.settled_as)
    db.commit()
    return {"message": f"{money(fine.amount)} {request.settled_as}.", "member": member_account(db, fine.user)}


# --- Members ---

@router.get("/members")
def find_members(
    q: str = "", librarians: bool = False, skip: Skip = 0, limit: Limit = 20, db: Session = Depends(get_db),
):
    """Search by name, username, email or roll number. A scanned card finds exactly one member."""
    q = q.strip()
    query = db.query(User)
    if librarians:
        query = query.filter(User.is_admin)
    card = re.fullmatch(r"[Mm](\d{5,9})", q)
    card_owner = card and db.get(User, int(card[1]))
    if card_owner:
        query = query.filter(User.id == card_owner.id)
    elif q:
        pattern = f"%{q}%"
        query = query.filter(or_(
            User.username.ilike(pattern), User.full_name.ilike(pattern),
            User.email.ilike(pattern), User.roll_no.ilike(pattern),
        ))
    total = query.count()
    return {
        "total": total,
        "members": [
            {"id": u.id, "member_no": u.member_no, "username": u.username, "full_name": u.full_name,
             "roll_no": u.roll_no, "email": u.email, "category": circulation.category_of(db, u).name,
             "is_blocked": u.is_blocked, "is_admin": u.is_admin}
            for u in query.order_by(User.id.desc()).offset(skip).limit(limit)
        ],
    }


@router.post("/members")
def register_member(details: NewMember, db: Session = Depends(get_db)):
    """Register a member at the desk. Without a password they sign in with Google."""
    email = details.email.lower()
    if db.query(User.id).filter(or_(User.username == details.username, func.lower(User.email) == email)).first():
        raise LibraryError("Username or email already exists.")
    user = User(username=details.username, email=email,
                hashed_password=hash_password(details.password) if details.password else None)
    _update_member(db, user, details)
    db.add(user)
    db.commit()
    return member_account(db, user)


@router.get("/members/{member_id}")
def get_member(member_id: int, db: Session = Depends(get_db)):
    return member_account(db, _find(db, User, member_id, "Member"))


@router.put("/members/{member_id}")
def update_member(member_id: int, details: MemberDetails, db: Session = Depends(get_db)):
    user = _find(db, User, member_id, "Member")
    _update_member(db, user, details)
    db.commit()
    return member_account(db, user)


@router.get("/members/{member_id}/photo")
def get_photo(member_id: int, db: Session = Depends(get_db)):
    photo = _find(db, MemberPhoto, member_id, "Photo")
    return Response(photo.image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.put("/members/{member_id}/photo")
def save_photo(member_id: int, photo: UploadFile, db: Session = Depends(get_db)):
    user = _find(db, User, member_id, "Member")
    image = photos.make_photo(photo.file.read(photos.MAX_PHOTO_BYTES + 1))
    db.merge(MemberPhoto(user_id=user.id, image=image, updated_at=datetime.utcnow()))
    db.commit()
    return member_account(db, user)


@router.delete("/members/{member_id}/photo")
def delete_photo(member_id: int, db: Session = Depends(get_db)):
    user = _find(db, User, member_id, "Member")
    db.query(MemberPhoto).filter(MemberPhoto.user_id == user.id).delete()
    db.commit()
    return member_account(db, user)


@router.get("/categories")
def get_categories(db: Session = Depends(get_db)):
    return [category_info(c) for c in db.query(MemberCategory).order_by(MemberCategory.id)]


@router.post("/categories")
def add_category(details: CategoryDetails, db: Session = Depends(get_db)):
    return _save_category(db, MemberCategory(), details)


@router.put("/categories/{category_id}")
def update_category(category_id: int, details: CategoryDetails, db: Session = Depends(get_db)):
    return _save_category(db, _find(db, MemberCategory, category_id, "Member category"), details)


def _save_category(db: Session, category: MemberCategory, details: CategoryDetails):
    same_name = db.query(MemberCategory).filter(MemberCategory.name.ilike(details.name)).first()
    if same_name and same_name.id != category.id:
        raise LibraryError(f"There is already a category called '{same_name.name}'.")
    for field, value in details.model_dump().items():
        setattr(category, field, value)
    db.add(category)
    db.commit()
    return category_info(category)


# --- Books and copies ---

@router.get("/books")
def find_books(q: str = "", skip: Skip = 0, limit: Limit = 20, db: Session = Depends(get_db)):
    """Search the catalogue. An accession number also finds the book it belongs to."""
    q = q.strip()
    query = matching_books(db, q) if q else db.query(Book)
    first = []  # the book with this accession number comes before all others
    if re.fullmatch(r"\d{1,9}", q):
        scanned = db.query(Copy).filter(Copy.accession_no == int(q)).first()
        if scanned:
            first = [scanned.book]
            query = query.filter(Book.id != scanned.book_id)
    total = len(first) + query.count()
    books = first[skip:]
    books += query.order_by(Book.id.desc()).offset(max(0, skip - len(first))).limit(limit - len(books))
    return {"total": total, "books": [book_info(book) for book in books]}


@router.get("/books/{book_id}")
def get_book(book_id: int, db: Session = Depends(get_db)):
    book = _find(db, Book, book_id, "Book")
    holders = _holders(db, book)
    return {**book_info(book), "copies": [{**copy_info(copy), "holder": holders.get(copy.id)} for copy in book.copies]}


@router.put("/books/{book_id}")
def update_book(book_id: int, details: BookDetails, db: Session = Depends(get_db)):
    book = _find(db, Book, book_id, "Book")
    for field, value in details.model_dump().items():
        setattr(book, field, value)
    db.commit()
    return get_book(book_id, db)


@router.post("/books/{book_id}/copies")
def add_copies(book_id: int, request: NewCopies, db: Session = Depends(get_db)):
    book = circulation.lock_book(db, book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found.")
    circulation.add_copies(db, book, request.count, request.first_accession_no)
    db.commit()
    return get_book(book_id, db)


@router.put("/copies/{accession_no}")
def change_copy_status(accession_no: int, request: CopyStatus, db: Session = Depends(get_db)):
    copy = circulation.set_copy_status(db, accession_no, request.status)
    db.commit()
    return get_book(copy.book_id, db)


@router.get("/copies/{accession_no}/history")
def get_copy_history(accession_no: int, db: Session = Depends(get_db)):
    """Everyone who borrowed this copy, the latest first."""
    copy = circulation.find_copy(db, accession_no)
    loans = db.query(Loan).options(joinedload(Loan.user)).filter(Loan.copy_id == copy.id).order_by(Loan.id.desc())
    return {**copy_info(copy), "loans": [
        {"member_id": loan.user_id, "member_no": loan.user.member_no, "name": loan.user.full_name or loan.user.username,
         "borrowed_at": loan.borrowed_at.isoformat(), "due_date": loan.due_date.isoformat(),
         "returned_at": loan.returned_at.isoformat() if loan.returned_at else None, "status": loan.status}
        for loan in loans
    ]}


# --- Bringing books in and out ---

@router.get("/import/template")
def get_import_template():
    return _download(importing.template(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "books.xlsx")


@router.post("/import")
def import_books(
    file: UploadFile = File(...),
    columns: Optional[str] = Form(None),
    save: bool = Form(False),
    db: Session = Depends(get_db),
):
    """Add many books at once. Without save it only says what would happen. columns says what each column holds."""
    try:
        chosen = [str(key) if key else None for key in json.loads(columns)] if columns else None
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="The columns are not valid.")
    return importing.bring_in(db, file.file.read(importing.MAX_BYTES + 1), file.filename or "", chosen, save)


@router.get("/export")
def export_records(
    format: Literal["mrc", "xml"] = "mrc", book_id: Optional[int] = None, db: Session = Depends(get_db),
):
    """Standard library records (MARC 21) of one book or the whole catalogue, for Koha or PakCat."""
    query = db.query(Book).options(undefer(Book.marc), selectinload(Book.copies)).order_by(Book.id)
    if book_id:
        query = query.filter(Book.id == book_id)
    # A part at a time, so that a large catalogue does not fill the memory
    content = marc.to_file((marc.record_of(book) for book in query.yield_per(500)), as_xml=format == "xml")
    return _download(content, "application/xml" if format == "xml" else "application/marc", f"catalogue.{format}")


# --- Reports and printing ---

@router.get("/reports")
def list_reports():
    return [{"name": name, "title": r.title, "uses_dates": r.uses_dates} for name, r in REPORTS.items()]


@router.get("/reports/{name}")
def get_report(
    name: str,
    first_day: Optional[date] = None,
    last_day: Optional[date] = None,
    format: Literal["json", "csv"] = "json",
    skip: Skip = 0,
    limit: Limit = 50,
    db: Session = Depends(get_db),
):
    """Run a report over the last 30 days, or over the days that were asked for. A download has all rows."""
    report = REPORTS.get(name)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found.")
    last_day = last_day or datetime.utcnow().date()
    first_day = first_day or last_day - timedelta(days=30)
    if first_day > last_day or last_day.year > 9000:
        raise LibraryError("The first day must be before the last day.")
    if format == "csv":
        _, rows = run_report(db, report, first_day, last_day)
        return _download(to_csv(report.columns, rows), "text/csv; charset=utf-8", f"{name}_{last_day}.csv")
    total, rows = run_report(db, report, first_day, last_day, skip, limit)
    return {"title": report.title, "columns": report.columns, "total": total,
            "rows": [[float(v) if isinstance(v, Decimal) else v for v in row] for row in rows]}


@router.get("/labels")
def print_labels(numbers: str, db: Session = Depends(get_db)):
    """Barcode labels for accession numbers such as '1-24, 30'."""
    copies = db.query(Copy).options(joinedload(Copy.book)).filter(
        Copy.accession_no.in_(_parse_numbers(numbers))
    ).order_by(Copy.accession_no).all()
    if not copies:
        raise LibraryError("No books have these accession numbers.")
    return _download(printing.book_labels(copies), "application/pdf", "book_labels.pdf")


@router.get("/cards")
def print_cards(numbers: str, db: Session = Depends(get_db)):
    """Member cards for member numbers such as '1-10, 15'."""
    wanted = _parse_numbers(re.sub(r"[Mm](?=\d)", "", numbers))
    users = db.query(User).filter(User.id.in_(wanted)).order_by(User.id).all()
    if not users:
        raise LibraryError("No members have these numbers.")
    pictures = dict(db.query(MemberPhoto.user_id, MemberPhoto.image).filter(MemberPhoto.user_id.in_(wanted)).all())
    cards = [(user, circulation.category_of(db, user).name, pictures.get(user.id)) for user in users]
    return _download(printing.member_cards(cards), "application/pdf", "member_cards.pdf")


# --- Stocktaking ---

@router.get("/stocktake")
def get_stocktake(skip: Skip = 0, limit: Limit = 50, db: Session = Depends(get_db)):
    """How the count is going, with one page of the copies that were not found yet."""
    stocktake = stocktaking.current(db)
    if not stocktake:
        return {"running": False, "total": 0}
    not_found = stocktaking.not_found(db, stocktake)
    return {
        "running": True,
        "started_at": stocktake.started_at.isoformat(),
        "scanned": stocktaking.scanned_count(db, stocktake),
        "total": not_found.count(),
        "not_found_copies": [copy_info(copy) for copy in not_found.offset(skip).limit(limit)],
    }


@router.post("/stocktake")
def start_stocktake(db: Session = Depends(get_db)):
    if not stocktaking.current(db):
        stocktaking.start(db)
        db.commit()
    return get_stocktake(db=db)


@router.post("/stocktake/scan")
def scan_copy(request: ScannedCopy, db: Session = Depends(get_db)):
    copy, note = stocktaking.scan(db, stocktaking.require_current(db), request.accession_no)
    db.commit()
    return {"accession_no": copy.accession_no, "title": copy.book.title, "note": note}


@router.post("/stocktake/finish")
def finish_stocktake(request: FinishStocktake, db: Session = Depends(get_db)):
    marked = stocktaking.finish(db, stocktaking.require_current(db), request.mark_missing)
    db.commit()
    return {"message": f"Stocktaking finished. {marked} copies were marked as missing."}
