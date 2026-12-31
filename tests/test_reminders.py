"""Reminder emails: due soon, overdue and ready to collect. No real emails are sent."""
import asyncio
import os
import smtplib
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.deps import get_current_admin_user
from app.library import circulation, reminders
from app.library.model import Book, Copy, Hold, Loan, Reminder
from app.main import app
from app.users.model import User
from app.worker import tasks
from app.worker.worker import WorkerSettings


class MailServer:
    """Stands in for smtplib.SMTP and keeps what it is given."""
    sent, errors, logins = [], {}, 0

    def __init__(self, host, port, timeout):
        assert timeout

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def starttls(self, context):
        assert context.check_hostname

    def login(self, user, password):
        MailServer.logins += 1

    def send_message(self, message, from_addr, to_addrs):
        error = self.errors.get(to_addrs[0])
        if error:
            raise error
        assert message["To"] == to_addrs[0]
        self.sent.append(message)


@pytest.fixture(autouse=True)
def library(monkeypatch):
    """Members 1-5 and two books: Dune with copies 1 and 2, Emma with copy 3."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.add_all(User(username=f"user{i}", email=f"user{i}@example.com") for i in range(1, 6))
        db.flush()
        for title, copies in (("Dune", 2), ("Emma", 1)):
            db.add(Book(title=title, author="Someone", total_copies=copies, available_copies=copies))
            db.flush()
        circulation.upgrade_library(db)
    MailServer.sent, MailServer.errors, MailServer.logins = [], {}, 0
    monkeypatch.setattr(smtplib, "SMTP", MailServer)
    monkeypatch.setattr(settings, "SMTP_USER", "library@example.com")
    monkeypatch.setattr(settings, "SITE_URL", "https://library.example/")
    yield
    Base.metadata.drop_all(bind=engine)


def borrow(member: int, book: int, due_in: int) -> None:
    with SessionLocal() as db:
        loan = circulation.issue(db, db.get(User, member), circulation.first_available_copy(db, book).accession_no)
        loan.due_date = datetime.utcnow() + timedelta(days=due_in)
        db.commit()


def later(days: int) -> None:
    """Let some days go by: everything that has a date moves into the past."""
    back = timedelta(days=days)
    with SessionLocal() as db:
        for loan in db.query(Loan):
            loan.due_date -= back
        for reminder in db.query(Reminder):
            reminder.sent_at -= back
            reminder.due_on = reminder.due_on and reminder.due_on - back
        for hold in db.query(Hold).filter(Hold.ready_at.is_not(None)):
            hold.ready_at -= back
        db.commit()


def run(job=reminders.send_loan_reminders) -> list[tuple[str, str]]:
    """Run a job and return the emails it sent as (address, subject)."""
    MailServer.sent.clear()
    with SessionLocal() as db:
        assert job(db) == len(MailServer.sent)
    return [(mail["To"], mail["Subject"]) for mail in MailServer.sent]


def body(index: int = 0) -> str:
    return MailServer.sent[index].get_content()


def test_due_soon_is_sent_once():
    borrow(1, 1, due_in=3)
    assert run() == [] and MailServer.logins == 0  # nothing to say, so no connection either
    later(1)
    (address, subject), = run()
    assert address == "user1@example.com" and subject.startswith("Reminder: 'Dune' due by ")
    assert "You can still renew it." in body() and "https://library.example/dashboard" in body()
    assert run() == []
    later(2)  # the due date itself: not late yet
    assert run() == []


def test_renewed_loan_gets_a_new_reminder():
    borrow(1, 1, due_in=1)
    assert len(run()) == 1
    with SessionLocal() as db:
        circulation.renew(db, db.query(Loan).one())
        db.commit()
    assert run() == []
    later(13)
    assert len(run()) == 1
    assert "It cannot be renewed: This loan was already renewed" in body()


def test_overdue_is_repeated_weekly_but_not_forever():
    borrow(1, 1, due_in=0)
    run()
    later(1)
    (_, subject), = run()
    assert subject == "Overdue: please return 'Dune'"
    assert "1 day late. Late fee so far: Rs 10." in body()
    later(6)
    assert run() == []
    later(1)
    assert len(run()) == 1 and "8 days late. Late fee so far: Rs 80." in body()
    days_with_email = 0
    for _ in range(60):
        later(1)
        days_with_email += len(run())
    assert days_with_email == reminders.MAX_OVERDUE_EMAILS - 2


def test_one_email_covers_all_books_of_a_member():
    borrow(1, 1, due_in=-5)
    with SessionLocal() as db:  # borrowed before Dune was late
        copy = db.query(Copy).filter(Copy.book_id == 2).one()
        db.add(Loan(user_id=1, book_id=2, copy_id=copy.id, due_date=datetime.utcnow() + timedelta(days=1)))
        db.commit()
    assert run() == [("user1@example.com", "Overdue: please return 'Dune'")]
    assert "- Dune, due on" in body() and "Due soon:\n- Emma, due on" in body()


def test_returned_books_are_not_mentioned():
    borrow(1, 1, due_in=-5)
    with SessionLocal() as db:
        circulation.return_copy(db, 1)
        db.commit()
    assert run() == []


def test_ready_to_collect_goes_to_each_member_in_turn():
    borrow(1, 2, due_in=5)
    with SessionLocal() as db:
        for member in (2, 3):
            circulation.place_hold(db, db.get(User, member), 2)
            db.commit()
    assert run(reminders.send_ready_emails) == []
    with SessionLocal() as db:
        circulation.return_copy(db, 3)
        db.commit()
    assert run(reminders.send_ready_emails) == [("user2@example.com", "Ready to collect: 'Emma'")]
    assert "kept for you until" in body()
    assert run(reminders.send_ready_emails) == []
    later(settings.HOLD_PICKUP_DAYS + 1)  # member 2 never came, so it passes to member 3
    assert run(reminders.send_ready_emails) == [("user3@example.com", "Ready to collect: 'Emma'")]


def test_refused_address_is_reported_and_does_not_stop_the_others():
    with SessionLocal() as db:
        db.get(Book, 1).title = "Line\nbreak"
        db.get(User, 1).email = "bad\naddress@example.com"
        db.commit()
    borrow(1, 1, due_in=1)
    borrow(2, 1, due_in=1)
    borrow(3, 2, due_in=1)
    MailServer.errors["user2@example.com"] = smtplib.SMTPRecipientsRefused({"user2@example.com": (550, b"No such user")})
    assert [address for address, _ in run()] == ["user3@example.com"]
    assert run() == []  # a wrong address is not tried again and again

    app.dependency_overrides[get_current_admin_user] = lambda: None
    try:
        rows = TestClient(app).get("/api/library/desk/reports/reminders").json()["rows"]
    finally:
        app.dependency_overrides.clear()
    assert [(row[1], row[4], row[-1]) for row in rows] == [
        ("M00001", "due soon", "not delivered: This email address is not valid."),
        ("M00002", "due soon", "not delivered: 550 No such user"),
        ("M00003", "due soon", "sent"),
    ]


@pytest.mark.parametrize("error, raises", [
    (smtplib.SMTPRecipientsRefused({"user1@example.com": (450, b"Try later")}), False),
    (smtplib.SMTPDataError(550, b"Quota exceeded"), False),
    (smtplib.SMTPServerDisconnected("gone"), True),
    (TimeoutError(), True),
])
def test_failed_emails_are_sent_by_the_next_run(error, raises):
    borrow(1, 1, due_in=1)
    borrow(2, 1, due_in=1)
    MailServer.errors["user1@example.com"] = error
    if raises:
        with pytest.raises(type(error)):
            run()
    else:
        assert [address for address, _ in run()] == ["user2@example.com"]
    MailServer.errors.clear()
    assert "user1@example.com" in [address for address, _ in run()]
    assert run() == []


def test_gives_up_when_the_mail_server_refuses_everyone():
    with SessionLocal() as db:
        db.get(Book, 1).total_copies = 0
        circulation.add_copies(db, db.get(Book, 1), 3)
        db.commit()
    for member in range(1, 6):
        borrow(member, 1, due_in=1)
        MailServer.errors[f"user{member}@example.com"] = smtplib.SMTPDataError(550, b"Quota exceeded")
    with pytest.raises(smtplib.SMTPDataError):
        run()
    MailServer.errors.clear()
    assert len(run()) == 5


@pytest.mark.parametrize("setting, value", [("SMTP_USER", ""), ("SEND_REMINDERS", False)])
def test_nothing_is_sent_or_stored_when_switched_off(monkeypatch, setting, value):
    borrow(1, 1, due_in=1)
    with monkeypatch.context() as off:
        off.setattr(settings, setting, value)
        assert run() == []
    assert len(run()) == 1


def test_worker_runs_both_jobs():
    borrow(1, 1, due_in=1)
    assert asyncio.run(tasks.email_loan_reminders({})) == "1 emails sent"
    assert asyncio.run(tasks.email_ready_books({})) == "0 emails sent"
    jobs = {job.name: job for job in WorkerSettings.cron_jobs}
    assert jobs["cron:email_loan_reminders"].hour == {4, 6, 8}
    assert len(jobs["cron:email_ready_books"].minute) == 12
