"""Lists a librarian can view on screen or download as a spreadsheet."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, NamedTuple

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ..core.config import settings
from ..users.model import User
from . import circulation
from .model import Book, Copy, Fine, Loan, Reminder


class Report(NamedTuple):
    title: str
    uses_dates: bool
    columns: list[str]
    rows: Callable[[Session, datetime, datetime], list[list[Any]]]


def _name(user: User) -> str:
    return user.full_name or user.username


def _day(moment) -> str:
    return moment.strftime("%Y-%m-%d") if moment else ""


def _accession(loan: Loan):
    return loan.copy.accession_no if loan.copy else ""


def _loans(db: Session):
    return db.query(Loan).options(joinedload(Loan.book), joinedload(Loan.copy), joinedload(Loan.user))


def _overdue(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    loans = _loans(db).filter(Loan.status == "borrowed").order_by(Loan.due_date).all()
    today = datetime.utcnow().date()
    return [
        [_accession(l), l.book.title, l.user.member_no, _name(l.user), l.user.email, _day(l.due_date),
         (today - l.due_date.date()).days, circulation.late_fee(db, l)]
        for l in loans if circulation.is_overdue(l)
    ]


def _on_loan(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    loans = _loans(db).filter(Loan.status == "borrowed").order_by(Loan.due_date, Loan.id).all()
    return [[_accession(l), l.book.title, l.user.member_no, _name(l.user), _day(l.borrowed_at), _day(l.due_date)]
            for l in loans]


def _issued(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    loans = _loans(db).filter(Loan.borrowed_at >= start, Loan.borrowed_at < end).order_by(Loan.borrowed_at).all()
    return [
        [_day(l.borrowed_at), _accession(l), l.book.title, l.user.member_no, _name(l.user), _day(l.due_date), l.status]
        for l in loans
    ]


def _returned(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    loans = _loans(db).filter(Loan.returned_at >= start, Loan.returned_at < end).order_by(Loan.returned_at).all()
    return [
        [_day(l.returned_at), _accession(l), l.book.title, l.user.member_no, _name(l.user), _day(l.due_date)]
        for l in loans
    ]


def _fines(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    fines = db.query(Fine).options(joinedload(Fine.user)).filter(
        Fine.created_at >= start, Fine.created_at < end
    ).order_by(Fine.created_at).all()
    return [
        [_day(f.created_at), f.user.member_no, _name(f.user), f.reason, f.note or "", f.amount,
         f.settled_as or "unpaid", _day(f.settled_at)]
        for f in fines
    ]


def _popular(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    times = func.count(Loan.id)
    rows = db.query(Book.title, Book.author, Book.genre, times).join(Loan, Loan.book_id == Book.id).filter(
        Loan.borrowed_at >= start, Loan.borrowed_at < end
    ).group_by(Book.id, Book.title, Book.author, Book.genre).order_by(times.desc(), Book.title).limit(100).all()
    return [[title, author, genre or "", count] for title, author, genre, count in rows]


def _copies(db: Session, *conditions) -> list[Copy]:
    return db.query(Copy).options(joinedload(Copy.book)).filter(*conditions).order_by(Copy.accession_no).all()


def _register(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    return [
        [c.accession_no, _day(c.added_at), c.book.title, c.book.author, c.book.publisher or "", c.book.year or "",
         c.book.edition or "", c.book.isbn or "", c.book.call_number or "",
         "" if c.book.price is None else c.book.price, c.status.replace("_", " ")]
        for c in _copies(db)
    ]


def _new_arrivals(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    copies = db.query(Copy).options(joinedload(Copy.book)).filter(
        Copy.added_at >= start, Copy.added_at < end
    ).order_by(Copy.added_at.desc(), Copy.accession_no.desc()).all()
    return [
        [_day(c.added_at), c.accession_no, c.book.title, c.book.author, c.book.genre or "", c.book.call_number or ""]
        for c in copies
    ]


def _not_on_shelf(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    return [
        [c.accession_no, c.book.title, c.book.author, c.status, circulation.replacement_cost(c.book)]
        for c in _copies(db, Copy.status.in_([Copy.MISSING, Copy.LOST, Copy.WITHDRAWN]))
    ]


def _members(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    on_loan = dict(
        db.query(Loan.user_id, func.count()).filter(Loan.status == "borrowed").group_by(Loan.user_id).all()
    )
    unpaid = dict(
        db.query(Fine.user_id, func.sum(Fine.amount)).filter(Fine.settled_at.is_(None)).group_by(Fine.user_id).all()
    )
    return [
        [u.member_no, _name(u), u.roll_no or "", u.email, circulation.category_of(db, u).name,
         _day(u.expires_on), "blocked" if u.is_blocked else "active", on_loan.get(u.id, 0), unpaid.get(u.id, 0)]
        for u in db.query(User).order_by(User.id)
    ]


def _reminders(db: Session, start: datetime, end: datetime) -> list[list[Any]]:
    reminders = db.query(Reminder).options(joinedload(Reminder.user)).filter(
        Reminder.sent_at >= start, Reminder.sent_at < end
    ).order_by(Reminder.sent_at, Reminder.id).all()
    return [
        [_day(r.sent_at), r.user.member_no, _name(r.user), r.user.email, r.kind, r.book.title,
         f"not delivered: {r.problem}" if r.problem else "sent"]
        for r in reminders
    ]


REPORTS: dict[str, Report] = {
    "overdue": Report("Overdue books", False,
                      ["Accession no.", "Title", "Member no.", "Member", "Email", "Due", "Days late", f"Late fee ({settings.CURRENCY})"], _overdue),
    "on-loan": Report("Books on loan now", False,
                      ["Accession no.", "Title", "Member no.", "Member", "Issued", "Due"], _on_loan),
    "issued": Report("Books issued", True,
                     ["Date", "Accession no.", "Title", "Member no.", "Member", "Due", "Status"], _issued),
    "returned": Report("Books returned", True,
                       ["Date", "Accession no.", "Title", "Member no.", "Member", "Was due"], _returned),
    "fines": Report("Fines", True,
                    ["Date", "Member no.", "Member", "Reason", "Note", f"Amount ({settings.CURRENCY})", "Status", "Settled"], _fines),
    "reminders": Report("Reminder emails", True,
                        ["Date", "Member no.", "Member", "Email", "About", "Book", "Status"], _reminders),
    "popular": Report("Most borrowed", True, ["Title", "Author", "Subject", "Times borrowed"], _popular),
    "new-arrivals": Report("New arrivals", True,
                           ["Added", "Accession no.", "Title", "Author", "Subject", "Call number"], _new_arrivals),
    "register": Report("Accession register", False,
                       ["Accession no.", "Added", "Title", "Author", "Publisher", "Year", "Edition", "ISBN",
                        "Call number", f"Price ({settings.CURRENCY})", "Status"], _register),
    "not-on-shelf": Report("Missing, lost and withdrawn", False,
                           ["Accession no.", "Title", "Author", "Status", f"Value ({settings.CURRENCY})"], _not_on_shelf),
    "members": Report("Members", False,
                      ["Member no.", "Name", "Roll no.", "Email", "Category", "Expires", "Status", "On loan",
                       f"Unpaid fines ({settings.CURRENCY})"], _members),
}


def run_report(db: Session, report: Report, first_day: date, last_day: date) -> list[list[Any]]:
    """The report's rows. Both days are included."""
    start = datetime.combine(first_day, time.min)
    end = datetime.combine(last_day, time.min) + timedelta(days=1)
    return report.rows(db, start, end)


def _cell(value: Any) -> Any:
    """Members choose their own names, so do not let Excel run one as a formula."""
    return f"'{value}" if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def to_csv(columns: list[str], rows: list[list[Any]]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(columns)
    writer.writerows([_cell(value) for value in row] for row in rows)
    return out.getvalue().encode("utf-8-sig")  # the marker makes Excel read Urdu and accents correctly


def summary(db: Session) -> dict[str, Any]:
    """The numbers at the top of the librarian desk."""
    copies = dict(db.query(Copy.status, func.count()).group_by(Copy.status).all())
    today = datetime.combine(datetime.utcnow().date(), time.min)
    return {
        "titles": db.query(Book).count(),
        "copies": sum(n for status, n in copies.items() if status not in (Copy.LOST, Copy.WITHDRAWN)),
        "available": copies.get(Copy.AVAILABLE, 0),
        "on_loan": copies.get(Copy.ON_LOAN, 0),
        "waiting_for_pickup": copies.get(Copy.ON_HOLD, 0),
        "missing": copies.get(Copy.MISSING, 0),
        "overdue": db.query(Loan).filter(Loan.status == "borrowed", Loan.due_date < today).count(),
        "members": db.query(User).count(),
        "unpaid_fines": float(db.query(func.sum(Fine.amount)).filter(Fine.settled_at.is_(None)).scalar() or 0),
    }
