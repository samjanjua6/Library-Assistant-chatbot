"""Bringing in the books a library already has, from a spreadsheet or from standard records."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterator, Optional

import openpyxl
from sqlalchemy import func
from sqlalchemy.orm import Session

from . import circulation, marc
from .circulation import LibraryError
from .model import Book, Copy
from .text import plain, western_digits

MAX_BYTES = 50 * 1024 * 1024
MAX_ROWS = 100_000
MAX_COPIES = 500
LARGEST_NUMBER = 2_000_000_000
PROBLEMS_SHOWN = 100

# What a column can hold, and the headings that Pakistani accession registers and Koha give it
COLUMNS: dict[str, tuple[str, str]] = {
    "title": ("Title", "book title, title of book, title of the book, name of book, book name, کتاب کا نام, عنوان, نام کتاب, کتاب"),
    "alt_title": ("Title in the other script", "urdu title, title in urdu, title urdu, roman title, title in english, transliterated title, اردو عنوان"),
    "author": ("Author", "authors, writer, author name, name of author, author editor, مصنف, مصنف کا نام, مولف, مرتب"),
    "alt_author": ("Author in the other script", "urdu author, author in urdu, author urdu, roman author, author in english"),
    "accession_no": ("Accession number", "acc no, acc, accession, accession no, accno, barcode, bar code, اندراج نمبر, داخلہ نمبر, رجسٹر نمبر"),
    "copies": ("Number of copies", "copies, no of copies, quantity, qty, total copies, تعداد, نسخے"),
    "genre": ("Subject", "subjects, genre, category, موضوع, مضمون"),
    "call_number": ("Call number", "call no, class no, class number, classification no, classification, ddc, ddc no, dewey, درجہ بندی نمبر, طلب نمبر"),
    "book_mark": ("Author mark (added to the call number)", "author mark, book mark, cutter, cutter no, author no"),
    "isbn": ("ISBN", "isbn no, isbn number, isbn13, isbn 13"),
    "publisher": ("Publisher", "publishers, publisher name, ناشر, پبلشر"),
    "place": ("Place of publication", "place, city, publication place, مقام اشاعت, شہر"),
    "year": ("Year", "publication year, year of publication, publishing year, pub year, date of publication, سال, سن اشاعت, سال اشاعت"),
    "edition": ("Edition", "ed, ایڈیشن, طبع"),
    "volume": ("Volume", "vol, vol no, volume no, جلد, جلد نمبر"),
    "pages": ("Pages", "page, no of pages, total pages, pagination, صفحات"),
    "language": ("Language", "lang, زبان"),
    "keywords": ("Keywords", "keyword, tags, کلیدی الفاظ"),
    "price": ("Price", "cost, price rs, cost rs, price pkr, amount, قیمت"),
    "status": ("Status", "condition, book status, کیفیت"),
}
TEMPLATE_ROWS = [
    ["بانگ درا", "Bang-e-Dara", "علامہ محمد اقبال", "Allama Muhammad Iqbal", 1, None, "Urdu poetry", "891.4391", "IQB",
     None, "شیخ غلام علی اینڈ سنز", "Lahore", 1924, None, None, 336, "Urdu", None, 450, None],
    ["Pakistan Studies", None, "M. Ikram Rabbani", None, "2-4", None, "History", "954.91", "RAB",
     None, "Caravan Book House", "Lahore", 2019, "3rd", None, 320, "English", None, 650, None],
]


def _heading(text: Any) -> str:
    return re.sub(r"[\W_]+", " ", plain(str(text or ""))).strip()


_FIELD_OF = {
    _heading(name): key for key, (label, others) in COLUMNS.items() for name in [key, label, *others.split(",")]
}


@dataclass
class Row:
    """One line of the file: a title, and which copies of it."""
    line: int
    details: dict[str, Any]
    numbers: list[tuple[int, str]] = field(default_factory=list)  # accession numbers with their status
    unnumbered: list[str] = field(default_factory=list)  # the status of copies that still need a number
    problems: list[str] = field(default_factory=list)
    marc: Optional[str] = None


# ── Spreadsheets ──────────────────────────────────────────────────────────────

def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (datetime, date)):
        return f"{value:%Y-%m-%d}"
    return " ".join(str(value).split())


def _table(data: bytes, filename: str) -> list[list[str]]:
    if filename.endswith(".xlsx"):
        try:
            sheet = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
            table = [[_cell(value) for value in row] for row in sheet.iter_rows(values_only=True)]
        except Exception:
            raise LibraryError("This Excel file cannot be opened. Save it again in Excel, or save it as CSV.")
    else:
        encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            text = data.decode("cp1256", errors="replace")  # what Excel writes on Windows set to Urdu
        first = text.split("\n", 1)[0]
        delimiter = max(",;\t", key=first.count)
        csv.field_size_limit(MAX_BYTES)
        table = [[_cell(value) for value in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    if len(table) > MAX_ROWS:
        raise LibraryError(f"This file has more than {MAX_ROWS:,} rows. Split it and bring it in part by part.")
    return table


def _copy_status(text: str) -> str:
    text = plain(text)
    for status, signs in (
        (Copy.WITHDRAWN, ("withdraw", "written off", "write off", "weeded", "خارج")),
        (Copy.LOST, ("lost", "گم")), (Copy.MISSING, ("missing", "not found", "لاپتہ")),
    ):
        if any(plain(sign) in text for sign in signs):
            return status
    return Copy.AVAILABLE


def _take_numbers(row: Row, text: str, status: str) -> None:
    """Accession numbers may be written as 12, 000012, 12-15 or 12, 14. Others cannot be printed or scanned here."""
    for part in filter(None, re.split(r"[,;،&]\s*", western_digits(text))):
        part = part.strip()
        match = re.fullmatch(r"(\d{1,18})(?:\s*(?:-|–|to)\s*(\d{1,18}))?", part)
        first, last = (int(match[1]), int(match[2] or match[1])) if match else (0, 0)
        if 0 < first <= last <= LARGEST_NUMBER and last - first < MAX_COPIES:
            row.numbers += [(number, status) for number in range(first, last + 1)]
        else:
            row.problems.append(f"\"{part}\" cannot be used as an accession number. The copy gets a new number and needs a new label.")
            row.unnumbered.append(status)


def _spreadsheet_rows(table: list[list[str]], start: int, fields: list[Optional[str]]) -> Iterator[Row]:
    for line, cells in enumerate(table[start:], start + 1):
        if not any(cells):
            continue
        values = {key: value for key, value in zip(fields, cells) if key and value}
        row = Row(line, {key: values.get(key) for key in (
            "title", "alt_title", "author", "alt_author", "genre", "publisher", "place", "edition", "pages", "keywords")})
        if row.details["title"] and values.get("volume"):
            row.details["title"] += f" (Vol. {re.sub(r'(?i)^(vol(ume)?|جلد)[. ]*', '', values['volume'])})"
        row.details |= {
            "isbn": western_digits(values["isbn"]) if "isbn" in values else None,
            "call_number": " ".join(filter(None, (values.get("call_number"), values.get("book_mark")))) or None,
            "language": marc.language_name(values.get("language")),
            "year": marc.year_in(values.get("year")),
            "price": marc.price_in(values.get("price")),
        }
        if "year" in values and row.details["year"] is None:
            row.problems.append(f"The year \"{values['year']}\" was not understood and is left empty.")
        status = _copy_status(values.get("status", ""))
        if "accession_no" in values:
            _take_numbers(row, values["accession_no"], status)
        else:
            count = re.fullmatch(r"\d{1,9}", western_digits(values.get("copies", "1")))
            if count and int(count[0]) <= MAX_COPIES:
                row.unnumbered = [status] * int(count[0])
            else:
                row.problems.append(f"The number of copies \"{values['copies']}\" was not understood. One copy is added.")
                row.unnumbered = [status]
        yield row


def _read_spreadsheet(data: bytes, filename: str, chosen: Optional[list[Optional[str]]]) -> tuple[list[dict], list[Row]]:
    table = _table(data, filename)
    if not any(map(any, table)):
        raise LibraryError("This file is empty.")
    # Registers often start with the name of the library, so look for the line with the most headings
    top = table[:15]
    start = max(range(len(top)), key=lambda i: (sum(_heading(cell) in _FIELD_OF for cell in top[i]), any(top[i]), -i))
    headings = table[start]
    fields = [_FIELD_OF.get(_heading(cell)) for cell in headings]
    fields = [key if key not in fields[:i] else None for i, key in enumerate(fields)]
    if chosen is not None:
        if len(chosen) != len(headings) or any(key and key not in COLUMNS for key in chosen):
            raise LibraryError("The chosen columns do not belong to this file. Choose the file again.")
        fields = chosen
    if len(set(filter(None, fields))) != len(list(filter(None, fields))):
        raise LibraryError("Two columns are set to the same detail. Change one of them.")
    example = next((row for row in table[start + 1:] if any(row)), [])
    columns = [
        {"heading": heading, "example": example[i] if i < len(example) else "", "field": fields[i]}
        for i, heading in enumerate(headings)
    ]
    return columns, list(_spreadsheet_rows(table, start + 1, fields)) if "title" in fields else []


# ── Standard records ──────────────────────────────────────────────────────────

def _read_marc(data: bytes, is_xml: bool) -> list[Row]:
    rows = []
    try:
        for line, record in enumerate(marc.read_records(data, is_xml), 1):
            if line > MAX_ROWS:
                raise LibraryError(f"This file has more than {MAX_ROWS:,} records. Split it and bring it in part by part.")
            if record is None:
                rows.append(Row(line, {}, problems=["This record is damaged and is left out."]))
                continue
            row = Row(line, marc.details_of(record))
            for barcode, status in marc.copies_of(record):
                if barcode:
                    _take_numbers(row, barcode, status)
                else:
                    row.unnumbered.append(status)
            if not row.numbers and not row.unnumbered:
                row.unnumbered = [Copy.AVAILABLE]
            row.marc = marc.to_text(record)
            rows.append(row)
    except LibraryError:
        raise
    except Exception:
        raise LibraryError("This file does not hold standard library records (MARC 21) that can be read.")
    if not any(row.details for row in rows):
        raise LibraryError("There are no standard library records (MARC 21) in this file.")
    return rows


# ── Adding them to the catalogue ──────────────────────────────────────────────

@dataclass(eq=False)
class _Title:
    """A title from the file: either new, or already in the catalogue."""
    book_id: Optional[int] = None
    row: Optional[Row] = None
    numbers: list[tuple[int, str]] = field(default_factory=list)
    unnumbered: list[str] = field(default_factory=list)


def _same_book(details: dict[str, Any]) -> tuple:
    """Lines with the same details are copies of one title. Registers have one line for each copy."""
    isbn = re.sub(r"[^\dX]", "", (details["isbn"] or "").upper())
    return (*(_heading(details[key]) for key in ("title", "author", "edition")), details["year"], isbn)


def _sort_out(db: Session, rows: list[Row]) -> tuple[list[_Title], dict[str, int], list[dict]]:
    names = ("title", "author", "edition", "year", "isbn")
    titles = {
        _same_book(dict(zip(names, values))): _Title(book_id)
        for book_id, *values in db.query(Book.id, *(getattr(Book, name) for name in names)).order_by(Book.id.desc())
    }
    known = {title.book_id: title for title in titles.values()}
    owner = {number: known.get(book_id, book_id) for number, book_id in db.query(Copy.accession_no, Copy.book_id)}
    counts = {"already_here": 0, "left_out": 0}
    problems = []

    for row in rows:
        if not row.details.get("title"):
            if row.details:
                row.problems = ["There is no title, so this line is left out."]
            counts["left_out"] += 1
        else:
            row.details["author"] = row.details["author"] or marc.UNKNOWN_AUTHOR
            key = _same_book(row.details)
            title = titles.get(key) or _Title(row=row)
            numbers = []
            for number, status in row.numbers:
                if number not in owner:
                    owner[number] = title
                    numbers.append((number, status))
                elif owner[number] is title:
                    counts["already_here"] += 1
                else:
                    row.problems.append(f"Accession number {number} already belongs to another book. This copy is left out.")
            title.numbers += numbers
            if title.book_id and row.unnumbered:
                # Nothing tells these copies from the ones that are here, so bringing in a file twice adds nothing
                counts["already_here"] += len(row.unnumbered)
            else:
                title.unnumbered += row.unnumbered
            if row.numbers and not numbers and not row.unnumbered and title.row is row:
                counts["left_out"] += 1
            else:
                titles[key] = title
        problems += [{"line": row.line, "text": text} for text in row.problems]
    return [t for t in titles.values() if t.row or t.numbers], counts, problems


def _save(db: Session, titles: list[_Title]) -> Optional[tuple[int, int]]:
    """Returns the first and last accession number that was given out here."""
    books: list[tuple[_Title, Book]] = []
    for title in titles:
        if title.book_id:
            continue
        statuses = [status for _, status in title.numbers] + title.unnumbered
        books.append((title, Book(
            **title.row.details, marc=title.row.marc,
            total_copies=sum(status in (Copy.AVAILABLE, Copy.MISSING) for status in statuses),
            available_copies=statuses.count(Copy.AVAILABLE),
        )))
    db.add_all(book for _, book in books)
    db.flush()
    for title, book in books:
        title.book_id = book.id

    copies = [Copy(accession_no=number, book_id=title.book_id, status=status) for title in titles for number, status in title.numbers]
    used = max([copy.accession_no for copy in copies] + [db.query(func.max(Copy.accession_no)).scalar() or 0])
    before = used
    for title in titles:
        for status in title.unnumbered:
            used += 1
            copies.append(Copy(accession_no=used, book_id=title.book_id, status=status))
    db.add_all(copies)
    db.flush()
    # Somebody may be waiting for a title that was here before
    for title in titles:
        if not title.row:
            circulation.assign_waiting_holds(db, circulation.lock_book(db, title.book_id))
    return (before + 1, used) if used > before else None


def bring_in(db: Session, data: bytes, filename: str, chosen: Optional[list[Optional[str]]], save: bool) -> dict[str, Any]:
    """Read the file and say what it would add. With save, also add it: either all of it or nothing."""
    filename = filename.lower()
    columns: list[dict] = []
    if len(data) > MAX_BYTES:
        raise LibraryError("This file is too large. The limit is 50 MB.")
    if filename.endswith((".xlsx", ".csv", ".txt", ".tsv")):
        columns, rows = _read_spreadsheet(data, filename, chosen)
    elif filename.endswith((".mrc", ".marc", ".xml", ".marcxml")):
        rows = _read_marc(data, is_xml=data.lstrip(b"\xef\xbb\xbf \r\n\t")[:1] == b"<")
    elif filename.endswith(".xls"):
        raise LibraryError("This is an old kind of Excel file. Open it in Excel and save it as .xlsx.")
    else:
        raise LibraryError("Choose an Excel (.xlsx), CSV, or standard record file (.mrc or .xml).")

    needs_title = bool(columns) and not any(column["field"] == "title" for column in columns)
    titles, counts, problems = _sort_out(db, rows)
    new = [title for title in titles if title.row]
    new_numbers = None
    if save:
        if needs_title:
            raise LibraryError("Choose which column holds the title.")
        new_numbers = _save(db, titles)
        db.commit()
    return {
        "saved": save,
        "columns": columns,
        "choices": [{"field": key, "label": label} for key, (label, _) in COLUMNS.items()] if columns else [],
        "needs_title": needs_title,
        "rows": len(rows),
        "new_titles": len(new),
        "new_copies": sum(len(title.numbers) + len(title.unnumbered) for title in titles),
        **counts,
        "new_numbers": new_numbers,
        "problem_count": len(problems),
        "problems": problems[:PROBLEMS_SHOWN],
        "examples": [
            {key: title.row.details.get(key) for key in ("title", "alt_title", "author", "call_number", "year", "language")}
            | {"copies": len(title.numbers) + len(title.unnumbered)} for title in new[:5]
        ],
    }


def template() -> bytes:
    """An Excel file with the right headings and two examples."""
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Books"
    sheet.append([label for label, _ in COLUMNS.values()])
    for row in TEMPLATE_ROWS:
        sheet.append(row)
    for column in sheet.columns:
        column[0].font = openpyxl.styles.Font(bold=True)
        sheet.column_dimensions[column[0].column_letter].width = max(14, len(column[0].value) + 2)
    sheet.freeze_panes = "A2"
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()
