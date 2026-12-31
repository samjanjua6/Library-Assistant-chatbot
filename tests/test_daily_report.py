"""The daily report: the PDF and the email that carries it."""
from __future__ import annotations

import io
import os
from datetime import datetime, timedelta
from email import message_from_string
from email.header import decode_header, make_header

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import pytest
from pypdf import PdfReader

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.library.model import Book, Loan
from app.users.model import User
from app.worker import tasks


@pytest.fixture
def stats():
    """Yesterday Sara borrowed a book with a long title. Omar's book is three days late."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    midnight = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    with SessionLocal() as db:
        sara = User(username="sara", email="sara@example.com", full_name="Sara & Ali")
        omar = User(username="omar", email="omar@example.com", full_name="عمر خان")
        long_book = Book(title="A <Very> Long Title " + "that goes on " * 8, author="A", total_copies=1, available_copies=0)
        dune = Book(title="Dune", author="B", total_copies=1, available_copies=0)
        db.add_all([
            Loan(user=sara, book=long_book, borrowed_at=midnight - timedelta(hours=5), due_date=midnight + timedelta(days=13), status="borrowed"),
            Loan(user=omar, book=dune, borrowed_at=midnight - timedelta(days=20), due_date=midnight - timedelta(days=3), status="borrowed"),
        ])
        db.commit()
    yield tasks._fetch_stats()
    Base.metadata.drop_all(bind=engine)


def test_pdf_names_the_library_the_books_and_the_members(stats):
    pdf = PdfReader(io.BytesIO(tasks._build_pdf(stats)))
    text = " ".join(" ".join(page.extract_text() for page in pdf.pages).split())
    assert settings.LIBRARY_NAME in text and settings.LIBRARY_NAME in pdf.metadata.title
    assert "Sara & Ali (M00001)" in text and "A <Very> Long Title" in text
    assert "M00002" in text and "omar" not in text and "3 days" in text  # Umar's name is in Urdu
    assert "User ID" not in text and "\u25a0" not in text


def test_pdf_of_a_quiet_day():
    empty = {"date": "December 29, 2026", "new_borrows": [], "returns": [], "overdue": []}
    text = PdfReader(io.BytesIO(tasks._build_pdf(empty))).pages[0].extract_text()
    assert "No books were issued" in text and "No books are overdue" in text


def test_email_has_the_numbers_and_the_pdf(stats, monkeypatch):
    sent = []

    class Server:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def starttls(self): pass
        def login(self, *_): pass
        def sendmail(self, sender, to, text): sent.append((to, message_from_string(text)))

    monkeypatch.setattr(tasks.smtplib, "SMTP", Server)
    monkeypatch.setattr(settings, "SMTP_USER", "library@example.com")
    monkeypatch.setattr(settings, "SMTP_FROM", "library@example.com")
    monkeypatch.setattr(settings, "REPORT_EMAIL_TO", "boss@example.com")
    tasks._send_email(b"%PDF", stats)

    [(to, message)] = sent
    text, pdf = message.get_payload()
    body = text.get_payload(decode=True).decode()
    assert to == "boss@example.com"
    assert str(make_header(decode_header(message["Subject"]))) == f"{settings.LIBRARY_NAME} daily report: {stats['date']}"
    assert message["From"] == f"{settings.LIBRARY_NAME} <library@example.com>"
    assert "- 1 book issued\n- 0 books returned\n- 1 book overdue now" in body
    assert pdf.get_filename().endswith(".pdf") and "," not in pdf.get_filename()
