"""What members and visitors can do on the pages: search, reserve, and nothing that belongs to librarians."""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import pytest
from fastapi.testclient import TestClient

from app.chat import service
from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.security import token_for
from app.library.circulation import upgrade_library
from app.library.model import Book, Hold
from app.main import app
from app.users.model import User

client = TestClient(app)
BOOKS = "/api/library/books"


@pytest.fixture(autouse=True)
def library():
    """Dune (1 copy) and Emma (2 copies), two members and a librarian."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.add_all([
            User(username="sara", email="sara@example.com"), User(username="omar", email="omar@example.com"),
            User(username="boss", email="boss@example.com", is_admin=True),
            Book(title="Dune", author="Frank Herbert", total_copies=1, available_copies=1),
            Book(title="Emma", author="Jane Austen", total_copies=2, available_copies=2),
        ])
        db.commit()
        upgrade_library(db)
    yield
    Base.metadata.drop_all(bind=engine)


def as_user(name: str) -> dict:
    with SessionLocal() as db:
        return {"Authorization": f"Bearer {token_for(db.query(User).filter_by(username=name).one())}"}


def search(name: str = "sara", **params) -> dict:
    res = client.get(BOOKS, headers=as_user(name), params=params)
    assert res.status_code == 200, res.text
    return res.json()


def number_of(title: str) -> int:
    return next(book["id"] for book in search()["books"] if book["title"] == title)


def issue_dune_to(name: str) -> None:
    with SessionLocal() as db:
        member = db.query(User).filter_by(username=name).one().id
        dune = db.query(Book).filter_by(title="Dune").one().copies[0].accession_no
    res = client.post("/api/library/desk/issue", headers=as_user("boss"), json={"member_id": member, "accession_no": dune})
    assert res.status_code == 200, res.text


def test_search_needs_a_sign_in_but_the_library_name_does_not():
    assert client.get(BOOKS).status_code == 401
    assert client.get("/api/library/site").json() == {
        "library": settings.LIBRARY_NAME, "google_sign_in": bool(settings.GOOGLE_CLIENT_ID)}


def test_search_finds_books_and_offers_the_closest():
    assert [book["title"] for book in search()["books"]] == ["Dune", "Emma"]
    assert [book["title"] for book in search(q="herbert dune")["books"]] == ["Dune"]
    close = search(q="dune austen")
    assert close["closest"] and close["total"] == 2
    assert search(q="zebra")["total"] == 0
    assert [book["title"] for book in search(skip=1, limit=1)["books"]] == ["Emma"]


def test_member_can_reserve_a_book_that_is_out():
    issue_dune_to("omar")
    dune = number_of("Dune")
    assert {b["title"]: b["mine"] for b in search("omar")["books"]} == {"Dune": "borrowed", "Emma": None}
    assert {b["title"]: b["mine"] for b in search("sara")["books"]} == {"Dune": None, "Emma": None}

    res = client.post(f"{BOOKS}/{dune}/reserve", headers=as_user("sara"))
    assert res.status_code == 200 and "Dune" in res.json()["message"]
    assert {b["title"]: b["mine"] for b in search("sara")["books"]} == {"Dune": "active", "Emma": None}
    assert client.post(f"{BOOKS}/{dune}/reserve", headers=as_user("sara")).status_code == 400  # only once


def test_books_on_the_shelf_cannot_be_reserved():
    res = client.post(f"{BOOKS}/{number_of('Emma')}/reserve", headers=as_user("sara"))
    assert res.status_code == 400 and "desk" in res.json()["detail"]
    with SessionLocal() as db:
        assert db.query(Hold).count() == 0


def test_blocked_members_cannot_reserve():
    issue_dune_to("omar")
    with SessionLocal() as db:
        db.query(User).filter_by(username="sara").one().expires_on = (datetime.utcnow() - timedelta(days=2)).date()
        db.commit()
    assert client.post(f"{BOOKS}/{number_of('Dune')}/reserve", headers=as_user("sara")).status_code == 400


def test_librarians_cannot_lock_themselves_out():
    headers = as_user("boss")
    people = {user["username"]: user["id"] for user in client.get("/api/admin/users", headers=headers).json()}
    assert client.put(f"/api/admin/users/{people['boss']}/role", headers=headers).status_code == 400
    assert client.put(f"/api/admin/users/{people['sara']}/role", headers=headers).json()["is_admin"]
    assert client.get("/api/library/desk/summary", headers=headers).status_code == 200


def test_every_page_can_be_opened_directly():
    for page in ("/", "/login", "/books", "/chat", "/dashboard", "/desk", "/admin"):
        assert "text/html" in client.get(page).headers["content-type"]


@pytest.fixture
def broken_ai(monkeypatch):
    async def fails(*_, **__):
        raise RuntimeError("secret detail: key sk-123")

    async def harmless(_):
        return False

    monkeypatch.setattr(settings, "GROQ_API_KEY", "test-key")
    monkeypatch.setattr(service, "is_harmful_input", harmless)
    monkeypatch.setattr(service, "call_with_retry", fails)


def test_technical_errors_are_not_shown_to_people(broken_ai):
    async def reply():
        return "".join([part async for part in service.stream_reply([], "hello", 1)])
    assert asyncio.run(reply()) == service.TROUBLE


@pytest.mark.parametrize("developer", [False, True])
def test_search_scores_are_only_sent_in_developer_mode(monkeypatch, developer):
    from types import SimpleNamespace as Part
    rounds = []

    async def create(*_, **__):
        rounds.append(1)
        call = Part(index=0, id="1", function=Part(name="call_policy_agent", arguments='{"query": "fees"}'))
        delta = Part(content=None, tool_calls=[call]) if len(rounds) == 1 else Part(content="Rs 10.", tool_calls=None)

        async def stream():
            yield Part(choices=[Part(delta=delta)])
        return stream()

    async def harmless(_):
        return False

    async def policy(*_):
        return "Rs 10 a day", [{"source": "faq.txt", "section": "Fees", "text": "PASSAGE"}]

    async def scores(*_):
        return {"precision": 1.0}

    monkeypatch.setattr(settings, "GROQ_API_KEY", "test-key")
    monkeypatch.setattr(settings, "DEVELOPER_MODE", developer)
    monkeypatch.setattr(service, "is_harmful_input", harmless)
    monkeypatch.setattr(service, "_client", lambda: Part(chat=Part(completions=Part(create=create))))
    monkeypatch.setattr(service, "call_with_retry", lambda function, **options: function(**options))
    monkeypatch.setattr(service, "run_policy_agent", policy)
    monkeypatch.setattr(service, "evaluate_retrieval", scores)

    async def reply():
        return "".join([part async for part in service.stream_reply([], "What are the fees?", 1)])
    text = asyncio.run(reply())
    assert "Rs 10." in text and "faq.txt" in text and "Agent" not in text
    assert ("[METRICS:" in text) == ("PASSAGE" in text) == developer
