"""PDF sheets to print: barcode labels for books and cards for members."""
from __future__ import annotations

import io
import unicodedata
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape

from arabic_reshaper import ArabicReshaper
from bidi.algorithm import get_display
from reportlab.graphics.barcode.code128 import Code128
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import getFont, registerFont, stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from ..core.config import settings
from ..users.model import User
from .circulation import in_words
from .model import Copy

PAGE_WIDTH, PAGE_HEIGHT = A4


FONTS = Path(__file__).parent / "fonts"


def _is_western(text: str) -> bool:
    try:
        text.encode("cp1252")
        return True
    except UnicodeEncodeError:
        return False


@lru_cache
def _urdu_font(bold: bool) -> str:
    """The fonts inside every PDF only know Western letters. This one also has those of Pakistan's languages."""
    style = "Bold" if bold else "Regular"
    registerFont(TTFont(f"Urdu{style}", FONTS / f"NotoNaskhArabic-{style}.ttf"))
    return f"Urdu{style}"


_shaper = ArabicReshaper({"language": "Urdu", "delete_harakat": True})


def _ready_to_draw(text: str, font: str) -> tuple[str, str]:
    """PDF pages do not join letters or write from right to left by themselves."""
    text = unicodedata.normalize("NFC", text).translate({0x2bb: "‘", 0x2bc: "’"})  # as in Qurʼān
    if _is_western(text):
        return text, font
    urdu = _urdu_font("Bold" in font)
    known = urdu_font_letters(urdu)
    return "".join(c for c in get_display(_shaper.reshape(text)) if ord(c) in known), urdu


@lru_cache
def urdu_font_letters(font: str) -> frozenset[int]:
    return frozenset(getFont(font).face.charToGlyph)


def for_paragraph(text: str | None, longest: int = 60) -> str:
    """Text for a table in a PDF. Urdu is kept on one line, because it would be wrapped from the wrong end."""
    text = text or ""
    if _is_western(text):
        return escape(text)
    if len(text) > longest:
        text = text[:longest - 1].rstrip() + "…"
    drawn, font = _ready_to_draw(text, "Helvetica")
    return f'<font name="{font}">{escape(drawn)}</font>'


def draw_logo(canvas: Canvas, left: float, bottom: float, height: float) -> None:
    """The same shapes as branding/kitabdar-mark.svg, which is measured from the top left."""
    canvas.saveState()
    canvas.translate(left, bottom)
    canvas.scale(height / 58, -height / 58)
    canvas.translate(-7, -61)

    def shape(colour: str, *outlines: list[tuple]) -> None:
        path = canvas.beginPath()
        for start, *steps in outlines:
            path.moveTo(*start)
            for step in steps:
                path.lineTo(*step) if len(step) == 2 else path.curveTo(*step)
            path.close()
        canvas.setFillColor(HexColor(colour))
        canvas.drawPath(path, stroke=0, fill=1)

    shape("#0c6b4e", [
        (32, 3), (47.5, 11.6), (54, 15.4, 57, 20.5, 57, 28), (57, 56), (57, 59.3, 55.3, 61, 52, 61),
        (12, 61), (8.7, 61, 7, 59.3, 7, 56), (7, 28), (7, 20.5, 10, 15.4, 16.5, 11.6),
    ])
    shape(
        "#ffffff",
        [(30.7, 53.2), (26.4, 49.8, 20.6, 48.8, 14.4, 49.6), (14.4, 31.6), (20.6, 30.6, 26.4, 31.7, 30.7, 35.2)],
        [(33.3, 53.2), (37.6, 49.8, 43.4, 48.8, 49.6, 49.6), (49.6, 31.6), (43.4, 30.6, 37.6, 31.7, 33.3, 35.2)],
    )
    shape("#e5a93c", [(32, 13.6), (37.6, 19.2), (32, 24.8), (26.4, 19.2)])
    canvas.restoreState()


def _centered(canvas: Canvas, text: str | None, x: float, y: float, width: float, font: str, size: float) -> float:
    """Shorten the text if it is too long. Returns the width it takes."""
    text = text or ""
    drawn, drawn_font = _ready_to_draw(text, font)
    while text and stringWidth(drawn, drawn_font, size) > width:
        text = text[:-2].rstrip() + "…" if len(text) > 2 else ""
        drawn, drawn_font = _ready_to_draw(text, font)
    canvas.setFont(drawn_font, size)
    canvas.drawCentredString(x, y, drawn)
    return stringWidth(drawn, drawn_font, size)


def _barcode(canvas: Canvas, value: str, x: float, y: float, height: float) -> None:
    code = Code128(value, barHeight=height, barWidth=0.4 * mm, quiet=False)
    code.drawOn(canvas, x - code.width / 2, y)


def _sheet(items, columns: int, rows: int, width: float, height: float, draw) -> bytes:
    """Place items on A4 pages in a centred grid. draw() gets the middle and bottom of each cell."""
    out = io.BytesIO()
    canvas = Canvas(out, pagesize=A4)
    left = (PAGE_WIDTH - columns * width) / 2
    top = PAGE_HEIGHT - (PAGE_HEIGHT - rows * height) / 2
    for i, item in enumerate(items):
        place = i % (columns * rows)
        if i and place == 0:
            canvas.showPage()
        row, column = divmod(place, columns)
        draw(canvas, item, left + (column + 0.5) * width, top - (row + 1) * height)
    canvas.save()
    return out.getvalue()


def book_labels(copies: list[Copy]) -> bytes:
    """24 labels per page, 70 x 37 mm each: a common size for sticker sheets."""
    width = 62 * mm

    def draw(canvas: Canvas, copy: Copy, x: float, y: float) -> None:
        _centered(canvas, settings.LIBRARY_NAME, x, y + 30 * mm, width, "Helvetica", 7)
        _barcode(canvas, str(copy.accession_no), x, y + 17 * mm, 11 * mm)
        _centered(canvas, str(copy.accession_no), x, y + 12.5 * mm, width, "Helvetica-Bold", 10)
        _centered(canvas, copy.book.call_number, x, y + 8.5 * mm, width, "Helvetica-Bold", 9)
        _centered(canvas, copy.book.title, x, y + 5 * mm, width, "Helvetica", 7)

    return _sheet(copies, 3, 8, 70 * mm, 37 * mm, draw)


def member_cards(members: list[tuple[User, str, bytes | None]]) -> bytes:
    """10 cards per page with a frame to cut along, the size of a bank card. The photo is optional."""
    width, height = 86 * mm, 54 * mm

    def draw(canvas: Canvas, member: tuple[User, str, bytes | None], x: float, y: float) -> None:
        user, category, photo = member
        canvas.roundRect(x - width / 2, y, width, height, 3 * mm)
        middle, inside = x, width - 10 * mm
        if photo:
            canvas.drawImage(ImageReader(io.BytesIO(photo)), x - width / 2 + 5 * mm, y + 26 * mm, 18 * mm, 24 * mm)
            middle, inside = x + 10.5 * mm, inside - 21 * mm
        # The logo and the name are centred together. A long name is written smaller
        logo, room = 8 * mm, inside - 8 * mm
        size = max(8, min(12, 12 * room / stringWidth(*_ready_to_draw(settings.LIBRARY_NAME, "Helvetica-Bold"), 12)))
        taken = _centered(canvas, settings.LIBRARY_NAME, middle + logo / 2, y + 45 * mm, room, "Helvetica-Bold", size)
        draw_logo(canvas, middle - (taken + logo) / 2, y + 43 * mm, 7.5 * mm)
        name = user.full_name or user.username
        _centered(canvas, name, middle, y + 36 * mm, inside, "Helvetica-Bold", 11)
        details = [category, user.roll_no]
        _centered(canvas, "  |  ".join(d for d in details if d), middle, y + 31 * mm, inside, "Helvetica", 8)
        if user.expires_on:
            _centered(canvas, f"Valid until {in_words(user.expires_on)}", middle, y + 27 * mm, inside, "Helvetica", 8)
        _barcode(canvas, user.member_no, x, y + 10 * mm, 13 * mm)
        _centered(canvas, user.member_no, x, y + 5 * mm, inside, "Helvetica-Bold", 10)

    return _sheet(members, 2, 5, 90 * mm, 57 * mm, draw)
