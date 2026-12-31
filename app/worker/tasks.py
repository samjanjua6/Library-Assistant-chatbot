"""
generate_and_email_report — ARQ async task

Fetches yesterday's library statistics from SQLite/Postgres, builds a
PDF report in memory with ReportLab, and emails it as an attachment.
No file is written to disk at any point.
"""
from __future__ import annotations

import asyncio
import io
import os
import smtplib
import logging
from datetime import datetime, timedelta, timezone
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

# pyrefly: ignore [missing-import]
from arq import Retry

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
)

from ..core.config import settings
from ..core.database import SessionLocal
from ..library import reminders
from ..library.circulation import in_words
from ..library.model import Loan
from ..library.printing import draw_logo, for_paragraph

logger = logging.getLogger(__name__)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _yesterday_range() -> tuple[datetime, datetime]:
    """Return (start, end) in UTC for yesterday (midnight to midnight)."""
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = today - timedelta(days=1)
    return yesterday, today


def _fetch_stats() -> dict:
    """
    Query the database for yesterday's loan activity.
    Returns a dict with new_borrows, returns, and overdue counts.
    """
    start, end = _yesterday_range()
    db = SessionLocal()
    from sqlalchemy.orm import joinedload
    try:
        new_borrows = db.query(Loan).options(joinedload(Loan.book), joinedload(Loan.user)).filter(
            Loan.borrowed_at >= start,
            Loan.borrowed_at < end,
        ).all()

        returns = db.query(Loan).options(joinedload(Loan.book), joinedload(Loan.user)).filter(
            Loan.returned_at >= start,
            Loan.returned_at < end,
        ).all()

        overdue = db.query(Loan).options(joinedload(Loan.book), joinedload(Loan.user)).filter(
            Loan.status == "borrowed",
            Loan.due_date < end,
        ).all()

        return {
            "date": in_words(start),
            "new_borrows": new_borrows,
            "returns": returns,
            "overdue": overdue,
        }
    finally:
        db.close()


# The colours of the pages, see frontend-src/src/index.css
GREEN, PALE_GREEN, RED, LINE, MUTED = (
    colors.HexColor(code) for code in ("#0c6b4e", "#e1f0e9", "#b42318", "#d8dfdb", "#55635c"))


def _count(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def _loan_table(heading: str, loans: list[Loan], last_column: str, last_value, colour, body) -> Table:
    """A list of loans: the book, who has it, and one more column."""
    rows = [[heading, "Member", last_column]]
    for loan in loans:
        name = loan.user.full_name or loan.user.username
        rows.append([
            # Paragraphs, so that long titles continue on the next line
            Paragraph(for_paragraph(loan.book.title, 45), body),
            Paragraph(f"{for_paragraph(name, 25)} ({loan.user.member_no})", body),
            last_value(loan),
        ])
    table = Table(rows, colWidths=[7.5 * cm, 5 * cm, 3.5 * cm], repeatRows=1)
    table.setStyle(TableStyle([
        ("TEXTCOLOR", (0, 0), (-1, 0), colour),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("LINEBELOW", (0, 0), (-1, 0), 1, colour),
        ("LINEBELOW", (0, 1), (-1, -1), 0.5, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def _build_pdf(stats: dict) -> bytes:
    """
    Build the daily report PDF entirely in memory using ReportLab.
    Returns the raw PDF bytes — nothing is written to disk.
    """
    buffer = io.BytesIO()
    library = settings.LIBRARY_NAME
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, title=f"{library} daily report", author=library,
        topMargin=2 * cm, bottomMargin=2 * cm, leftMargin=2.5 * cm, rightMargin=2.5 * cm,
    )
    styles = getSampleStyleSheet()
    normal, heading = styles["Normal"], styles["Heading2"]
    brand = ParagraphStyle("Brand", parent=normal, fontName="Helvetica-Bold", fontSize=11, textColor=GREEN)
    title = ParagraphStyle("ReportTitle", parent=styles["Title"], alignment=TA_LEFT, spaceBefore=6, spaceAfter=2)
    quiet = ParagraphStyle("Quiet", parent=normal, textColor=MUTED)
    body = ParagraphStyle("Cell", parent=normal, fontSize=9, leading=11)

    issued, returned, overdue = stats["new_borrows"], stats["returns"], stats["overdue"]
    today = datetime.now(timezone.utc).date()

    counts = Table(
        [[str(len(issued)), str(len(returned)), str(len(overdue))], ["Books issued", "Books returned", "Overdue now"]],
        colWidths=[16 * cm / 3] * 3, rowHeights=[1.1 * cm, 0.8 * cm],
    )
    counts.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PALE_GREEN),
        ("LINEBEFORE", (1, 0), (-1, -1), 2, colors.white),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 20),
        ("TEXTCOLOR", (0, 0), (-1, 0), GREEN),
        ("TEXTCOLOR", (2, 0), (2, 0), RED if overdue else GREEN),
        ("TEXTCOLOR", (0, 1), (-1, 1), MUTED),
    ]))

    story = [
        Paragraph(for_paragraph(library), brand),
        Paragraph("Daily report", title),
        Paragraph(stats["date"], quiet),
        Spacer(1, 0.6 * cm),
        counts,
        Spacer(1, 0.8 * cm),
        Paragraph("Books issued", heading),
    ]
    if issued:
        story.append(_loan_table("Book", issued, "Due", lambda loan: in_words(loan.due_date), GREEN, body))
    else:
        story.append(Paragraph("No books were issued on this day.", quiet))
    story += [Spacer(1, 0.6 * cm), Paragraph("Overdue now", heading)]
    if overdue:
        story.append(_loan_table(
            "Book", overdue, "Late by", lambda loan: _count((today - loan.due_date.date()).days, "day"), RED, body))
    else:
        story.append(Paragraph("No books are overdue.", quiet))
    story += [
        Spacer(1, 1 * cm),
        Paragraph(f"Made by {for_paragraph(library)} on {in_words(today)}.", quiet),
    ]

    def logo(canvas, _):
        height = 1.6 * cm
        draw_logo(canvas, A4[0] - doc.rightMargin - height, A4[1] - doc.topMargin - height, height)

    doc.build(story, onFirstPage=logo)
    return buffer.getvalue()


def _send_email(pdf_bytes: bytes, stats: dict) -> None:
    """Send the PDF as an email attachment via SMTP.

    Set env var BREAK_EMAIL_FOR_TESTING=true to deliberately raise an error
    so you can confirm the retry logic works without touching real SMTP.
    """
    if os.environ.get("BREAK_EMAIL_FOR_TESTING", "").lower() == "true":
        raise RuntimeError("BREAK_EMAIL_FOR_TESTING is enabled — simulated email failure.")

    if not settings.SMTP_USER or not settings.REPORT_EMAIL_TO:
        logger.warning("[Report] SMTP_USER or REPORT_EMAIL_TO not set — skipping email.")
        return

    msg = MIMEMultipart()
    msg["From"] = formataddr((settings.LIBRARY_NAME, settings.SMTP_FROM))
    msg["To"] = settings.REPORT_EMAIL_TO
    msg["Subject"] = f"{settings.LIBRARY_NAME} daily report: {stats['date']}"

    body = (
        f"Hello,\n\n"
        f"Here is what happened at the library on {stats['date']}:\n\n"
        f"- {_count(len(stats['new_borrows']), 'book')} issued\n"
        f"- {_count(len(stats['returns']), 'book')} returned\n"
        f"- {_count(len(stats['overdue']), 'book')} overdue now\n\n"
        f"The attached PDF has the details.\n\n"
        f"{settings.LIBRARY_NAME}\nThis is an automatic email.\n"
    )
    msg.attach(MIMEText(body, "plain"))

    filename = f"library_report_{stats['date'].replace(' ', '_').replace(',', '')}.pdf"
    attachment = MIMEApplication(pdf_bytes, _subtype="pdf")
    attachment.add_header("Content-Disposition", "attachment", filename=filename)
    msg.attach(attachment)

    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
        server.starttls()
        server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        server.sendmail(settings.SMTP_USER, settings.REPORT_EMAIL_TO, msg.as_string())

    logger.info(f"[Report] Email sent to {settings.REPORT_EMAIL_TO}")


# ── ARQ Task ─────────────────────────────────────────────────────────────────

MAX_RETRIES = 3
RETRY_DEFER_SECONDS = 30   # wait 30 s between retries


async def generate_and_email_report(ctx: dict) -> str:
    """
    ARQ task: fetch stats, build PDF in memory, email it.

    Retry logic:
      ctx['job_try'] == 1  on the first attempt
      ctx['job_try'] == 2  on the first retry  (after Retry() was raised)
      ctx['job_try'] == 3  on the second retry
      After MAX_RETRIES attempts the job is marked failed.
    """
    job_try: int = ctx.get("job_try", 1)
    logger.info(f"[Report] Attempt {job_try}/{MAX_RETRIES} — fetching stats...")

    stats = _fetch_stats()
    logger.info(
        f"[Report] Stats — borrows: {len(stats['new_borrows'])}, "
        f"returns: {len(stats['returns'])}, overdue: {len(stats['overdue'])}"
    )

    logger.info("[Report] Building PDF in memory...")
    pdf_bytes = _build_pdf(stats)
    logger.info(f"[Report] PDF built — {len(pdf_bytes):,} bytes")

    logger.info(f"[Report] Sending email (attempt {job_try})...")
    try:
        _send_email(pdf_bytes, stats)
    except Exception as exc:
        if job_try < MAX_RETRIES:
            logger.warning(
                f"[Report] Email failed on attempt {job_try} — {exc}. "
                f"Retrying in {RETRY_DEFER_SECONDS}s "
                f"({MAX_RETRIES - job_try} attempt(s) left)."
            )
            raise Retry(defer=RETRY_DEFER_SECONDS)
        # All retries exhausted — log and re-raise so ARQ marks job as failed
        logger.error(
            f"[Report] Email FAILED after {MAX_RETRIES} attempts — {exc}. Giving up."
        )
        raise

    logger.info("[Report] Writing summary to Notion...")
    try:
        from ..library.notion_mcp import write_daily_report_to_notion
        notion_success = await write_daily_report_to_notion(
            date_str=stats["date"],
            new_borrows=len(stats["new_borrows"]),
            returns=len(stats["returns"]),
            overdue=len(stats["overdue"])
        )
        if notion_success:
            logger.info("[Report] Notion write successful.")
        else:
            logger.warning("[Report] Notion write failed or skipped.")
    except Exception as e:
        logger.error(f"[Report] Error writing to Notion: {e}")

    result = (
        f"Report for {stats['date']}: "
        f"{len(stats['new_borrows'])} borrows, "
        f"{len(stats['returns'])} returns, "
        f"{len(stats['overdue'])} overdue. "
        f"PDF size: {len(pdf_bytes):,} bytes."
    )
    logger.info(f"[Report] Done — {result}")
    return result


# ── Reminder emails ───────────────────────────────────────────────────────────

async def _run_reminders(send) -> str:
    """Send reminders in a thread, so that a slow mail server does not hold up other jobs."""
    def run() -> int:
        with SessionLocal() as db:
            return send(db)
    return f"{await asyncio.to_thread(run)} emails sent"


async def email_loan_reminders(ctx: dict) -> str:
    """ARQ task: remind members of books that are due soon or overdue."""
    return await _run_reminders(reminders.send_loan_reminders)


async def email_ready_books(ctx: dict) -> str:
    """ARQ task: tell members that a reserved book is ready to collect."""
    return await _run_reminders(reminders.send_ready_emails)
