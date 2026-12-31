"""Who an account belongs to: login tokens, Google sign-in and emails in different capitals."""
from __future__ import annotations

import os
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import pytest
from fastapi.testclient import TestClient
from jose import jwt

from app.auth import google
from app.core import security
from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.users.model import User

client = TestClient(app)


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


def _signup(username, email, password="password123"):
    return client.post("/signup", json={"username": username, "email": email, "password": password})


def _login(identifier, password="password123"):
    return client.post("/login", json={"username_or_email": identifier, "password": password})


def _me(token):
    return client.get("/users/me", headers={"Authorization": f"Bearer {token}"})


def _google_sign_in(monkeypatch, email, verified="true"):
    class Answer:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    profile = {"sub": "google-1", "email": email, "name": "Real Owner", "email_verified": verified}
    monkeypatch.setattr(google.httpx, "post", lambda *_, **__: Answer({"id_token": "x"}))
    monkeypatch.setattr(google.httpx, "get", lambda *_, **__: Answer(profile))
    return client.get("/auth/google/callback?code=abc", follow_redirects=False)


# ── Signing key ───────────────────────────────────────────────────────────────

@pytest.fixture
def key_file(monkeypatch, tmp_path):
    path = tmp_path / "data" / "secret_key"
    monkeypatch.setattr(security, "KEY_FILE", path)
    security.signing_key.cache_clear()
    yield path
    security.signing_key.cache_clear()


@pytest.mark.parametrize("published", ["", *security.PUBLISHED_KEYS])
def test_tokens_signed_with_a_published_key_are_refused(monkeypatch, key_file, published):
    monkeypatch.setattr(settings, "SECRET_KEY", published)
    _signup("alice", "alice@example.com")

    for key in ["", *security.PUBLISHED_KEYS]:
        assert _me(jwt.encode({"sub": "1", "ver": 0}, key, algorithm="HS256")).status_code == 401
    assert _me(_login("alice").json()["access_token"]).status_code == 200


def test_random_key_survives_a_restart(monkeypatch, key_file):
    monkeypatch.setattr(settings, "SECRET_KEY", "")
    before = security.signing_key()
    security.signing_key.cache_clear()
    assert security.signing_key() == before == key_file.read_text()


def test_own_key_is_used(monkeypatch, key_file):
    monkeypatch.setattr(settings, "SECRET_KEY", "my-own-key")
    assert security.signing_key() == "my-own-key"
    assert not key_file.exists()


# ── Google sign-in ────────────────────────────────────────────────────────────

def test_google_sign_in_locks_out_whoever_registered_the_email_first(monkeypatch):
    _signup("attacker", "victim@example.com", "attackers-password")
    stolen = _login("attacker", "attackers-password").json()["access_token"]
    assert _me(stolen).status_code == 200

    link = _google_sign_in(monkeypatch, "Victim@example.com").headers["location"]
    owner = parse_qs(urlparse(link).query)["token"][0]

    assert _me(owner).json()["email"] == "victim@example.com"
    assert _me(stolen).status_code == 401
    refused = _login("victim@example.com", "attackers-password")
    assert refused.status_code == 401
    assert "Google" in refused.json()["detail"]


def test_signing_in_with_google_again_keeps_other_devices_signed_in(monkeypatch):
    links = [_google_sign_in(monkeypatch, "owner@example.com").headers["location"] for _ in range(2)]
    for link in links:
        assert _me(parse_qs(urlparse(link).query)["token"][0]).status_code == 200


def test_unverified_google_email_is_refused(monkeypatch):
    _signup("alice", "alice@example.com")
    assert _google_sign_in(monkeypatch, "alice@example.com", verified="false").headers["location"] == "/login?google=failed"
    assert _login("alice").status_code == 200


def test_cancelling_at_google_leads_back_to_the_sign_in_page():
    answer = client.get("/auth/google/callback?error=access_denied", follow_redirects=False)
    assert answer.headers["location"] == "/login?google=failed"


# ── Emails in different capitals ──────────────────────────────────────────────

def test_capitals_in_an_email_do_not_matter():
    assert _signup("bob", "Bob@Example.com").json()["email"] == "bob@example.com"
    assert _login("Bob@Example.com").status_code == 200
    assert _login("bob@example.com").status_code == 200
    assert _signup("bob2", "BOB@example.com").status_code == 400


def test_accounts_from_before_emails_were_lowercased_still_work():
    with SessionLocal() as db:
        db.add(User(username="old", email="Old@Example.com", hashed_password=security.hash_password("password123")))
        db.add(User(username="new", email="old@example.com", hashed_password=security.hash_password("password456")))
        db.commit()
    assert _login("old@example.com", "password123").json()["user"]["username"] == "old"
    assert _login("old@example.com", "password456").json()["user"]["username"] == "new"
    assert _login("old@example.com", "wrong-password").status_code == 401
