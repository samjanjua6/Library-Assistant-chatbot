"""The librarian desk: issuing, returning, fines, members, copies, reports, printing and stocktaking."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.chat.service import CATALOG_TOOLS, execute_tool
from app.core import database
from app.core.database import Base, SessionLocal, engine
from app.core.deps import get_current_admin_user, get_current_user
from app.library.circulation import upgrade_library
from app.library.model import Book, Copy, Fine, Hold, Loan, MemberCategory
from app.main import app
from app.users.model import User

client = TestClient(app)
DESK = "/api/library/desk"


@pytest.fixture(autouse=True)
def library():
    """Members 1-3 and two books: Dune with copies 1 and 2, Emma with copy 3 (price 12)."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.add_all(User(username=f"user{i}", email=f"user{i}@example.com") for i in (1, 2, 3))
        db.add(Book(title="Dune", author="Frank Herbert", total_copies=2, available_copies=2))
        db.flush()
        db.add(Book(title="Emma", author="Jane Austen", total_copies=1, available_copies=1, price=12))
        db.commit()
        upgrade_library(db)
    app.dependency_overrides[get_current_admin_user] = lambda: None
    yield
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def post(path: str, status: int = 200, **body):
    res = client.post(f"{DESK}{path}", json=body)
    assert res.status_code == status, res.text
    return res.json()


def put(path: str, status: int = 200, **body):
    res = client.put(f"{DESK}{path}", json=body)
    assert res.status_code == status, res.text
    return res.json()


def get(path: str, status: int = 200, **params):
    res = client.get(f"{DESK}{path}", params=params)
    assert res.status_code == status, res.text
    return res.json()


def issue(member: int, accession_no: int, status: int = 200):
    return post("/issue", status, member_id=member, accession_no=accession_no)


def give_back(accession_no: int, status: int = 200):
    return post("/return", status, accession_no=accession_no)


def ask(tool: str, member: int = 1, **args) -> dict:
    """Use a tool the way the assistant does."""
    return json.loads(execute_tool(tool, json.dumps(args), member))


def make_late(accession_no: int, days: int) -> None:
    with SessionLocal() as db:
        loan = db.query(Loan).join(Copy, Loan.copy_id == Copy.id).filter(
            Copy.accession_no == accession_no, Loan.status == "borrowed").one()
        loan.due_date = datetime.utcnow() - timedelta(days=days)
        db.commit()


def statuses() -> dict[int, str]:
    with SessionLocal() as db:
        return {c.accession_no: c.status for c in db.query(Copy)}


def set_status(accession_no: int, status: str, expected: int = 200):
    res = client.put(f"{DESK}/copies/{accession_no}", json={"status": status})
    assert res.status_code == expected, res.text
    return res.json()


def counts(book_id: int = 1) -> tuple[int, int]:
    with SessionLocal() as db:
        book = db.get(Book, book_id)
        return book.total_copies, book.available_copies


# --- Access ---

def test_members_cannot_use_the_desk():
    app.dependency_overrides.clear()
    client.post("/signup", json={"username": "plain", "email": "plain@example.com", "password": "password123"})
    token = client.post("/login", json={"username_or_email": "plain", "password": "password123"}).json()["access_token"]
    desk_routes = [r for r in app.openapi()["paths"].items() if r[0].startswith(DESK)]
    assert len(desk_routes) > 15
    for path, methods in desk_routes:
        url = path.replace("{name}", "overdue")
        for part in ("member_id", "category_id", "book_id", "fine_id", "hold_id", "accession_no"):
            url = url.replace("{%s}" % part, "1")
        for method in methods:
            assert client.request(method, url, headers={"Authorization": f"Bearer {token}"}).status_code == 403, url
            assert client.request(method, url).status_code == 401, url


# --- Issue and return ---

def test_issue_and_return():
    member = issue(1, 2)["member"]
    assert [loan["accession_no"] for loan in member["loans"]] == [2]
    assert statuses()[2] == "on_loan" and counts() == (2, 1)
    assert "already on loan" in issue(2, 2, status=400)["detail"]

    result = give_back(2)
    assert result["notes"] == [] and result["member"]["loans"] == []
    assert statuses()[2] == "available" and counts() == (2, 2)
    give_back(2, status=400)


def test_unknown_numbers_are_explained():
    assert "999" in issue(1, 999, status=400)["detail"]
    assert "999" in give_back(999, status=400)["detail"]
    issue(99, 1, status=404)


def test_member_cannot_borrow_the_same_title_twice():
    issue(1, 1)
    issue(1, 2, status=400)


def test_wrong_copy_from_the_shelf_can_be_sorted_out():
    """The account says copy 1, but the member brings back copy 2."""
    issue(1, 1)
    assert "1 (user1)" in give_back(2, status=400)["detail"]
    give_back(1)
    assert counts() == (2, 2)


def test_returned_copy_is_reserved_for_the_next_member():
    issue(1, 3)
    assert ask("place_hold", 2, book_id=2)["status"] == "success"
    assert "user2 (M00002)" in give_back(3)["notes"][0]
    assert "another member" in issue(3, 3, status=400)["detail"]
    issue(2, 3)
    with SessionLocal() as db:
        assert db.query(Hold).one().status == "fulfilled"


def test_hold_is_freed_when_the_member_takes_another_copy():
    issue(1, 1)
    issue(2, 2)
    ask("place_hold", 3, book_id=1)
    give_back(1)
    added = post("/books/1/copies", count=1)["copies"][-1]["accession_no"]
    issue(3, added)
    assert statuses()[1] == "available"


def test_cancelled_hold_passes_the_copy_on():
    issue(1, 3)
    ask("place_hold", 2, book_id=2)
    ask("place_hold", 3, book_id=2)
    give_back(3)
    assert ask("cancel_hold", 2, book_id=2)["status"] == "success"
    hold, = get("/members/3")["holds"]
    assert hold["status"] == "ready" and hold["accession_no"] == 3
    post(f"/holds/{hold['hold_id']}/cancel")
    assert statuses()[3] == "available"
    post(f"/holds/{hold['hold_id']}/cancel", status=400)


# --- Late fees and fines ---

def test_late_fee_is_charged_and_blocks_borrowing_until_paid():
    issue(1, 1)
    make_late(1, days=4)
    member = get("/members/1")
    assert member["balance"] == 40.0 and member["loans"][0]["overdue"]
    assert "overdue" in issue(1, 3, status=400)["detail"]

    result = give_back(1)
    assert "Rs 40" in result["notes"][0]
    assert result["member"]["balance"] == 40.0
    assert "Rs 40" in issue(1, 3, status=400)["detail"]

    fine_id = result["member"]["fines"][0]["id"]
    assert post(f"/fines/{fine_id}/settle", settled_as="paid")["member"]["balance"] == 0
    post(f"/fines/{fine_id}/settle", status=400, settled_as="waived")
    issue(1, 3)


def test_book_is_not_late_on_its_due_date():
    issue(1, 1)
    make_late(1, days=0)
    assert get("/members/1")["balance"] == 0
    assert give_back(1)["notes"] == []


def test_late_fee_never_exceeds_the_price_of_the_book():
    issue(1, 3)
    make_late(3, days=500)
    assert give_back(3)["member"]["balance"] == 12.0


def test_lost_book_is_charged_and_can_still_be_found():
    issue(1, 3)
    result = post("/lost", accession_no=3)
    assert result["member"]["balance"] == 512.0  # price 12 + processing 500
    assert statuses()[3] == "lost" and counts(2) == (0, 0)

    assert "Waive" in give_back(3)["notes"][0]
    assert statuses()[3] == "available" and counts(2) == (1, 1)


def test_damage_can_be_charged():
    issue(1, 1)
    loan_id = give_back(1)["loan_id"]
    result = post("/fines", member_id=1, loan_id=loan_id, reason="damage", amount="5.00", note="Torn page")
    assert result["member"]["fines"][0]["title"] == "Dune"
    post("/fines", status=400, member_id=2, loan_id=loan_id, reason="damage", amount="5.00")
    for amount in ("0", "-5", "NaN"):
        post("/fines", status=422, member_id=1, reason="other", amount=amount)


# --- Renewing ---

def test_renewal_rules():
    issue(1, 3)
    due = datetime.fromisoformat(get("/members/1")["loans"][0]["due_date"])
    renewed = ask("renew_loan", book_id=2)
    assert datetime.fromisoformat(renewed["due_date"]) == due + timedelta(days=14)
    assert "limit" in ask("renew_loan", book_id=2)["reason"]


def test_overdue_or_awaited_books_cannot_be_renewed():
    issue(1, 3)
    ask("place_hold", 2, book_id=2)
    assert "waiting" in post("/renew", status=400, accession_no=3)["detail"]
    ask("cancel_hold", 2, book_id=2)
    make_late(3, days=1)
    assert "Overdue" in post("/renew", status=400, accession_no=3)["detail"]


# --- Members ---

def test_category_sets_the_rules():
    faculty = post("/categories", name="Faculty", max_books=1, loan_days=60, max_renewals=0, fine_per_day=2)
    post("/categories", status=400, name="faculty", max_books=1, loan_days=60, max_renewals=0, fine_per_day=2)
    put("/members/1", full_name="Dr. Khan", category_id=faculty["id"])
    loan, = issue(1, 1)["member"]["loans"]
    days = datetime.fromisoformat(loan["due_date"]) - datetime.fromisoformat(loan["borrowed_at"])
    assert days == timedelta(days=60)
    assert "limit of 1" in issue(1, 3, status=400)["detail"]
    assert loan["cannot_renew_because"]
    make_late(1, days=3)
    assert get("/members/1")["balance"] == 6.0


def test_blocked_and_expired_members_cannot_borrow():
    put("/members/1", is_blocked=True)
    assert "blocked" in issue(1, 1, status=400)["detail"]
    put("/members/1", expires_on=str(datetime.utcnow().date() - timedelta(days=1)))
    assert "expired" in issue(1, 1, status=400)["detail"]
    assert "expired" in ask("check_availability", book_id=1)["how_to_borrow"]
    put("/members/1", expires_on=str(datetime.utcnow().date()))
    issue(1, 1)


def test_register_and_find_members():
    new = post("/members", username="sara", email="Sara@Example.com", password="password123",
               full_name="Sara Ali", roll_no="BSCS-7", phone="", expires_on="")
    assert new["phone"] is None and new["category"] == "Standard"
    assert client.post("/login", json={"username_or_email": "sara", "password": "password123"}).status_code == 200
    for q in (new["member_no"], new["member_no"].lower(), "sara a", "bscs-7", "sara@example"):
        assert [m["id"] for m in get("/members", q=q)["members"]] == [new["id"]], q

    post("/members", status=400, username="sara2", email="sara@example.com")
    post("/members", status=400, username="omar", email="omar@example.com", roll_no="BSCS-7")
    put("/members/1", status=400, roll_no="BSCS-7")
    put(f"/members/{new['id']}", roll_no="BSCS-7")


# --- Books and copies ---

def test_add_book_with_its_own_accession_numbers():
    book = client.post("/api/library/admin/books", json={
        "title": "Ilm-ul-Iqtisad", "author": "Iqbal", "isbn": "978-1", "year": 1904, "price": "5.50",
        "total_copies": 2, "first_accession_no": 500}).json()
    assert [c["accession_no"] for c in book["copies"]] == [500, 501]
    assert (book["total_copies"], book["available_copies"], book["price"]) == (2, 2, 5.5)
    assert "501" in post("/books/1/copies", status=400, count=2, first_accession_no=501)["detail"]
    assert post("/books/1/copies", count=1)["copies"][-1]["accession_no"] == 502
    for q in ("978-1", "501", "iqbal"):
        assert get("/books", q=q)["books"][0]["id"] == book["id"], q


def test_edit_book_details_keeps_its_copies():
    book = put("/books/1", title="Dune", author="Frank Herbert", call_number="813.54 HER", year="", price="")
    assert book["call_number"] == "813.54 HER" and book["total_copies"] == 2
    put("/books/1", status=422, title=" ", author="Frank Herbert")


def test_copy_status_changes_the_counts():
    set_status(1, "missing")
    assert counts() == (2, 1)
    set_status(2, "withdrawn")
    assert counts() == (1, 0)
    set_status(1, "available")
    issue(1, 1)
    assert "on loan" in set_status(1, "available", expected=400)["detail"]


def test_new_copies_go_to_waiting_members_first():
    issue(1, 3)
    ask("place_hold", 2, book_id=2)
    assert post("/books/2/copies", count=1)["available_copies"] == 0
    assert get("/members/2")["holds"][0]["status"] == "ready"


# --- Reports and printing ---

def test_reports_and_summary():
    put("/members/1", full_name="=HYPERLINK(1)")
    issue(1, 1)
    make_late(1, days=2)
    issue(2, 3)
    give_back(3)
    names = [r["name"] for r in get("/reports")]
    rows = {name: get(f"/reports/{name}")["total"] for name in names}
    assert rows == {"overdue": 1, "issued": 2, "returned": 1, "fines": 0, "popular": 2, "reminders": 0,
                    "on-loan": 1, "new-arrivals": 3, "register": 3, "not-on-shelf": 0, "members": 3}
    assert get("/reports/overdue")["rows"][0][-2:] == [2, 20]

    sheet = client.get(f"{DESK}/reports/overdue", params={"format": "csv"})
    assert sheet.content.startswith(b"\xef\xbb\xbf") and "'=HYPERLINK(1)" in sheet.text
    assert get("/reports/issued", first_day="2020-01-01", last_day="2020-01-31")["total"] == 0
    get("/reports/issued", status=400, first_day="2020-02-01", last_day="2020-01-31")
    get("/reports/nothing", status=404)

    numbers = get("/summary")
    assert (numbers["titles"], numbers["copies"], numbers["on_loan"], numbers["overdue"]) == (2, 3, 1, 1)


def test_labels_and_cards_are_pdfs():
    put("/members/1", full_name="سارہ علی", roll_no="7")
    client.post("/api/library/admin/books", json={"title": "دیوانِ غالب", "author": "غالب", "total_copies": 30})
    for path, numbers in (("labels", "1-33"), ("labels", " 2, 3 "), ("cards", "M00001, 2-3")):
        res = client.get(f"{DESK}/{path}", params={"numbers": numbers})
        assert res.status_code == 200 and res.content.startswith(b"%PDF"), res.text
    for numbers in ("", "abc", "5-1", "1-999999999", "900"):
        get("/labels", status=400, numbers=numbers)


# --- Stocktaking ---

def test_stocktake_finds_missing_books():
    assert get("/stocktake") == {"running": False}
    post("/stocktake/scan", status=400, accession_no=1)
    issue(1, 3)
    post("/stocktake")
    assert post("/stocktake/scan", accession_no=1)["note"] is None
    post("/stocktake/scan", accession_no=1)  # scanning twice is harmless
    assert "on loan" in post("/stocktake/scan", accession_no=3)["note"]
    give_back(3)

    state = post("/stocktake")  # starting again continues the same count
    assert state["scanned"] == 2
    assert [c["accession_no"] for c in state["not_found_copies"]] == [2]
    assert "1 copies" in post("/stocktake/finish", mark_missing=True)["message"]
    assert statuses() == {1: "available", 2: "missing", 3: "available"} and counts() == (2, 1)

    post("/stocktake")
    assert "available again" in post("/stocktake/scan", accession_no=2)["note"]
    post("/stocktake/finish", mark_missing=False)
    assert counts() == (2, 2)


def test_book_returned_during_the_count_is_not_missing():
    issue(1, 3)
    post("/stocktake")
    give_back(3)
    post("/stocktake/finish", mark_missing=True)
    assert statuses()[3] == "available"


# --- What members can do themselves ---

def test_members_manage_only_their_own_loans_and_holds():
    issue(1, 1)
    issue(1, 3)
    ask("place_hold", 2, book_id=2)
    loan_id = get("/members/1")["loans"][0]["id"]
    hold_id = get("/members/2")["holds"][0]["hold_id"]

    def sign_in(member: int):
        def current_user():
            with SessionLocal() as db:
                return db.get(User, member)
        app.dependency_overrides[get_current_user] = current_user

    sign_in(3)
    assert client.post(f"/api/library/loans/{loan_id}/renew").status_code == 404
    assert client.post(f"/api/library/holds/{hold_id}/cancel").status_code == 404
    assert client.get("/api/library/account").json()["loans"] == []
    sign_in(1)
    assert client.post(f"/api/library/loans/{loan_id}/renew").status_code == 200
    assert client.post(f"/api/library/loans/{loan_id}/return").status_code in (404, 405)
    sign_in(2)
    assert client.post(f"/api/library/holds/{hold_id}/cancel").json()["holds"] == []


def test_assistant_cannot_issue_or_return_books():
    names = [tool["function"]["name"] for tool in CATALOG_TOOLS]
    assert not {"borrow_book", "issue_book", "return_book"} & set(names)
    for name in names:
        assert "Unknown tool" not in ask(name, query="Dune", book_id=1).get("message", ""), name
    for name in ("borrow_book", "issue_book", "return_book"):
        assert "Unknown tool" in ask(name, book_id=1)["message"]
    with SessionLocal() as db:  # nothing the assistant can do lends a book
        assert db.query(Loan).count() == 0


def test_assistant_guides_members_to_the_desk():
    def advice(member: int, book: int) -> str:
        return ask("check_availability", member, book_id=book)["how_to_borrow"]

    assert "library desk" in advice(1, 2) and "M00001" in advice(1, 2)
    issue(1, 3)
    assert "already borrowed" in advice(1, 2)
    assert "can reserve it" in advice(2, 2)
    ask("place_hold", 2, book_id=2)
    give_back(3)
    assert "set aside for the member" in advice(2, 2)
    assert "can reserve it" in advice(3, 2)
    post("/fines", member_id=3, reason="other", amount="50")
    assert "Outstanding fines of Rs 50" in advice(3, 1)


def test_assistant_reports_limits_and_fines():
    post("/fines", member_id=1, reason="other", amount="1250.50")
    account = ask("get_my_account")
    assert (account["books_allowed"], account["total_owed"]) == (3, "Rs 1,250.50")


# --- Upgrading a library that is already in use ---

def test_existing_library_is_upgraded(monkeypatch, tmp_path):
    old = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'old.db').as_posix()}")
    late = datetime.utcnow() - timedelta(days=100)
    soon = datetime.utcnow() + timedelta(days=5)
    with old.begin() as conn:
        for sql in (
            "CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR, email VARCHAR, hashed_password VARCHAR,"
            " google_id VARCHAR, created_at DATETIME, is_admin BOOLEAN NOT NULL)",
            "CREATE TABLE books (id INTEGER PRIMARY KEY, title VARCHAR, author VARCHAR, genre VARCHAR,"
            " total_copies INTEGER, available_copies INTEGER, created_at DATETIME)",
            "CREATE TABLE loans (id INTEGER PRIMARY KEY, book_id INTEGER, user_id INTEGER, borrowed_at DATETIME,"
            " due_date DATETIME, returned_at DATETIME, status VARCHAR)",
            "CREATE TABLE holds (id INTEGER PRIMARY KEY, book_id INTEGER, user_id INTEGER, placed_at DATETIME,"
            " status VARCHAR)",
            "INSERT INTO users VALUES (1, 'a', 'a@x.com', NULL, NULL, NULL, 0), (2, 'b', 'b@x.com', NULL, NULL, NULL, 1)",
            # Book 1: 1 loan + 1 hold + 2 free = 4. Book 2: one of 3 is unaccounted for. Book 3: more loans than copies.
            "INSERT INTO books VALUES (1, 'One', 'A', NULL, 4, 2, NULL), (2, 'Two', 'B', NULL, 3, 2, NULL),"
            " (3, 'Three', 'C', NULL, 0, 0, NULL), (4, 'Four', 'D', NULL, 0, 0, NULL)",
            "INSERT INTO holds VALUES (1, 1, 2, '2024-01-01 00:00:00', 'ready'), (2, 2, 2, '2024-01-01 00:00:00', 'fulfilled')",
        ):
            conn.execute(text(sql))
        conn.execute(text(
            "INSERT INTO loans VALUES (1, 1, 1, :late, :late, NULL, 'borrowed'), (2, 3, 1, :soon, :soon, NULL, 'borrowed'),"
            " (3, 1, 1, :late, :late, :late, 'returned')"), {"late": str(late), "soon": str(soon)})
    monkeypatch.setattr(database, "engine", old)

    with sessionmaker(bind=old, autoflush=False)() as db:
        for _ in range(2):  # a second start must change nothing
            Base.metadata.create_all(bind=old)
            database.upgrade_schema()
            upgrade_library(db)

        by_book = {i: [c.status for c in db.query(Copy).filter(Copy.book_id == i).order_by(Copy.id)] for i in range(1, 5)}
        assert by_book == {1: ["on_loan", "on_hold", "available", "available"],
                           2: ["available", "available", "missing"], 3: ["on_loan"], 4: []}
        assert [(b.total_copies, b.available_copies) for b in db.query(Book).order_by(Book.id)] == [
            (4, 2), (3, 2), (1, 0), (0, 0)]
        assert [c.accession_no for c in db.query(Copy).order_by(Copy.id)] == list(range(1, 9))
        assert db.get(Loan, 1).copy.status == "on_loan" and db.get(Loan, 3).copy_id is None
        assert db.get(Hold, 1).ready_at is not None and db.get(Hold, 1).copy.status == "on_hold"
        assert db.get(User, 1).is_blocked is False
        # Nobody owes anything for the time before late fees existed
        from app.library.circulation import balance, is_overdue
        assert is_overdue(db.get(Loan, 1)) and balance(db, db.get(User, 1)) == 0
        assert db.query(MemberCategory).count() == 1 and db.query(Fine).count() == 0
    assert "ix_users_roll_no" in {index["name"] for index in inspect(old).get_indexes("users")}
    old.dispose()
