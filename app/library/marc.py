"""
Standard library records (MARC 21), as used by Koha, PakCat and the national libraries.

A book that came in as a standard record keeps that whole record. When it goes out again only the
details that were changed here are replaced, so nothing another library recorded is lost.
"""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterator, Optional

from pymarc import Field, Indicators, MARCReader, Record, Subfield
from pymarc.marcxml import parse_xml_to_array, record_to_xml

from ..core.config import settings
from .model import Book, Copy
from .text import is_urdu_script, plain, western_digits, words

# https://www.loc.gov/marc/languages/ gives Saraiki and Hindko the code of Lahnda, and Brahui that of Dravidian
LANGUAGES = {
    "Urdu": "urd", "English": "eng", "Arabic": "ara", "Persian": "per", "Punjabi": "pan", "Sindhi": "snd",
    "Pashto": "pus", "Balochi": "bal", "Saraiki": "lah", "Hindko": "lah", "Brahui": "dra", "Kashmiri": "kas",
    "Hindi": "hin", "Turkish": "tur", "French": "fre", "German": "ger", "Chinese": "chi", "Russian": "rus",
}
_LANGUAGE_NAMES = {code: name for name, code in reversed(LANGUAGES.items())}
_LANGUAGE_NAMES |= {"mul": "Several languages", "fas": "Persian", "pnb": "Punjabi"}
_OTHER_NAMES = {
    "اردو": "urd", "انگریزی": "eng", "عربی": "ara", "فارسی": "per", "پنجابی": "pan", "سندھی": "snd", "پشتو": "pus",
    "بلوچی": "bal", "سرائیکی": "lah", "ہندکو": "lah", "براہوی": "dra", "کشمیری": "kas", "farsi": "per",
    "panjabi": "pan", "pushto": "pus", "baluchi": "bal", "siraiki": "lah", "several languages": "mul",
}
_LANGUAGE_CODES = {plain(name): code for name, code in (LANGUAGES | _OTHER_NAMES).items()}

PLACES_IN_PAKISTAN = set(map(plain, (
    "Pakistan", "Lahore", "Karachi", "Islamabad", "Rawalpindi", "Peshawar", "Quetta", "Multan", "Faisalabad",
    "Hyderabad", "Sialkot", "Gujrat", "Gujranwala", "Bahawalpur", "Sargodha", "Jamshoro", "Sukkur", "Abbottabad",
    "Muzaffarabad", "Mirpur", "Khairpur", "پاکستان", "لاہور", "کراچی", "اسلام آباد", "راولپنڈی", "پشاور", "کوئٹہ",
    "ملتان", "فیصل آباد", "حیدرآباد", "سیالکوٹ", "گجرات", "گوجرانوالہ", "بہاولپور", "سرگودھا", "جامشورو",
)))
DEWEY = re.compile(r"(\d{3}(?:\.\d+)?)(?:\s+(.*))?$")
# In the numbering of Koha
KOHA_MISSING, KOHA_LOST = "4", "1"


def language_name(text: Optional[str]) -> Optional[str]:
    """'urd', 'urdu' and 'اردو' are all Urdu. Languages that are not known here stay as they were written."""
    if not text or not text.strip():
        return None
    code = _LANGUAGE_CODES.get(plain(text).strip(), text.strip().lower())
    return _LANGUAGE_NAMES.get(code, text.strip())


def language_code(name: Optional[str]) -> str:
    code = _LANGUAGE_CODES.get(plain(name).strip())
    if code:
        return code
    return name.lower() if name and re.fullmatch(r"[a-zA-Z]{3}", name) else "und"


def year_in(text: Optional[str]) -> Optional[int]:
    """The year in '1998', 'c1998.' or '۱۹۹۸ء'. An Islamic year is not one of ours, so it is left out."""
    match = re.search(r"(?<!\d)(\d{4})(?!\d)(?!\s*(?:ھ|ہ|ه|AH\b|A\.H|H\b))", western_digits(text or ""))
    return int(match[1]) if match else None


def price_in(text: Optional[str]) -> Optional[Decimal]:
    """The amount in 'Rs. 1,250/-'."""
    match = re.search(r"\d[\d,]*(?:\.\d{1,2})?", western_digits(text or ""))
    try:
        price = Decimal(match[0].replace(",", "")) if match else None
    except InvalidOperation:
        return None
    return price if price is not None and price < 100_000_000 else None


# ── Reading ───────────────────────────────────────────────────────────────────

def read_records(data: bytes, is_xml: bool) -> Iterator[Optional[Record]]:
    """The records of a .mrc or MARCXML file. None stands for one that is damaged."""
    if is_xml:
        yield from parse_xml_to_array(io.BytesIO(data))
        return
    try:
        # Many files are UTF-8 but do not say so, which would garble every Urdu letter
        data.decode("utf-8")
        is_utf8 = True
    except UnicodeDecodeError:
        is_utf8 = False
    yield from MARCReader(data, to_unicode=True, force_utf8=is_utf8, utf8_handling="replace")


def _clean(text: Optional[str]) -> Optional[str]:
    """Without the punctuation that standard records put between their parts: 'Bang-i dara /'."""
    text = re.sub(r"[\u200e\u200f\u202a-\u202e]", "", unicodedata.normalize("NFC", text or ""))  # marks that only set the direction of writing
    text = re.sub(r"\s*[/:;,=،]\s*$", "", text.strip())
    text = re.sub(r"(?<=\w\w)\.$", "", text)
    return text.strip() or None


def _subfields(field: Optional[Field], codes: str) -> list[str]:
    return [s.value.strip() for s in field.subfields if s.code in codes and s.value and s.value.strip()] if field else []


def _first(record: Record, *tags: str) -> Optional[Field]:
    return next((field for tag in tags for field in record.get_fields(tag)), None)


def _title(field: Optional[Field]) -> Optional[str]:
    parts = [part for part in map(_clean, _subfields(field, "abnp")) if part]
    return ": ".join(parts) or None


def _name(field: Optional[Field]) -> Optional[str]:
    return _clean(" ".join(_subfields(field, "abcq" if field and field.tag != "245" else "c")))


def _other_script(record: Record, *tags: str) -> Optional[Field]:
    """The same detail in another script: field 880 names the field it belongs to in $6."""
    return next((f for f in record.get_fields("880") if (f.get("6") or "").startswith(tags)), None)


def details_of(record: Record) -> dict[str, Any]:
    """The details of a standard record that are shown here."""
    names = _first(record, "100", "110", "111", "700", "710") or _first(record, "245")
    published = next((f for f in record.get_fields("264") if f.indicator2 == "1"), None) or _first(record, "260", "264")
    fixed = record["008"].data if "008" in record else ""
    item = _first(record, "952")
    call_number = " ".join(_subfields(item, "o"))
    for tag, codes in (("082", "ab"), ("092", "ab"), ("099", "a"), ("090", "ab"), ("050", "ab")):
        call_number = call_number or " ".join(_subfields(_first(record, tag), codes)).replace("/", "")
    subjects = [
        _clean(" - ".join(_subfields(field, "avxyz"))) for field in record.get_fields("650", "651", "600", "610")
    ]
    subjects = [s for s in dict.fromkeys(subjects) if s]
    keywords = [value for field in record.get_fields("653") for value in _subfields(field, "a")]
    isbn = next((m[0] for f in record.get_fields("020") for v in _subfields(f, "a")
                 if (m := re.match(r"[\dXx-]{10,17}", v))), None)
    prices = _subfields(item, "vg") + _subfields(_first(record, "020"), "c")
    languages = _subfields(_first(record, "041"), "a") or [fixed[35:38]]
    return {
        "title": _title(_first(record, "245")),
        "alt_title": _title(_other_script(record, "245")),
        "author": _name(names),
        "alt_author": _name(_other_script(record, "100", "110", "111", "700", "710")),
        "genre": subjects[0] if subjects else None,
        "keywords": ", ".join(subjects[1:] + keywords) or None,
        "isbn": isbn,
        "place": _clean(next(iter(_subfields(published, "a")), "").strip("[]")),
        "publisher": _clean(next(iter(_subfields(published, "b")), "")),
        "year": year_in(" ".join(_subfields(published, "c"))) or year_in(fixed[7:11]),
        "edition": next(iter(_subfields(_first(record, "250"), "a")), "").rstrip(" /.") or None,
        "pages": _clean(next(iter(_subfields(_first(record, "300"), "a")), "")),
        "language": language_name(languages[0].strip("| ")[:3]),
        "call_number": call_number or None,
        "price": next(filter(None, map(price_in, prices)), None),
    }


def copies_of(record: Record) -> list[tuple[Optional[str], str]]:
    """The barcode and status of each copy, which Koha keeps in field 952."""
    copies = []
    for item in record.get_fields("952"):
        withdrawn, lost = (next(iter(_subfields(item, code)), "0") for code in "01")
        status = Copy.WITHDRAWN if withdrawn != "0" else Copy.AVAILABLE if lost == "0" \
            else Copy.MISSING if lost == KOHA_MISSING else Copy.LOST
        copies.append((next(iter(_subfields(item, "p")), None), status))
    return copies


def to_text(record: Record) -> str:
    """The record as it is kept with the book. Its copies are left out, because they change here."""
    record.remove_fields("952", "999")
    return record_to_xml(record, namespace=True).decode("utf-8")


# ── Writing ───────────────────────────────────────────────────────────────────

def _field(tag: str, indicators: str, **values: Optional[str]) -> Optional[Field]:
    subfields = [Subfield(code.strip("_"), str(value)) for code, value in values.items() if value]
    return Field(tag, Indicators(*indicators), subfields) if subfields else None


def _replace(record: Record, tags: tuple[str, ...], *fields: Optional[Field]) -> None:
    record.remove_fields(*tags)
    record.add_ordered_field(*filter(None, fields))


def _write_in_both_scripts(record: Record, tag: str, link: str, old_tags: tuple[str, ...], indicators: str,
                           text: Optional[str], other: Optional[str]) -> None:
    for field in record.get_fields("880"):
        if (field.get("6") or "").startswith(old_tags):
            record.remove_field(field)
    _replace(record, old_tags, _field(tag, indicators, _6=f"880-{link}" if text and other else None, a=text))
    if other:
        script = "/(3/r" if is_urdu_script(other) else ""
        record.add_field(_field("880", indicators, _6=f"{tag}-{link}{script}", a=other))


def _fixed_data(book: Book, old: str) -> str:
    """Field 008: positions in a line of 40 letters say when, where and in which language."""
    old = old if len(old) == 40 else f"{book.created_at or datetime.utcnow():%y%m%d}" + "n" + " " * 8 + "xx " + " " * 22
    if book.year:
        old = old[:6] + f"s{book.year:04}    " + old[15:]
    if any(word in PLACES_IN_PAKISTAN for word in words(book.place)):
        old = old[:15] + "pk " + old[18:]
    return old[:35] + language_code(book.language) + old[38:]


def record_of(book: Book) -> Record:
    """The standard record of a book, with its copies in the way Koha and PakCat read them."""
    if book.marc:
        [record] = parse_xml_to_array(io.StringIO(book.marc))
        before = details_of(record)
    else:
        record, before = Record(), {}
    now = {name: getattr(book, name) for name in (
        "title", "alt_title", "author", "alt_author", "genre", "keywords", "isbn", "place", "publisher", "year",
        "edition", "pages", "language", "call_number")}

    def changed(*names: str) -> bool:
        return any((now[name] or None) != before.get(name) for name in names)

    record.leader[5], record.leader[9] = "c" if book.marc else "n", "a"
    if not book.marc:
        record.leader[6], record.leader[7] = "a", "m"
        record.leader[18] = " "
    if changed("year", "place", "language") or "008" not in record:
        _replace(record, ("008", "041"), Field("008", data=_fixed_data(book, record["008"].data if "008" in record else "")))
    if "040" not in record:
        record.add_ordered_field(_field("040", "  ", a=settings.LIBRARY_CODE, b="eng", c=settings.LIBRARY_CODE))
    if changed("isbn"):
        _replace(record, ("020",), _field("020", "  ", a=book.isbn))
    if changed("call_number"):
        dewey = DEWEY.match(book.call_number or "")
        _replace(record, ("082", "092", "099", "090"), _field("082", "04", a=dewey[1], b=dewey[2]) if dewey
                 else _field("099", "  ", a=book.call_number))
    if changed("author", "alt_author"):
        author = None if book.author == UNKNOWN_AUTHOR else book.author
        _write_in_both_scripts(record, "100", "02", ("100", "110", "111"), "1 ", author, book.alt_author)
    if changed("title", "alt_title"):
        _write_in_both_scripts(record, "245", "01", ("245",), "10" if "100" in record else "00", book.title, book.alt_title)
    if changed("edition"):
        _replace(record, ("250",), _field("250", "  ", a=book.edition))
    if changed("place", "publisher", "year"):
        _replace(record, ("260", "264"), _field("264", " 1", a=book.place, b=book.publisher, c=book.year))
    if changed("pages"):
        _replace(record, ("300",), _field("300", "  ", a=book.pages))
    if changed("genre", "keywords"):
        _replace(record, ("600", "610", "650", "651", "653"), _field("650", " 4", a=book.genre),
                 *(_field("653", "  ", a=word.strip()) for word in re.split(r"[,;،]", book.keywords or "") if word.strip()))

    _replace(record, ("942", "952"), _field("942", "  ", _2="ddc", c="BK"), *(
        _field("952", "  ", _0="1" if copy.status == Copy.WITHDRAWN else "0",
               _1={Copy.LOST: KOHA_LOST, Copy.MISSING: KOHA_MISSING}.get(copy.status, "0"),
               _2="ddc", a=settings.LIBRARY_CODE, b=settings.LIBRARY_CODE, d=f"{copy.added_at:%Y-%m-%d}",
               g=book.price, o=book.call_number, p=copy.accession_no, v=book.price, y="BK")
        for copy in book.copies
    ))
    return record


UNKNOWN_AUTHOR = "Unknown"


def to_file(records: Iterator[Record], as_xml: bool) -> bytes:
    if not as_xml:
        return b"".join(record.as_marc() for record in records)
    body = "\n".join(record_to_xml(record).decode("utf-8") for record in records)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<collection xmlns="http://www.loc.gov/MARC21/slim">\n{body}\n'
            "</collection>\n").encode("utf-8")
