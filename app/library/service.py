"""What members can do themselves, through the assistant or their dashboard."""
import json
from typing import Any, Callable, Dict, Optional

from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from . import circulation
from .circulation import LibraryError, money
from .model import Book, Fine, Hold, Loan, MemberPhoto
from .text import plain, words
from ..core.config import settings
from ..core.database import SessionLocal
from ..users.model import User


# --- Pydantic Models for Tools ---

class SearchBooksArgs(BaseModel):
    query: str = Field(..., description="The title, author, genre, ISBN or keyword to search for")

class MemberArgs(BaseModel):
    user_id: int = Field(..., description="The ID of the member")

class MemberBookArgs(MemberArgs):
    book_id: int = Field(..., description="The ID of the book")


# --- Shared by the assistant, the dashboard and the librarian desk ---

# Say nothing about which book is meant
SMALL_WORDS = {
    "a", "an", "and", "book", "books", "by", "in", "of", "on", "the", "to",
    # Roman Urdu writes بانگِ درا as Bang-e-Dara or Bang-i Dara
    "e", "i", "ki", "ka", "ke", "aur", "kitab",
    *map(plain, ("کی", "کا", "کے", "اور", "و", "کتاب", "کتابیں")),
}
MAX_SEARCH_WORDS = 10
MAX_SEARCH_RESULTS = 20


def _search_words(text: str) -> list[str]:
    found = words(text)[:MAX_SEARCH_WORDS]
    return [word for word in found if word not in SMALL_WORDS] or found or [plain(text)]


def _mentions(word: str):
    return Book.search_text.contains(word, autoescape=True)


def matching_books(db: Session, text: str):
    """Books that mention every word of the text, in any order: 'dune herbert' finds Dune by Frank Herbert."""
    return db.query(Book).filter(*map(_mentions, _search_words(text)))


def closest_books(db: Session, text: str):
    """Books that mention any word of the text."""
    return db.query(Book).filter(or_(*map(_mentions, _search_words(text))))


def best_first(query, text: str):
    """Most matching words first, then titles that mention one, the shortest first: Dune before its sequels."""
    wanted = _search_words(text)
    matches = sum(case((_mentions(word), 1), else_=0) for word in wanted)
    in_title = case((or_(*(Book.search_title.contains(word, autoescape=True) for word in wanted)), 1), else_=0)
    return query.order_by(matches.desc(), in_title.desc(), func.length(Book.title), Book.title, Book.id)


def loan_info(db: Session, loan: Loan) -> Dict[str, Any]:
    return {
        "id": loan.id,
        "book_id": loan.book_id,
        "title": loan.book.title,
        "author": loan.book.author,
        "accession_no": loan.copy.accession_no if loan.copy else None,
        "borrowed_at": loan.borrowed_at.isoformat(),
        "due_date": loan.due_date.isoformat(),
        "returned_at": loan.returned_at.isoformat() if loan.returned_at else None,
        "status": loan.status,
        "overdue": circulation.is_overdue(loan),
        "late_fee": float(circulation.late_fee(db, loan)),
        "cannot_renew_because": circulation.why_not_renewable(db, loan),
    }


def hold_info(hold: Hold) -> Dict[str, Any]:
    pick_up_by = circulation.pick_up_by(hold)
    return {
        "hold_id": hold.id,
        "book_id": hold.book_id,
        "title": hold.book.title,
        "status": hold.status,
        "placed_at": hold.placed_at.isoformat(),
        "pick_up_by": pick_up_by.isoformat() if pick_up_by else None,
        "accession_no": hold.copy.accession_no if hold.status == "ready" and hold.copy else None,
    }


def fine_info(fine: Fine) -> Dict[str, Any]:
    return {
        "id": fine.id,
        "reason": fine.reason,
        "note": fine.note,
        "title": fine.loan.book.title if fine.loan else None,
        "amount": float(fine.amount),
        "created_at": fine.created_at.isoformat(),
        "settled_at": fine.settled_at.isoformat() if fine.settled_at else None,
        "settled_as": fine.settled_as,
    }


def open_holds(db: Session, user: User) -> list[Hold]:
    return db.query(Hold).filter(
        Hold.user_id == user.id, Hold.status.in_(["active", "ready"])
    ).order_by(Hold.placed_at).all()


def member_account(db: Session, user: User) -> Dict[str, Any]:
    """Everything the library knows about a member's borrowing."""
    circulation.release_expired_holds(db)
    category = circulation.category_of(db, user)
    past = db.query(Loan).filter(
        Loan.user_id == user.id, Loan.status != "borrowed"
    ).order_by(Loan.borrowed_at.desc()).limit(20).all()
    settled = db.query(Fine).filter(
        Fine.user_id == user.id, Fine.settled_at.is_not(None)
    ).order_by(Fine.settled_at.desc(), Fine.id.desc())
    photo_date = db.query(MemberPhoto.updated_at).filter(MemberPhoto.user_id == user.id).scalar()
    return {
        "id": user.id,
        "member_no": user.member_no,
        "username": user.username,
        "email": user.email,
        "full_name": user.full_name,
        "roll_no": user.roll_no,
        "phone": user.phone,
        "photo": photo_date.isoformat() if photo_date else None,  # changes with every new photo
        "expires_on": user.expires_on.isoformat() if user.expires_on else None,
        "is_blocked": user.is_blocked,
        "category_id": category.id,
        "category": category.name,
        "max_books": category.max_books,
        "loan_days": category.loan_days,
        "currency": settings.CURRENCY,
        "balance": float(circulation.balance(db, user)),
        "loans": [loan_info(db, loan) for loan in circulation.open_loans(db, user)],
        "holds": [hold_info(hold) for hold in open_holds(db, user)],
        "fines": [fine_info(fine) for fine in circulation.unpaid_fines(db, user)],
        "settled_fines": [fine_info(fine) for fine in settled],
        "history": [loan_info(db, loan) for loan in past],
    }


# --- Tools for the assistant ---

def _run(action: Callable[[Session], Dict[str, Any]]) -> str:
    """Run a tool in its own session and return its outcome as JSON."""
    db = SessionLocal()
    try:
        result = action(db)
        db.commit()
        return json.dumps({"status": "success", **result}, ensure_ascii=False)
    except LibraryError as e:
        db.rollback()
        return json.dumps({"status": "failure", "reason": str(e)}, ensure_ascii=False)
    except Exception as e:
        db.rollback()
        return json.dumps({"status": "error", "message": str(e)})
    finally:
        db.close()


def _member(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if not user:
        raise LibraryError("Member not found.")
    return user


def search_books(args: SearchBooksArgs) -> str:
    """Search for books by title, author, genre, ISBN or keyword."""
    def action(db: Session):
        circulation.release_expired_holds(db)
        query, note = matching_books(db, args.query), ""
        total = query.count()
        if not total:
            query, note = closest_books(db, args.query), "No book matches every word. These are the closest. "
            total = query.count()
        if not total:
            return {"status": "no_results", "message": f"No books found matching '{args.query}'."}
        books = best_first(query, args.query).limit(MAX_SEARCH_RESULTS).all()
        if total > len(books):
            note += f"Showing {len(books)} of {total} books. A more specific search finds the others."
        return {"total": total, "message": note.strip(), "results": [
            {
                "id": b.id,
                "title": b.title,
                "author": b.author,
                "title_in_other_script": b.alt_title,
                "available_copies": b.available_copies
            } for b in books
        ]}
    return _run(action)


def _how_to_borrow(db: Session, user: User, book: Book) -> str:
    """What this member has to do to get the book. Only a librarian can issue it."""
    problem = circulation.why_not_borrowable(db, user, book)
    if problem:
        return f"The member cannot borrow it now: {problem}"
    at_the_desk = f"A librarian issues it at the library desk. The member number is {user.member_no}."
    if any(hold.book_id == book.id and hold.status == "ready" for hold in open_holds(db, user)):
        return f"A copy is set aside for the member. {at_the_desk}"
    if book.available_copies > 0:
        return at_the_desk
    return "No copy is free. The member can reserve it." if book.total_copies else "The library has no copies of it now."


def check_availability(args: MemberBookArgs) -> str:
    """Check if a book is available and how the member can get it."""
    def action(db: Session):
        circulation.release_expired_holds(db)
        book = db.get(Book, args.book_id)
        if not book:
            raise LibraryError("Book not found.")
        return {
            "title": book.title,
            "available_copies": book.available_copies,
            "total_copies": book.total_copies,
            "call_number": book.call_number,
            "how_to_borrow": _how_to_borrow(db, _member(db, args.user_id), book),
        }
    return _run(action)


def renew_loan(args: MemberBookArgs) -> str:
    """Extend the loan of a book the member has borrowed."""
    def action(db: Session):
        loan = db.query(Loan).filter(
            Loan.user_id == args.user_id, Loan.book_id == args.book_id, Loan.status == "borrowed"
        ).first()
        if not loan:
            raise LibraryError("The member has not borrowed this book.")
        circulation.renew(db, loan)
        return {"message": f"Renewed '{loan.book.title}'.", "due_date": loan.due_date.isoformat()}
    return _run(action)


def get_my_borrowed_books(args: MemberArgs) -> str:
    """Get a list of active loans for the user."""
    return _run(lambda db: {"results": [
        loan_info(db, loan) for loan in circulation.open_loans(db, _member(db, args.user_id))
    ]})


def place_hold(args: MemberBookArgs) -> str:
    """Place a hold on an unavailable book."""
    def action(db: Session):
        hold = circulation.place_hold(db, _member(db, args.user_id), args.book_id)
        db.flush()
        news = "will get an email" if settings.reminders_on else "can see on their dashboard"
        return {"message": f"Successfully placed a hold on '{hold.book.title}'. The member {news} when it is ready."}
    return _run(action)


def cancel_hold(args: MemberBookArgs) -> str:
    """Give up the member's place in the queue, or the copy that was set aside."""
    def action(db: Session):
        hold = db.query(Hold).filter(
            Hold.user_id == args.user_id, Hold.book_id == args.book_id,
            Hold.status.in_(["active", "ready"]),
        ).first()
        if not hold:
            raise LibraryError("The member has no hold on this book.")
        circulation.cancel_hold(db, hold)
        return {"message": f"Cancelled the hold on '{hold.book.title}'."}
    return _run(action)


def get_my_holds(args: MemberArgs) -> str:
    """Get a list of active or ready holds for the user."""
    def action(db: Session):
        circulation.release_expired_holds(db)
        return {"results": [hold_info(hold) for hold in open_holds(db, _member(db, args.user_id))]}
    return _run(action)


def get_my_account(args: MemberArgs) -> str:
    """Get the member's borrowing limits, membership and what they owe."""
    def action(db: Session):
        user = _member(db, args.user_id)
        category = circulation.category_of(db, user)
        return {
            "member_no": user.member_no,
            "category": category.name,
            "books_allowed": category.max_books,
            "books_borrowed": len(circulation.open_loans(db, user)),
            "loan_days": category.loan_days,
            "renewals_allowed": category.max_renewals,
            "late_fee_per_day": money(category.fine_per_day),
            "membership_expires_on": user.expires_on.isoformat() if user.expires_on else None,
            "is_blocked": user.is_blocked,
            "total_owed": money(circulation.balance(db, user)),
            "unpaid_fines": [fine_info(fine) for fine in circulation.unpaid_fines(db, user)],
        }
    return _run(action)
