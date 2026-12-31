"""A phone that sends barcodes to the librarian desk."""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import threading

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.database import Base, SessionLocal, engine
from app.core.security import token_for
from app.library import scanner
from app.main import app
from app.users.model import User


@pytest.fixture(autouse=True)
def client(monkeypatch):
    """Users 1 and 2 are librarians, user 3 is a member. One event loop for all requests, as on the real server."""
    monkeypatch.setattr(scanner, "ANSWER_SECONDS", 1)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.add_all(User(username=f"user{i}", email=f"user{i}@example.com", is_admin=i < 3) for i in (1, 2, 3))
        db.commit()
    with TestClient(app) as client:
        yield client
    assert not scanner._desks  # every tab was forgotten when it closed
    Base.metadata.drop_all(bind=engine)


def token(user: int) -> str:
    with SessionLocal() as db:
        return token_for(db.get(User, user))


def change(user: int, **values):
    with SessionLocal() as db:
        for name, value in values.items():
            setattr(db.get(User, user), name, value)
        db.commit()


def connect(client, user=1, status=200, **body):
    res = client.post("/api/library/desk/scanner", json={"site": "https://library.example", **body},
                      headers={"Authorization": f"Bearer {token(user)}"})
    assert res.status_code == status, res.text
    return res.json()


def desk(client, key, user=1):
    return client.websocket_connect(f"/ws/scanner?token={token(user)}&key={key}")


def scan(client, key, content, scan_id="a"):
    return client.post(f"/api/library/scan/{key}", json={"content": content, "scanId": scan_id, "format": "CODE_128", "raw": "31"})


def scan_received(client, tab, key, content, scan_id="a"):
    """Scan while the tab answers. Gives what the tab got and what the phone was told."""
    answers = []
    phone = threading.Thread(target=lambda: answers.append(scan(client, key, content, scan_id)))
    phone.start()
    got = tab.receive_json()
    tab.send_json({"got": got["id"]})
    phone.join(5)
    return got["text"], answers[0].status_code


def test_a_barcode_reaches_the_desk(client):
    key = connect(client)["key"]
    with desk(client, key) as tab:
        assert scan_received(client, tab, key, " 12 ") == ("12", 204)
        # The phone missed the answer and sends the same scan again: it must not be typed twice
        assert scan(client, key, "12").status_code == 204
        assert scan_received(client, tab, key, "M00001", "b") == ("M00001", 204)
        assert client.get(f"/api/library/scan/{key}").json() == {"desk_open": True}
        assert tab.receive_json() == {"phone": True}


def test_the_phone_is_told_when_nobody_received_the_barcode(client):
    key = connect(client)["key"]
    res = scan(client, key, "12")
    assert res.status_code == 409 and "Open the librarian desk" in res.text
    assert client.get(f"/api/library/scan/{key}").json() == {"desk_open": False}
    with desk(client, key) as tab:
        assert scan(client, key, "12").status_code == 409  # the tab never answers
        assert scan(client, key, "  ", "c").status_code == 204  # a code without text is passed over


def test_only_the_tab_used_last_gets_the_barcode(client):
    key = connect(client)["key"]
    with desk(client, key) as first, desk(client, key) as second:
        assert scan_received(client, second, key, "1", "a") == ("1", 204)
        first.send_json({"here": True})
        first.send_json({"here": True})
        client.get(f"/api/library/scan/{key}")
        assert first.receive_json() == second.receive_json() == {"phone": True}
        assert scan_received(client, first, key, "2", "b") == ("2", 204)


def test_phones_only_reach_their_own_desk(client):
    mine, other = connect(client, 1)["key"], connect(client, 2)["key"]
    with desk(client, mine):
        assert scan(client, other, "12").status_code == 409


@pytest.mark.parametrize("user, code", [(2, 4403), (3, 4401)])
def test_nobody_else_can_listen(client, user, code):
    key = connect(client)["key"]
    with desk(client, key, user) as tab, pytest.raises(WebSocketDisconnect) as closed:
        tab.receive_json()
    assert closed.value.code == code


def test_a_key_stops_working(client, monkeypatch):
    key = connect(client)["key"]
    user, expires, name, signature = key.split("-")
    for wrong in ("x", "1-2-3-4", f"2-{expires}-{name}-{signature}", f"{user}-ffffffffff-{name}-{signature}", f"1-{expires}-{name}-é"):
        assert scan(client, wrong, "12").status_code == 403
        assert client.get(f"/api/library/scan/{wrong}").status_code == 403
    assert client.get("/users/me", headers={"Authorization": f"Bearer {key}"}).status_code == 401  # not a sign-in

    now = scanner.time.time()
    monkeypatch.setattr(scanner.time, "time", lambda: now + 31 * 86400)
    assert scan(client, key, "12").status_code == 403
    monkeypatch.undo()
    change(1, is_admin=False)
    assert scan(client, key, "12").status_code == 403
    change(1, is_admin=True, token_version=5)
    assert scan(client, key, "12").status_code == 403


def test_the_code_on_the_screen(client, monkeypatch):
    first = connect(client)
    assert first["link"] == f"https://library.example/scanner?lang=en#{first['key']}" and first["reachable"]
    assert first["qr"].startswith("M0 0h1v1h-1z") and first["size"] > 20
    assert connect(client, key=first["key"], urdu=True)["key"] == first["key"]  # the phone stays connected
    assert connect(client, 2, key=first["key"])["key"] != first["key"]

    # On the library's own computer the phone needs its address in the network
    monkeypatch.setattr(scanner, "_own_address", lambda: "192.168.1.5")
    monkeypatch.setattr(scanner, "_answers", lambda address, port: (address, port) == ("192.168.1.5", 8010))
    local = connect(client, site="http://localhost:8010")
    assert local["address"] == "http://192.168.1.5:8010" and local["reachable"]
    assert not connect(client, site="http://127.0.0.1:9000")["reachable"]
    for site in ("javascript:alert(1)", "http://", "http://a:b"):
        connect(client, status=422, site=site)


def test_members_cannot_connect_a_phone(client):
    connect(client, 3, status=403)
    assert client.get("/scanner").status_code == 200
