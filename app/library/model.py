from __future__ import annotations
from datetime import datetime

from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, LargeBinary, Numeric, String, Text, UniqueConstraint, event
from sqlalchemy.orm import deferred, relationship

from ..core.database import Base
from .text import plain


class Book(Base):
    """A title in the catalogue. The physical books are its copies."""
    __tablename__ = "books"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, index=True, nullable=False)
    author = Column(String, index=True, nullable=False)
    # The same in the other script: Bang-e-Dara for بانگ درا, or the other way round
    alt_title = Column(String, nullable=True)
    alt_author = Column(String, nullable=True)
    genre = Column(String, index=True)  # shown to librarians as "subject"
    isbn = Column(String, index=True, nullable=True)
    publisher = Column(String, nullable=True)
    place = Column(String, nullable=True)  # of publication
    year = Column(Integer, nullable=True)
    edition = Column(String, nullable=True)
    pages = Column(String, nullable=True)
    language = Column(String, nullable=True)
    call_number = Column(String, index=True, nullable=True)
    keywords = Column(String, nullable=True)
    price = Column(Numeric(10, 2), nullable=True)  # what a lost copy costs the member
    marc = deferred(Column(Text, nullable=True))  # the standard record it came from, see marc.py
    # What a search looks through, kept up to date by keep_searchable()
    search_title = deferred(Column(Text, nullable=True))
    search_text = deferred(Column(Text, nullable=True))
    # Counted from the copies by circulation.sync_counts(), never set by hand
    total_copies = Column(Integer, default=1)
    available_copies = Column(Integer, default=1)
    created_at = Column(DateTime, default=datetime.utcnow)

    copies = relationship("Copy", back_populates="book", order_by="Copy.accession_no")
    loans = relationship("Loan", back_populates="book")
    holds = relationship("Hold", back_populates="book")


def make_searchable(book: Book) -> None:
    isbn = (book.isbn or "").replace("-", "").replace(" ", "")
    book.search_title = plain("\n".join(filter(None, (book.title, book.alt_title))))
    book.search_text = plain("\n".join(filter(None, (
        book.title, book.alt_title, book.author, book.alt_author, book.genre, book.isbn, isbn, book.publisher,
        book.keywords, book.call_number, book.language,
    ))))


@event.listens_for(Book, "before_insert")
@event.listens_for(Book, "before_update")
def keep_searchable(mapper, connection, book: Book) -> None:
    make_searchable(book)


class Copy(Base):
    """One physical book, identified by the accession number on its label."""
    __tablename__ = "copies"

    AVAILABLE, ON_LOAN, ON_HOLD = "available", "on_loan", "on_hold"
    MISSING, LOST, WITHDRAWN = "missing", "lost", "withdrawn"

    id = Column(Integer, primary_key=True)
    accession_no = Column(Integer, unique=True, index=True, nullable=False)
    book_id = Column(Integer, ForeignKey("books.id"), index=True, nullable=False)
    status = Column(String, default=AVAILABLE, nullable=False)
    added_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    book = relationship("Book", back_populates="copies")


class MemberCategory(Base):
    """Lending rules for a group of members, such as students or faculty."""
    __tablename__ = "member_categories"

    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    max_books = Column(Integer, default=3, nullable=False)
    loan_days = Column(Integer, default=14, nullable=False)
    max_renewals = Column(Integer, default=1, nullable=False)
    fine_per_day = Column(Numeric(10, 2), default=10, nullable=False)


class MemberPhoto(Base):
    """Kept apart from the members, so that listing them does not load every picture."""
    __tablename__ = "member_photos"

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True, autoincrement=False)
    image = Column(LargeBinary, nullable=False)  # a JPEG made by photos.make_photo()
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class Loan(Base):
    __tablename__ = "loans"

    id = Column(Integer, primary_key=True, index=True)
    book_id = Column(Integer, ForeignKey("books.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    copy_id = Column(Integer, ForeignKey("copies.id"), index=True, nullable=True)
    borrowed_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    due_date = Column(DateTime, nullable=False)
    returned_at = Column(DateTime, nullable=True)
    renewals = Column(Integer, default=0, server_default="0", nullable=False)
    # Set for loans that were already late when late fees were introduced
    fines_from = Column(DateTime, nullable=True)
    status = Column(String, default="borrowed")  # "borrowed", "returned" or "lost"

    book = relationship("Book", back_populates="loans")
    copy = relationship("Copy")
    user = relationship("User")


class Hold(Base):
    __tablename__ = "holds"

    id = Column(Integer, primary_key=True, index=True)
    book_id = Column(Integer, ForeignKey("books.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    copy_id = Column(Integer, ForeignKey("copies.id"), nullable=True)  # the copy set aside
    placed_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    ready_at = Column(DateTime, nullable=True)  # when a copy was set aside for this hold
    status = Column(String, default="active")  # "active", "ready", "fulfilled", "expired", "cancelled"

    book = relationship("Book", back_populates="holds")
    copy = relationship("Copy")
    user = relationship("User")


class Fine(Base):
    """Money a member owes. Late fees of books still on loan are not stored, see late_fee()."""
    __tablename__ = "fines"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
    loan_id = Column(Integer, ForeignKey("loans.id"), nullable=True)
    reason = Column(String, nullable=False)  # "late", "lost", "damage" or "other"
    note = Column(String, nullable=True)
    amount = Column(Numeric(10, 2), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    settled_at = Column(DateTime, nullable=True)
    settled_as = Column(String, nullable=True)  # "paid" or "waived"

    user = relationship("User")
    loan = relationship("Loan")


class Reminder(Base):
    """An email that was sent to a member about one loan or hold."""
    __tablename__ = "reminders"

    DUE, OVERDUE, READY = "due soon", "overdue", "ready to collect"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    loan_id = Column(Integer, ForeignKey("loans.id"), index=True, nullable=True)
    hold_id = Column(Integer, ForeignKey("holds.id"), index=True, nullable=True)
    kind = Column(String, nullable=False)
    due_on = Column(Date, nullable=True)  # the loan's due date at that moment
    sent_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    problem = Column(String, nullable=True)  # why the email could not be delivered

    user = relationship("User")
    loan = relationship("Loan")
    hold = relationship("Hold")

    @property
    def book(self) -> Book:
        return (self.loan or self.hold).book


class Stocktake(Base):
    """A count of the shelves: every copy that is scanned was found."""
    __tablename__ = "stocktakes"

    id = Column(Integer, primary_key=True)
    started_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    finished_at = Column(DateTime, nullable=True)


class StocktakeScan(Base):
    __tablename__ = "stocktake_scans"
    __table_args__ = (UniqueConstraint("stocktake_id", "copy_id"),)

    id = Column(Integer, primary_key=True)
    stocktake_id = Column(Integer, ForeignKey("stocktakes.id"), nullable=False)
    copy_id = Column(Integer, ForeignKey("copies.id"), nullable=False)
    scanned_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    copy = relationship("Copy")
