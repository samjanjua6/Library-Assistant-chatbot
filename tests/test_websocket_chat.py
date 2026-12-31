from __future__ import annotations

import os
# Must be set before any app import
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

from types import SimpleNamespace

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import QueuePool

from app.chat import router, service
from app.chat.model import ChatMessage, ChatSession
from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.security import token_for
from app.main import app
from app.users.model import User


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def fake_ai(monkeypatch):
    """Stand in for the AI provider, so a real reply can be told apart from an error message."""
    def answer(text):
        part = SimpleNamespace(content=text, tool_calls=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=part, delta=part)])

    requests = []

    async def create(stream=False, **options):
        requests.append(options)
        if not stream:
            return answer("Greeting")

        async def chunks():
            yield answer("Hi ")
            yield answer("there!")
        return chunks()

    completions = SimpleNamespace(create=create)
    monkeypatch.setattr(settings, "GROQ_API_KEY", "test-key")
    monkeypatch.setattr(service, "_client", lambda: SimpleNamespace(chat=SimpleNamespace(completions=completions)))
    return requests


def _ask(ws, text: str) -> str:
    """Send a message and return the reply without the control frames."""
    ws.send_text(text)
    reply = ""
    while (frame := ws.receive_text()) != "[DONE]":
        if not frame.startswith(("[SESSION_ID:", "[STATUS:", "[METRICS:", "[CHUNKS:")):
            reply += frame
    return reply


def _get_token(client: TestClient, username="wsuser") -> str:
    """Sign up and log in, returning the JWT."""
    client.post(
        "/signup",
        json={"username": username, "email": f"{username}@example.com", "password": "password123"},
    )
    res = client.post(
        "/login",
        json={"username_or_email": username, "password": "password123"},
    )
    return res.json()["access_token"]


@pytest.mark.parametrize("query", ["", "?token=this.is.not.a.valid.jwt"])
def test_refused_login_tells_the_browser_why(query):
    """The page only returns to the login screen when it receives code 1008."""
    with TestClient(app).websocket_connect(f"/ws/chat{query}") as ws:
        with pytest.raises(WebSocketDisconnect) as refused:
            ws.receive_text()
    assert refused.value.code == 1008


def test_open_chat_ends_when_the_login_is_revoked(fake_ai):
    client = TestClient(app)
    with client.websocket_connect(f"/ws/chat?token={_get_token(client)}") as ws:
        ws.receive_text(), ws.receive_text()
        with SessionLocal() as db:
            db.query(User).one().token_version += 1
            db.commit()
        ws.send_text("hello")
        with pytest.raises(WebSocketDisconnect) as refused:
            ws.receive_text()
    assert refused.value.code == 1008


def test_chat_replies_to_each_message(fake_ai):
    """An authenticated user can connect and exchange messages."""
    client = TestClient(app)
    token = _get_token(client)

    with client.websocket_connect(f"/ws/chat?token={token}") as ws:
        assert "wsuser" in ws.receive_text()  # welcome message includes the username
        assert ws.receive_text() == "[DONE]"

        assert _ask(ws, "hello") == "Hi there!"
        assert _ask(ws, "hello again") == "Hi there!"


def test_chat_without_api_key_explains_and_stays_connected(monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")
    client = TestClient(app)
    token = _get_token(client)

    with client.websocket_connect(f"/ws/chat?token={token}") as ws:
        ws.receive_text()  # welcome
        ws.receive_text()  # [DONE]

        assert "not available yet" in _ask(ws, "hello")
        assert "not available yet" in _ask(ws, "are you there?")

def test_every_request_names_the_model_and_turns_thinking_off(fake_ai):
    client = TestClient(app)
    with client.websocket_connect(f"/ws/chat?token={_get_token(client)}") as ws:
        ws.receive_text(), ws.receive_text()
        _ask(ws, "hello")

    assert len(fake_ai) == 2  # the chat's title and the reply
    for options in fake_ai:
        assert options["model"] == settings.AI_MODEL
        assert options["reasoning_effort"] == "none"


def test_open_chats_do_not_hold_database_connections(monkeypatch, tmp_path):
    """The pool is small: when every open chat kept a connection, 15 of them stopped the whole site."""
    pooled = create_engine(f"sqlite:///{tmp_path / 'chat.db'}", poolclass=QueuePool, pool_size=1, max_overflow=0,
                           pool_timeout=1, connect_args={"check_same_thread": False})
    Base.metadata.create_all(pooled)
    sessions = sessionmaker(bind=pooled, autoflush=False)
    with sessions() as db:
        user = User(username="reader", email="reader@example.com")
        db.add(user)
        db.commit()
        token = token_for(user)
    in_use_while_replying = []

    async def title(_):
        return "Title"

    async def reply(*_, **__):
        in_use_while_replying.append(pooled.pool.checkedout())
        yield "Hi"

    monkeypatch.setattr(router, "SessionLocal", sessions)
    monkeypatch.setattr(router, "generate_chat_title", title)
    monkeypatch.setattr(router, "stream_reply", reply)

    client = TestClient(app)
    with client.websocket_connect(f"/ws/chat?token={token}") as first, \
            client.websocket_connect(f"/ws/chat?token={token}") as second:
        for ws in (first, second):
            ws.receive_text(), ws.receive_text()
        assert pooled.pool.checkedout() == 0
        assert _ask(first, "hello") == _ask(second, "hello") == "Hi"
    assert in_use_while_replying == [0, 0]
    pooled.dispose()


def test_chat_deleted_in_another_tab_continues_as_a_new_chat(fake_ai):
    client = TestClient(app)
    token = _get_token(client)
    headers = {"Authorization": f"Bearer {token}"}
    chat_id = client.post("/api/chat/sessions", headers=headers).json()["id"]

    with client.websocket_connect(f"/ws/chat?token={token}&session_id={chat_id}") as ws:
        ws.receive_text(), ws.receive_text()
        assert client.delete(f"/api/chat/sessions/{chat_id}", headers=headers).json()["success"]
        assert _ask(ws, "hello") == "Hi there!"

    with SessionLocal() as db:
        chat = db.query(ChatSession).one()
        assert [m.content for m in db.query(ChatMessage).filter_by(session_id=chat.id)] == ["hello", "Hi there!"]


def test_reply_is_stored_before_it_is_reported_as_complete(fake_ai):
    client = TestClient(app)
    with client.websocket_connect(f"/ws/chat?token={_get_token(client)}") as ws:
        ws.receive_text(), ws.receive_text()
        _ask(ws, "hello")
        with SessionLocal() as db:
            assert db.query(ChatMessage).filter_by(role="model").one().content == "Hi there!"
