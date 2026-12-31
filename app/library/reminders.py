"""
Reminder emails: books that are due soon, overdue books, and reserved books that are ready.

The worker runs send_loan_reminders() every morning and send_ready_emails() every few minutes.
Every reminder is stored, so running either of them again never sends the same one twice.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr
from typing import Callable, Iterator, Optional

from sqlalchemy.orm import Session

from ..core.config import settings
from ..users.model import User
from . import circulation
from .circulation import money
from .model import Hold, Loan, Reminder

logger = logging.getLogger(__name__)

# With one email a week this covers the 30 days after which a book may be marked as lost
MAX_OVERDUE_EMAILS = 5
# Stop a run when the mail server keeps refusing; the next run tries again
MAX_FAILURES = 3


def send_loan_reminders(db: Session) -> int:
    """Email members whose books are due soon or overdue: one email for all their books."""
    last_day = datetime.combine(_today() + timedelta(days=settings.REMIND_DAYS_BEFORE_DUE + 1), datetime.min.time())
    borrowers = db.query(Loan.user_id).filter(Loan.status == "borrowed", Loan.due_date < last_day)
    return _send(db, _ids(borrowers), _loans_to_mention, _write_about_loans)


def send_ready_emails(db: Session) -> int:
    """Tell members that a book they reserved is waiting for them."""
    circulation.release_expired_holds(db)
    waiting = db.query(Hold.user_id).filter(Hold.status == "ready")
    return _send(db, _ids(waiting), _holds_to_mention, _write_about_holds)


# ── What to remind a member of ────────────────────────────────────────────────

def _today() -> date:
    return datetime.utcnow().date()


def _ids(query) -> list[int]:
    return sorted({user_id for user_id, in query})


def _loans_to_mention(db: Session, user: User) -> list[Reminder]:
    today = _today()
    reminders = []
    for loan in circulation.open_loans(db, user):
        due_on = loan.due_date.date()
        kind = Reminder.OVERDUE if today > due_on else Reminder.DUE
        # A renewed loan has a new due date, so it gets new reminders
        sent = db.query(Reminder).filter(
            Reminder.loan_id == loan.id, Reminder.due_on == due_on, Reminder.kind == kind
        ).order_by(Reminder.sent_at).all()
        if kind == Reminder.DUE:
            wanted = not sent and (due_on - today).days <= settings.REMIND_DAYS_BEFORE_DUE
        else:
            wanted = not sent or (
                len(sent) < MAX_OVERDUE_EMAILS
                and (today - sent[-1].sent_at.date()).days >= settings.OVERDUE_REMINDER_DAYS
            )
        if wanted:
            reminders.append(Reminder(user_id=user.id, kind=kind, loan=loan, due_on=due_on))
    return reminders


def _holds_to_mention(db: Session, user: User) -> list[Reminder]:
    told = db.query(Reminder.hold_id).filter(Reminder.hold_id.is_not(None))
    holds = db.query(Hold).filter(
        Hold.user_id == user.id, Hold.status == "ready", Hold.id.not_in(told)
    ).order_by(Hold.id)
    return [Reminder(user_id=user.id, kind=Reminder.READY, hold=hold) for hold in holds]


# ── What the emails say ───────────────────────────────────────────────────────

def _days(count: int) -> str:
    return "1 day" if count == 1 else f"{count} days"


def _books(reminders: list[Reminder]) -> str:
    return f"'{reminders[0].book.title}'" if len(reminders) == 1 else f"{len(reminders)} books"


def _write_about_loans(db: Session, reminders: list[Reminder]) -> tuple[str, str]:
    late = [r for r in reminders if r.kind == Reminder.OVERDUE]
    due = [r for r in reminders if r.kind == Reminder.DUE]
    parts = []
    if late:
        parts.append("Overdue - please return as soon as you can:\n" + "\n".join(_late_line(db, r.loan) for r in late))
        parts.append("You cannot borrow another book until overdue books are returned and late fees are paid "
                     "at the library desk.")
    if due:
        parts.append("Due soon:\n" + "\n".join(_due_line(db, r.loan) for r in due))
        parts.append("Please return these books to the library desk on or before the due date to avoid a late fee.")
    if late:
        subject = f"Overdue: please return {_books(late)}"
    else:
        subject = f"Reminder: {_books(due)} due by {circulation.in_words(max(r.due_on for r in due))}"
    return subject, "\n\n".join(parts)


def _late_line(db: Session, loan: Loan) -> str:
    due_on = loan.due_date.date()
    line = f"- {loan.book.title}, due on {circulation.in_words(due_on)}, {_days((_today() - due_on).days)} late."
    fee = circulation.late_fee(db, loan)
    return f"{line} Late fee so far: {money(fee)}." if fee > 0 else line


def _due_line(db: Session, loan: Loan) -> str:
    problem = circulation.why_not_renewable(db, loan)
    renewal = f"It cannot be renewed: {problem}" if problem else "You can still renew it."
    return f"- {loan.book.title}, due on {circulation.in_words(loan.due_date.date())}. {renewal}"


def _write_about_holds(db: Session, reminders: list[Reminder]) -> tuple[str, str]:
    lines = "\n".join(
        f"- {r.hold.book.title}, kept for you until {circulation.in_words(circulation.pick_up_by(r.hold).date())}" for r in reminders
    )
    return (
        f"Ready to collect: {_books(reminders)}",
        f"Good news, what you reserved is waiting for you at the library desk:\n{lines}\n\n"
        "After that day it goes to the next person waiting.",
    )


def _message(user: User, subject: str, text: str) -> EmailMessage:
    link = f"See your books: {settings.SITE_URL.rstrip('/')}/dashboard\n\n" if settings.SITE_URL else ""
    message = EmailMessage()
    message["From"] = formataddr((settings.LIBRARY_NAME, settings.SMTP_FROM))
    message["To"] = user.email
    message["Subject"] = " ".join(subject.split())
    message["Auto-Submitted"] = "auto-generated"  # keeps out-of-office replies away
    message.set_content(
        f"Hello {user.full_name or user.username},\n\n{text}\n\n{link}"
        f"{settings.LIBRARY_NAME}\nThis is an automatic email.\n"
    )
    return message


# ── Sending ───────────────────────────────────────────────────────────────────

@contextmanager
def _mail_server() -> Iterator[smtplib.SMTP]:
    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=30) as server:
        server.starttls(context=ssl.create_default_context())
        server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        yield server


def _permanent_problem(error: Exception) -> Optional[str]:
    """Why this address can never be reached, or None if it is worth trying again."""
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        code, reason = next(iter(error.recipients.values()))
        return f"{code} {reason.decode(errors='replace')}"[:255] if code >= 500 else None
    if isinstance(error, (ValueError, smtplib.SMTPNotSupportedError)):
        return "This email address is not valid."
    return None


def _send(
    db: Session,
    user_ids: list[int],
    find: Callable[[Session, User], list[Reminder]],
    write: Callable[[Session, list[Reminder]], tuple[str, str]],
) -> int:
    """Send each member one email about everything `find` returns. Returns the number of emails sent."""
    if not settings.reminders_on:
        logger.warning("[Reminders] SMTP_USER is not set or SEND_REMINDERS is off - no emails are sent.")
        return 0
    user_ids = [user_id for user_id in user_ids if find(db, db.get(User, user_id))]
    db.rollback()
    if not user_ids:
        return 0

    sent = failures = 0
    with _mail_server() as server:
        for user_id in user_ids:
            # Store the reminders before sending, so that two runs at once cannot both send them
            user = db.query(User).filter(User.id == user_id).populate_existing().with_for_update().one()
            reminders = find(db, user)
            if not reminders:
                db.rollback()
                continue
            subject, text = write(db, reminders)
            db.add_all(reminders)
            db.commit()
            try:
                server.send_message(_message(user, subject, text), settings.SMTP_USER, [user.email])
                sent += 1
            except Exception as error:
                problem = _permanent_problem(error)
                for reminder in reminders:
                    if problem:
                        reminder.problem = problem
                    else:
                        db.delete(reminder)
                db.commit()
                if problem:
                    continue
                failures += 1
                logger.warning(f"[Reminders] Could not email member {user_id}: {type(error).__name__}")
                connection_lost = isinstance(error, smtplib.SMTPServerDisconnected) \
                    or not isinstance(error, smtplib.SMTPException)
                if connection_lost or failures >= MAX_FAILURES:
                    raise
    logger.info(f"[Reminders] {sent} emails sent.")
    return sent
