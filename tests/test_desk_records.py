"""Member photos, who has a copy, the history of a copy, settled fines and new arrivals."""
from __future__ import annotations

import io
import os
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.database import Base, SessionLocal, engine
from app.core.deps import get_current_admin_user, get_current_user
from app.library import photos
from app.library.circulation import upgrade_library
from app.library.model import Book, Copy, Hold, MemberPhoto
from app.main import app
from app.users.model import User

client = TestClient(app)
DESK = "/api/library/desk"
CAMERA_MODEL = 272
ORIENTATION = 274


@pytest.fixture(autouse=True)
def library():
    """Members 1 and 2, and Dune with copies 1 and 2, which the library has had for a year."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.add_all(User(username=f"user{i}", email=f"user{i}@example.com") for i in (1, 2))
        db.add(Book(title="Dune", author="Frank Herbert", total_copies=2, available_copies=2,
                    created_at=datetime.utcnow() - timedelta(days=365)))
        db.commit()
        upgrade_library(db)
    app.dependency_overrides[get_current_admin_user] = lambda: None
    yield
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def ok(res):
    assert res.status_code == 200, res.text
    return res.json()


def get(path: str):
    return ok(client.get(f"{DESK}{path}"))


def post(path: str, **body):
    return ok(client.post(f"{DESK}{path}", json=body))


def picture(color="red", size=(600, 800), kind="JPEG", mode="RGB", **options) -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, kind, **options)
    return out.getvalue()


def upload(data: bytes, member: int = 1):
    return client.put(f"{DESK}/members/{member}/photo", files={"photo": ("photo.jpg", data, "image/jpeg")})


def saved_photo(member: int = 1) -> Image.Image:
    res = client.get(f"{DESK}/members/{member}/photo")
    assert res.status_code == 200 and res.headers["content-type"] == "image/jpeg"
    return Image.open(io.BytesIO(res.content))


# --- Photos ---

def test_photo_can_be_added_replaced_and_removed():
    assert get("/members/1")["photo"] is None
    first = ok(upload(picture("red")))["photo"]
    assert saved_photo().size == photos.PHOTO_SIZE
    assert ok(upload(picture("blue")))["photo"] != first  # tells the page to load it again
    red, _, blue = saved_photo().getpixel((150, 200))
    assert blue > 200 > 50 > red

    assert ok(client.delete(f"{DESK}/members/1/photo"))["photo"] is None
    assert client.get(f"{DESK}/members/1/photo").status_code == 404


@pytest.mark.parametrize("kind", ["PNG", "WEBP"])
def test_other_pictures_become_jpegs_on_white(kind):
    ok(upload(picture((0, 0, 0, 0), kind=kind, mode="RGBA")))
    assert min(saved_photo().getpixel((150, 200))) > 250


def test_photo_is_turned_upright_and_loses_its_camera_details():
    sideways = Image.new("RGB", (800, 600), "red")
    sideways.paste("blue", (0, 0, 400, 600))  # the left half, which is the top once upright
    exif = Image.Exif()
    exif[CAMERA_MODEL] = "Secret phone"
    exif[ORIENTATION] = 6
    out = io.BytesIO()
    sideways.save(out, "JPEG", exif=exif)

    ok(upload(out.getvalue()))
    photo = saved_photo()
    assert not photo.getexif()
    assert photo.getpixel((150, 20))[2] > 200  # blue at the top
    assert photo.getpixel((150, 380))[0] > 200  # red at the bottom


@pytest.mark.parametrize("data", [b"", b"not a picture", b"<svg onload='alert(1)'/>", picture()[:400], picture(kind="GIF")])
def test_files_that_are_not_photos_are_refused(data):
    ok(upload(picture("red")))
    assert upload(data).status_code == 400
    assert saved_photo().getpixel((150, 200))[0] > 200  # the old photo is still there


def test_huge_photos_are_refused(monkeypatch):
    monkeypatch.setattr(photos, "MAX_PIXELS", 1000)
    assert "too many pixels" in upload(picture()).json()["detail"]
    monkeypatch.setattr(photos, "MAX_PHOTO_BYTES", 100)
    assert "too large" in upload(picture()).json()["detail"]


def test_photo_needs_a_member():
    assert upload(picture(), member=99).status_code == 404
    with SessionLocal() as db:
        assert db.query(MemberPhoto).count() == 0


def test_only_librarians_see_photos_and_histories():
    ok(upload(picture()))
    del app.dependency_overrides[get_current_admin_user]
    with SessionLocal() as db:
        app.dependency_overrides[get_current_user] = lambda: db.get(User, 1)  # an ordinary member
        for method, path in [("get", "/members/1/photo"), ("delete", "/members/1/photo"), ("get", "/copies/1/history")]:
            assert getattr(client, method)(f"{DESK}{path}").status_code == 403
        assert upload(picture()).status_code == 403


def test_photo_is_printed_on_the_card():
    def pictures_on_card() -> int:
        res = client.get(f"{DESK}/cards", params={"numbers": "1-2"})
        assert res.status_code == 200 and res.content.startswith(b"%PDF")
        return res.content.count(b"/Subtype /Image")

    assert pictures_on_card() == 0
    ok(upload(picture()))
    assert pictures_on_card() == 1


# --- Copies ---

def holders() -> dict[int, str | None]:
    return {c["accession_no"]: c["holder"] and c["holder"]["name"] for c in get("/books/1")["copies"]}


def test_book_shows_who_has_each_copy():
    assert holders() == {1: None, 2: None}
    due = post("/issue", member_id=1, accession_no=2)["member"]["loans"][0]["due_date"]
    assert holders() == {1: None, 2: "user1"}
    holder = get("/books/1")["copies"][1]["holder"]
    assert holder["member_id"] == 1 and holder["member_no"] == "M00001" and holder["until"][:10] == due[:10]

    post("/return", accession_no=2)
    assert holders() == {1: None, 2: None}


def test_reserved_copy_shows_who_it_is_kept_for():
    with SessionLocal() as db:
        copy = db.query(Copy).filter(Copy.accession_no == 1).one()
        copy.status = Copy.ON_HOLD
        db.add(Hold(book_id=1, user_id=2, copy_id=copy.id, status="ready", ready_at=datetime.utcnow()))
        db.commit()
    assert holders() == {1: "user2", 2: None}


def test_copy_history_lists_every_borrower_of_that_copy():
    post("/issue", member_id=1, accession_no=1)
    post("/return", accession_no=1)
    post("/issue", member_id=1, accession_no=2)  # the other copy is not part of this history
    post("/issue", member_id=2, accession_no=1)

    history = get("/copies/1/history")
    assert history["title"] == "Dune"
    assert [(loan["name"], loan["status"], bool(loan["returned_at"])) for loan in history["loans"]] == [
        ("user2", "borrowed", False), ("user1", "returned", True)]
    assert client.get(f"{DESK}/copies/99/history").status_code in (400, 404)


# --- Fines ---

def test_member_page_keeps_paid_and_waived_fines():
    for amount in (100, 200, 300):
        account = post("/fines", member_id=1, reason="damage", amount=amount)["member"]
    by_amount = {fine["amount"]: fine["id"] for fine in account["fines"]}
    post(f"/fines/{by_amount[100]}/settle", settled_as="paid")
    post(f"/fines/{by_amount[200]}/settle", settled_as="waived")

    account = get("/members/1")
    assert [fine["amount"] for fine in account["fines"]] == [300]
    assert [(fine["amount"], fine["settled_as"]) for fine in account["settled_fines"]] == [(200, "waived"), (100, "paid")]
    assert all(fine["settled_at"] for fine in account["settled_fines"])
    assert get("/members/2")["settled_fines"] == []


# --- New arrivals ---

def test_new_arrivals_leaves_out_books_from_before_the_upgrade():
    assert get("/reports/new-arrivals")["total"] == 0
    post("/books/1/copies", count=1)
    rows = get("/reports/new-arrivals")["rows"]
    assert [(row[1], row[2]) for row in rows] == [(3, "Dune")]
