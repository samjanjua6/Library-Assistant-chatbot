"""A copy set aside for a member must not stay blocked if they never collect it."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import pytest

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.chat.model import ChatSession  # noqa: F401  (registers the table)
from app.library import circulation
from app.library.model import Book, Hold, Loan
from app.library.service import (
    MemberArgs, MemberBookArgs, check_availability, get_my_holds, place_hold,
)
from app.users.model import User


@pytest.fixture(autouse=True)
def library():
    """Three members and one book with a single copy, borrowed by member 1."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.add_all(User(id=i, username=f"user{i}", email=f"user{i}@example.com") for i in (1, 2, 3))
        db.add(Book(id=1, title="Dune", author="Frank Herbert", total_copies=1, available_copies=1))
        db.commit()
        circulation.upgrade_library(db)
    assert borrow(1) == "success"
    yield
    Base.metadata.drop_all(bind=engine)


def borrow(user_id: int) -> str:
    with SessionLocal() as db:
        try:
            circulation.issue(db, db.get(User, user_id), accession_no=1)
        except circulation.LibraryError:
            return "failure"
        db.commit()
        return "success"


def give_back(user_id: int) -> None:
    with SessionLocal() as db:
        loan = db.query(Loan).filter(Loan.user_id == user_id, Loan.status == "borrowed").one()
        circulation.return_copy(db, loan.copy.accession_no)
        db.commit()


def hold(user_id: int) -> str:
    return json.loads(place_hold(MemberBookArgs(user_id=user_id, book_id=1)))["status"]


def available() -> int:
    return json.loads(check_availability(MemberBookArgs(user_id=1, book_id=1)))["available_copies"]


def hold_statuses() -> dict[int, str]:
    with SessionLocal() as db:
        return {h.user_id: h.status for h in db.query(Hold)}


def let_pickup_time_pass(extra: timedelta = timedelta(minutes=1)) -> None:
    with SessionLocal() as db:
        ready_at = datetime.utcnow() - timedelta(days=settings.HOLD_PICKUP_DAYS) - extra
        db.query(Hold).filter(Hold.status == "ready").update({"ready_at": ready_at})
        db.commit()


def test_returned_copy_is_kept_for_the_first_in_line():
    hold(2)
    hold(3)
    give_back(1)
    assert hold_statuses() == {2: "ready", 3: "active"}
    assert borrow(3) == "failure"
    assert borrow(2) == "success"
    assert hold_statuses()[2] == "fulfilled"


def test_hold_is_kept_until_the_pickup_time_is_over():
    hold(2)
    give_back(1)
    let_pickup_time_pass(extra=-timedelta(minutes=1))
    assert available() == 0
    assert hold_statuses() == {2: "ready"}


def test_expired_hold_frees_the_copy():
    hold(2)
    give_back(1)
    let_pickup_time_pass()
    assert borrow(3) == "success"
    assert hold_statuses() == {2: "expired"}


def test_expired_hold_passes_to_the_next_member_with_a_fresh_pickup_time():
    hold(2)
    hold(3)
    give_back(1)
    let_pickup_time_pass()
    assert available() == 0
    assert hold_statuses() == {2: "expired", 3: "ready"}
    assert borrow(2) == "failure"
    assert borrow(3) == "success"


def test_member_is_told_when_to_pick_up():
    hold(2)
    assert json.loads(get_my_holds(MemberArgs(user_id=2)))["results"][0]["pick_up_by"] is None
    give_back(1)
    pick_up_by = json.loads(get_my_holds(MemberArgs(user_id=2)))["results"][0]["pick_up_by"]
    days_left = datetime.fromisoformat(pick_up_by) - datetime.utcnow()
    assert timedelta(days=settings.HOLD_PICKUP_DAYS - 1) < days_left <= timedelta(days=settings.HOLD_PICKUP_DAYS)
