"""Counting the shelves: scan every book, then see which ones were not found."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Query, Session, joinedload

from .circulation import LibraryError, find_copy, lock_book, set_copy_status, sync_counts
from .model import Copy, Loan, Stocktake, StocktakeScan


def current(db: Session) -> Optional[Stocktake]:
    return db.query(Stocktake).filter(Stocktake.finished_at.is_(None)).order_by(Stocktake.id).first()


def start(db: Session) -> Stocktake:
    stocktake = Stocktake()
    db.add(stocktake)
    return stocktake


def scanned_count(db: Session, stocktake: Stocktake) -> int:
    return db.query(StocktakeScan).filter(StocktakeScan.stocktake_id == stocktake.id).count()


def require_current(db: Session) -> Stocktake:
    stocktake = current(db)
    if not stocktake:
        raise LibraryError("No stocktaking is in progress.")
    return stocktake


def scan(db: Session, stocktake: Stocktake, accession_no: int) -> tuple[Copy, Optional[str]]:
    """Note that a copy was found. Also returns what the librarian should do about it, if anything."""
    copy = find_copy(db, accession_no)
    if not db.query(StocktakeScan).filter_by(stocktake_id=stocktake.id, copy_id=copy.id).first():
        db.add(StocktakeScan(stocktake_id=stocktake.id, copy_id=copy.id))
    if copy.status == Copy.MISSING:
        set_copy_status(db, accession_no, Copy.AVAILABLE)
        if copy.status == Copy.ON_HOLD:
            return copy, "It was missing, and a member is waiting for it. Take it to the desk."
        return copy, "It was missing and is now available again."
    notes = {
        Copy.ON_LOAN: "It is still on loan. Take it to the desk and return it.",
        Copy.LOST: "It was marked as lost. Take it to the desk.",
        Copy.WITHDRAWN: "It was withdrawn and should not be on the shelf.",
    }
    return copy, notes.get(copy.status)


def not_found(db: Session, stocktake: Stocktake) -> Query:
    """Copies that should be on the shelf but were not scanned."""
    scanned = db.query(StocktakeScan.copy_id).filter(StocktakeScan.stocktake_id == stocktake.id)
    # A book that came back after counting began may stand on a shelf that was already done
    came_back = db.query(Loan.copy_id).filter(
        Loan.returned_at >= stocktake.started_at, Loan.copy_id.is_not(None)
    )
    return db.query(Copy).options(joinedload(Copy.book)).filter(
        Copy.status == Copy.AVAILABLE,
        Copy.added_at < stocktake.started_at,
        Copy.id.not_in(scanned),
        Copy.id.not_in(came_back),
    ).order_by(Copy.accession_no)


def finish(db: Session, stocktake: Stocktake, mark_missing: bool) -> int:
    """End the stocktaking. Returns how many copies were marked as missing."""
    marked = 0
    if mark_missing:
        by_book: dict[int, list[Copy]] = {}
        for copy in not_found(db, stocktake).all():
            by_book.setdefault(copy.book_id, []).append(copy)
        for book_id in sorted(by_book):
            book = lock_book(db, book_id)
            for copy in by_book[book_id]:
                db.refresh(copy)
                if copy.status == Copy.AVAILABLE:  # not borrowed in the meantime
                    copy.status = Copy.MISSING
                    marked += 1
            sync_counts(db, book)
    stocktake.finished_at = datetime.utcnow()
    return marked
