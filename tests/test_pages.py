"""Long lists are sent page by page: every entry is on exactly one page, and the total counts all of them."""
from __future__ import annotations

import os
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.core.deps import get_current_admin_user, get_current_user
from app.library.circulation import upgrade_library
from app.library.model import Book, Copy, Fine, Loan, Stocktake
from app.library.reports import REPORTS
from app.main import app
from app.users.model import User

client = TestClient(app)
DESK = "/api/library/desk"
BOOKS = 25


@pytest.fixture(autouse=True)
def library():
    """25 books with one copy each, 25 members, and loans that all began at the same moment."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    now = datetime.utcnow()
    with SessionLocal() as db:
        for i in range(1, BOOKS + 1):
            db.add(User(username=f"user{i}", email=f"user{i}@example.com", is_admin=i <= 12))
            db.add(Book(title="Same title" if i % 2 else f"Book {i}", author="A", total_copies=1, available_copies=1))
            db.flush()
        db.commit()
        upgrade_library(db)
        copies = db.query(Copy).order_by(Copy.accession_no).all()
        for i, copy in enumerate(copies, 1):
            loan = {"book_id": copy.book_id, "copy_id": copy.id, "borrowed_at": now - timedelta(days=20)}
            db.add(Loan(user_id=1, status="returned", returned_at=now, due_date=now, **loan))
            db.add(Loan(user_id=i, status="borrowed", due_date=now - timedelta(days=3), **loan))
            db.add(Fine(user_id=1, reason="late", amount=10))
        db.commit()
        ids = [user.id for user in db.query(User).order_by(User.id)]
    app.dependency_overrides[get_current_admin_user] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: SessionLocal().get(User, ids[0])
    yield
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def pages(path: str, key: str, size: int = 10, **params) -> list:
    """All entries, collected page by page."""
    found, total = [], None
    while total is None or len(found) < total:
        res = client.get(path, params={**params, "skip": len(found), "limit": size})
        assert res.status_code == 200, res.text
        page = res.json()
        assert total in (None, page["total"]) and page[key], "the total changed or a page was empty"
        assert len(page[key]) == min(size, page["total"] - len(found))
        total = page["total"]
        found += page[key]
    beyond = client.get(path, params={**params, "skip": total, "limit": size}).json()
    assert beyond[key] == [] and beyond["total"] == total
    return found


@pytest.mark.parametrize("path, key", [
    (f"{DESK}/books", "books"), (f"{DESK}/members", "members"),
    ("/api/library/books", "books"), ("/api/library/account/history", "loans"),
])
def test_every_entry_is_on_one_page(path, key):
    ids = [entry["id"] for entry in pages(path, key)]
    assert len(ids) == len(set(ids)) == BOOKS


def test_a_scanned_number_comes_first_and_is_not_repeated():
    with SessionLocal() as db:  # "7" is in the title of one book and on the label of another
        db.query(Book).filter(Book.id.in_(range(10, 22))).update({"search_text": "volume 7", "search_title": "volume 7"})
        db.commit()
        scanned = db.query(Copy).filter(Copy.accession_no == 7).one().book_id
    ids = [book["id"] for book in pages(f"{DESK}/books", "books", size=5, q="7")]
    assert ids[0] == scanned and len(ids) == len(set(ids)) == 13


def test_librarians_can_be_listed_alone():
    found = pages(f"{DESK}/members", "members", size=5, librarians=True)
    assert len(found) == 12 and all(member["is_admin"] for member in found)


@pytest.mark.parametrize("name", REPORTS)
def test_pages_of_a_report_make_up_the_download(name):
    full = client.get(f"{DESK}/reports/{name}", params={"format": "csv"}).content.decode("utf-8-sig").splitlines()[1:]
    if name in ("reminders", "not-on-shelf"):
        assert full == [] and client.get(f"{DESK}/reports/{name}").json()["total"] == 0
        return
    rows = pages(f"{DESK}/reports/{name}", "rows", size=10)
    assert len(rows) == len(full) >= BOOKS
    first = {"register": 0, "on-loan": 0, "overdue": 0, "new-arrivals": 1, "members": 0}
    if name in first:
        column = first[name]
        assert [str(row[column]) for row in rows] == [line.split(",")[column] for line in full]


def test_copies_not_found_yet():
    with SessionLocal() as db:
        db.query(Loan).delete()
        db.query(Copy).update({"status": Copy.AVAILABLE})
        db.commit()
    assert client.get(f"{DESK}/stocktake").json() == {"running": False, "total": 0}
    with SessionLocal() as db:
        db.add(Stocktake(started_at=datetime.utcnow() + timedelta(seconds=1)))
        db.commit()
    numbers = [copy["accession_no"] for copy in pages(f"{DESK}/stocktake", "not_found_copies")]
    assert numbers == list(range(1, BOOKS + 1))


def test_impossible_pages_are_refused():
    for path in (f"{DESK}/books", f"{DESK}/members", f"{DESK}/reports/register", f"{DESK}/stocktake",
                 "/api/library/books", "/api/library/account/history"):
        for wrong in ({"skip": -1}, {"limit": 0}, {"limit": 101}, {"skip": 10**30}):
            assert client.get(path, params=wrong).status_code == 422, (path, wrong)


def test_past_loans_are_only_the_members_own():
    assert {loan["status"] for loan in pages("/api/library/account/history", "loans")} == {"returned"}
    app.dependency_overrides[get_current_user] = lambda: SessionLocal().query(User).filter(User.username == "user2").one()
    assert client.get("/api/library/account/history").json() == {"total": 0, "loans": []}
