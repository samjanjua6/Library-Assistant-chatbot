"""
Lending rules: issuing, returning, renewing, holds and fines.

Every function works on the caller's session and leaves the commit to the caller,
except release_expired_holds(). A request the rules do not allow raises LibraryError,
whose message is meant for the member or librarian.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..core.config import settings
from ..users.model import User
from .model import Book, Copy, Fine, Hold, Loan, MemberCategory, make_searchable


class LibraryError(Exception):
    """The library's rules do not allow this."""


def in_words(day: date) -> str:
    """13 January 2027"""
    return f"{day.day} {day:%B %Y}"


def money(amount) -> str:
    return f"{settings.CURRENCY} {Decimal(amount):,.2f}".removesuffix(".00")


# ── Copies ────────────────────────────────────────────────────────────────────

def sync_counts(db: Session, book: Book) -> None:
    """Count the book's copies again after one of them changed."""
    db.flush()
    counts = dict(
        db.query(Copy.status, func.count()).filter(Copy.book_id == book.id).group_by(Copy.status).all()
    )
    book.available_copies = counts.get(Copy.AVAILABLE, 0)
    book.total_copies = sum(
        counts.get(status, 0) for status in (Copy.AVAILABLE, Copy.ON_LOAN, Copy.ON_HOLD, Copy.MISSING)
    )


def _new_accession_no(db: Session) -> int:
    return (db.query(func.max(Copy.accession_no)).scalar() or 0) + 1


def ensure_copies(db: Session, book: Book) -> None:
    """Give a book from before accession numbers its numbered copies, keeping its loans and holds."""
    if db.query(Copy.id).filter(Copy.book_id == book.id).first():
        return
    loans = db.query(Loan).filter(Loan.book_id == book.id, Loan.status == "borrowed").order_by(Loan.id).all()
    holds = db.query(Hold).filter(Hold.book_id == book.id, Hold.status == "ready").order_by(Hold.id).all()
    in_use = len(loans) + len(holds)
    total = max(book.total_copies or 0, in_use)
    if total == 0:
        return

    available = min(max(book.available_copies or 0, 0), total - in_use)
    # Copies the old counts could not account for start as missing, for a librarian to check
    statuses = (
        [Copy.ON_LOAN] * len(loans) + [Copy.ON_HOLD] * len(holds)
        + [Copy.AVAILABLE] * available + [Copy.MISSING] * (total - in_use - available)
    )
    first = _new_accession_no(db)
    added_at = book.created_at or datetime.utcnow()  # these books are not new arrivals
    copies = [Copy(accession_no=first + i, book_id=book.id, status=s, added_at=added_at)
              for i, s in enumerate(statuses)]
    db.add_all(copies)
    db.flush()

    now = datetime.utcnow()
    for item, copy in zip([*loans, *holds], copies):
        item.copy_id = copy.id
    for loan in loans:
        if loan.due_date < now:
            loan.fines_from = now  # nobody was told about late fees until now
    sync_counts(db, book)


def lock_book(db: Session, book_id: int) -> Optional[Book]:
    """Load a book and lock its row, so two requests cannot hand out the same copy."""
    book = db.query(Book).filter(Book.id == book_id).populate_existing().with_for_update().first()
    if book:
        ensure_copies(db, book)
    return book


def find_copy(db: Session, accession_no: int) -> Copy:
    copy = db.query(Copy).filter(Copy.accession_no == accession_no).first()
    if not copy:
        raise LibraryError(f"No book has accession number {accession_no}.")
    return copy


def _lock_copy(db: Session, accession_no: int) -> tuple[Book, Copy]:
    copy = find_copy(db, accession_no)
    book = lock_book(db, copy.book_id)
    db.refresh(copy)
    return book, copy


def add_copies(db: Session, book: Book, count: int, first: Optional[int] = None) -> list[Copy]:
    """Add copies with consecutive accession numbers. Members who are waiting get them first."""
    first = first or _new_accession_no(db)
    taken = db.query(func.min(Copy.accession_no)).filter(
        Copy.accession_no.between(first, first + count - 1)
    ).scalar()
    if taken:
        raise LibraryError(f"Accession number {taken} is already used.")
    copies = [Copy(accession_no=first + i, book_id=book.id) for i in range(count)]
    db.add_all(copies)
    assign_waiting_holds(db, book)
    return copies


def set_copy_status(db: Session, accession_no: int, status: str) -> Copy:
    """Correct the status of a copy that is not with, or set aside for, a member."""
    book, copy = _lock_copy(db, accession_no)
    if copy.status == Copy.ON_LOAN:
        raise LibraryError("This copy is on loan. Return it or mark it as lost instead.")
    if copy.status == Copy.ON_HOLD:
        raise LibraryError("This copy is set aside for a member. Cancel the hold first.")
    copy.status = status
    assign_waiting_holds(db, book)
    return copy


# ── Holds ─────────────────────────────────────────────────────────────────────

def assign_waiting_holds(db: Session, book: Book) -> None:
    """Set free copies aside for the members who have waited longest, then update the counts."""
    db.flush()
    while True:
        copy = first_available_copy(db, book.id)
        next_hold = copy and db.query(Hold).filter(
            Hold.book_id == book.id,
            Hold.status == "active"
        ).order_by(Hold.placed_at.asc(), Hold.id.asc()).first()
        if not next_hold:
            break
        next_hold.status = "ready"
        next_hold.ready_at = datetime.utcnow()
        next_hold.copy = copy
        copy.status = Copy.ON_HOLD
        db.flush()
    sync_counts(db, book)


def first_available_copy(db: Session, book_id: int) -> Optional[Copy]:
    return db.query(Copy).filter(
        Copy.book_id == book_id, Copy.status == Copy.AVAILABLE
    ).order_by(Copy.accession_no).first()


def _end_hold(hold: Hold, status: str) -> None:
    """Close a hold and put the copy that was set aside for it back on the shelf."""
    if hold.status == "ready" and hold.copy:
        hold.copy.status = Copy.AVAILABLE
    hold.status = status


def release_expired_holds(db: Session) -> None:
    """Free copies that were not picked up in time, passing them to the next member waiting."""
    cutoff = datetime.utcnow() - timedelta(days=settings.HOLD_PICKUP_DAYS)
    expired = (Hold.status == "ready") & (Hold.ready_at < cutoff)
    book_ids = [
        row.book_id
        for row in db.query(Hold.book_id).filter(expired).distinct().order_by(Hold.book_id)
    ]
    if not book_ids:
        return
    for book_id in book_ids:
        book = lock_book(db, book_id)
        # Read again under the lock: another request may have released these already
        for hold in db.query(Hold).filter(Hold.book_id == book_id, expired).populate_existing().all():
            _end_hold(hold, "expired")
        assign_waiting_holds(db, book)
    db.commit()


def pick_up_by(hold: Hold) -> Optional[datetime]:
    if hold.status != "ready" or not hold.ready_at:
        return None
    return hold.ready_at + timedelta(days=settings.HOLD_PICKUP_DAYS)


def place_hold(db: Session, user: User, book_id: int) -> Hold:
    release_expired_holds(db)
    book = lock_book(db, book_id)
    if not book:
        raise LibraryError("Book not found.")
    _check_membership(user)
    if _open_loan(db, user, book_id):
        raise LibraryError(f"'{book.title}' is already on loan to this member.")
    if book.available_copies > 0:
        raise LibraryError("Book is currently available. You can borrow it at the library desk instead of placing a hold.")
    if book.total_copies == 0:
        raise LibraryError(f"The library has no copies of '{book.title}' at the moment.")
    existing = _open_hold(db, user, book_id)
    if existing:
        raise LibraryError(f"User already has a hold on this book (Status: {existing.status}).")
    hold = Hold(book_id=book.id, user_id=user.id, status="active")
    db.add(hold)
    return hold


def cancel_hold(db: Session, hold: Hold) -> None:
    book = lock_book(db, hold.book_id)
    db.refresh(hold)
    if hold.status not in ("active", "ready"):
        raise LibraryError("This hold is already closed.")
    _end_hold(hold, "cancelled")
    assign_waiting_holds(db, book)


def _open_hold(db: Session, user: User, book_id: int) -> Optional[Hold]:
    return db.query(Hold).filter(
        Hold.user_id == user.id, Hold.book_id == book_id, Hold.status.in_(["active", "ready"])
    ).first()


# ── Members and fines ─────────────────────────────────────────────────────────

def default_category(db: Session) -> MemberCategory:
    """The category of members who were not given one: the oldest, normally 'Standard'."""
    category = db.query(MemberCategory).order_by(MemberCategory.id).first()
    if not category:
        category = MemberCategory(name="Standard")
        db.add(category)
        db.flush()
        db.refresh(category)
    return category


def category_of(db: Session, user: User) -> MemberCategory:
    return (user.category_id and db.get(MemberCategory, user.category_id)) or default_category(db)


def is_overdue(loan: Loan) -> bool:
    """A book can be returned until the end of its due date."""
    return loan.status == "borrowed" and datetime.utcnow().date() > loan.due_date.date()


def late_days(loan: Loan) -> int:
    start: date = max(loan.due_date, loan.fines_from or loan.due_date).date()
    return max(0, (datetime.utcnow().date() - start).days)


def replacement_cost(book: Book) -> Decimal:
    return Decimal(book.price if book.price is not None else settings.DEFAULT_BOOK_PRICE)


def late_fee(db: Session, loan: Loan) -> Decimal:
    """What the loan would cost if it was returned today. Never more than the book itself."""
    if loan.status != "borrowed":
        return Decimal(0)
    fee = late_days(loan) * Decimal(category_of(db, loan.user).fine_per_day)
    return min(fee, replacement_cost(loan.book))


def unpaid_fines(db: Session, user: User) -> list[Fine]:
    return db.query(Fine).filter(Fine.user_id == user.id, Fine.settled_at.is_(None)).order_by(Fine.id).all()


def open_loans(db: Session, user: User) -> list[Loan]:
    return db.query(Loan).filter(
        Loan.user_id == user.id, Loan.status == "borrowed"
    ).order_by(Loan.due_date).all()


def balance(db: Session, user: User) -> Decimal:
    """Everything the member owes: unpaid fines and the late fees running up right now."""
    return sum(
        [Decimal(fine.amount) for fine in unpaid_fines(db, user)]
        + [late_fee(db, loan) for loan in open_loans(db, user)],
        Decimal(0),
    )


def settle_fine(db: Session, fine: Fine, settled_as: str) -> None:
    db.refresh(fine, with_for_update=True)
    if fine.settled_at:
        raise LibraryError(f"This fine was already {fine.settled_as}.")
    fine.settled_at = datetime.utcnow()
    fine.settled_as = settled_as


def _check_membership(user: User) -> None:
    if user.is_blocked:
        raise LibraryError("This membership is blocked. Please speak to a librarian.")
    if user.expires_on and user.expires_on < datetime.utcnow().date():
        raise LibraryError(f"This membership expired on {in_words(user.expires_on)}. Please ask a librarian to renew it.")


def _open_loan(db: Session, user: User, book_id: int) -> Optional[Loan]:
    return db.query(Loan).filter(
        Loan.user_id == user.id, Loan.book_id == book_id, Loan.status == "borrowed"
    ).first()


def _check_can_borrow(db: Session, user: User, book_id: int) -> None:
    _check_membership(user)
    loans = open_loans(db, user)
    if any(loan.book_id == book_id for loan in loans):
        raise LibraryError("User has already borrowed this book and has not returned it yet.")
    if any(is_overdue(loan) for loan in loans):
        raise LibraryError("An overdue book has to be returned before another one can be borrowed.")
    owed = balance(db, user)
    if owed > 0:
        raise LibraryError(f"Outstanding fines of {money(owed)} have to be paid before borrowing.")
    limit = category_of(db, user).max_books
    if len(loans) >= limit:
        raise LibraryError(f"User has reached the maximum limit of {limit} borrowed books.")


# ── Issue, return, renew, lost ────────────────────────────────────────────────

def why_not_borrowable(db: Session, user: User, book: Book) -> Optional[str]:
    """The reason a member cannot borrow a book, or None if they can. Says nothing about free copies."""
    try:
        _check_can_borrow(db, user, book.id)
    except LibraryError as error:
        return str(error)
    return None


def issue(db: Session, user: User, accession_no: int) -> Loan:
    """Lend the copy a librarian scanned. Members and the assistant cannot do this themselves."""
    release_expired_holds(db)
    # Locking the member too keeps two requests from both passing the book limit
    user = db.query(User).filter(User.id == user.id).populate_existing().with_for_update().one()
    book, copy = _lock_copy(db, accession_no)
    _check_can_borrow(db, user, book.id)
    hold = _open_hold(db, user, book.id)
    _check_can_issue(db, copy, hold)
    if hold:
        _end_hold(hold, "fulfilled")
    copy.status = Copy.ON_LOAN
    now = datetime.utcnow()
    loan = Loan(
        book_id=book.id, user_id=user.id, copy_id=copy.id, status="borrowed",
        borrowed_at=now, due_date=now + timedelta(days=category_of(db, user).loan_days),
    )
    db.add(loan)
    assign_waiting_holds(db, book)
    return loan


def _check_can_issue(db: Session, copy: Copy, hold: Optional[Hold]) -> None:
    if copy.status == Copy.ON_LOAN:
        raise LibraryError(f"Accession number {copy.accession_no} is already on loan.")
    if copy.status == Copy.ON_HOLD and not (hold and hold.copy_id == copy.id):
        raise LibraryError("This copy is set aside for another member.")
    if copy.status in (Copy.LOST, Copy.WITHDRAWN):
        raise LibraryError(f"This copy is marked as {copy.status}. Change its status first.")


def _not_on_loan(db: Session, copy: Copy) -> str:
    """Loans from before accession numbers may name the wrong copy: say whose loan this could be."""
    message = f"Accession number {copy.accession_no} is not on loan."
    others = db.query(Loan).filter(
        Loan.book_id == copy.book_id, Loan.status == "borrowed", Loan.copy_id.is_not(None)
    ).order_by(Loan.due_date).limit(10).all()
    if others:
        borrowed = ", ".join(f"{loan.copy.accession_no} ({loan.user.username})" for loan in others)
        message += (f" Copies of this book that are: {borrowed}. If one of these members brought the book back, "
                    "return the number on their account instead.")
    return message


def return_copy(db: Session, accession_no: int) -> tuple[Loan, Optional[Fine], Optional[Hold]]:
    """Take a copy back. Returns the loan, the late fee if any, and the hold it is now set aside for."""
    book, copy = _lock_copy(db, accession_no)
    loan = db.query(Loan).filter(
        Loan.copy_id == copy.id, Loan.returned_at.is_(None), Loan.status.in_(["borrowed", "lost"])
    ).populate_existing().order_by(Loan.id.desc()).first()
    if not loan:
        raise LibraryError(_not_on_loan(db, copy))

    fine = None
    fee = late_fee(db, loan)
    if fee > 0:
        fine = Fine(user_id=loan.user_id, loan_id=loan.id, reason="late", amount=fee,
                    note=f"{late_days(loan)} days late")
        db.add(fine)
    loan.status = "returned"
    loan.returned_at = datetime.utcnow()
    copy.status = Copy.AVAILABLE
    assign_waiting_holds(db, book)
    next_hold = db.query(Hold).filter(Hold.copy_id == copy.id, Hold.status == "ready").first()
    return loan, fine, next_hold


def why_not_renewable(db: Session, loan: Loan) -> Optional[str]:
    """The reason a loan cannot be renewed, or None if it can."""
    limit = category_of(db, loan.user).max_renewals
    if loan.status != "borrowed":
        return "This book is not on loan."
    if is_overdue(loan):
        return "Overdue books cannot be renewed."
    if loan.renewals >= limit:
        return f"This loan was already renewed {loan.renewals} time(s), which is the limit." if limit \
            else "Loans in this member category cannot be renewed."
    if db.query(Hold.id).filter(Hold.book_id == loan.book_id, Hold.status == "active").first():
        return "Another member is waiting for this book."
    return None


def renew(db: Session, loan: Loan) -> Loan:
    lock_book(db, loan.book_id)
    db.refresh(loan)
    _check_membership(loan.user)
    problem = why_not_renewable(db, loan)
    if problem:
        raise LibraryError(problem)
    loan.due_date += timedelta(days=category_of(db, loan.user).loan_days)
    loan.renewals += 1
    return loan


def loan_of_copy(db: Session, accession_no: int) -> Loan:
    copy = find_copy(db, accession_no)
    loan = db.query(Loan).filter(Loan.copy_id == copy.id, Loan.status == "borrowed").first()
    if not loan:
        raise LibraryError(f"Accession number {accession_no} is not on loan.")
    return loan


def mark_lost(db: Session, accession_no: int) -> Fine:
    """A member lost the book they borrowed: charge its price and the processing fee."""
    book, copy = _lock_copy(db, accession_no)
    loan = loan_of_copy(db, accession_no)
    fine = Fine(
        user_id=loan.user_id, loan_id=loan.id, reason="lost",
        amount=replacement_cost(book) + settings.LOST_PROCESSING_FEE,
        note=f"Book {money(replacement_cost(book))} + processing {money(settings.LOST_PROCESSING_FEE)}",
    )
    db.add(fine)
    loan.status = "lost"
    copy.status = Copy.LOST
    sync_counts(db, book)
    return fine


# ── Upgrade ───────────────────────────────────────────────────────────────────

def upgrade_library(db: Session) -> None:
    """Bring data from before accession numbers and member categories up to date. Safe to repeat."""
    default_category(db)
    # Copies already waiting for pickup get a full pickup period from now
    db.query(Hold).filter(Hold.status == "ready", Hold.ready_at.is_(None)).update(
        {"ready_at": datetime.utcnow()}
    )
    for book in db.query(Book).filter(Book.search_text.is_(None)).yield_per(500):
        make_searchable(book)
    db.flush()
    numbered = db.query(Copy.book_id).distinct()
    old_books = db.query(Book).filter(Book.id.not_in(numbered)).order_by(Book.id).all()
    for book in old_books:
        ensure_copies(db, book)
    db.commit()
