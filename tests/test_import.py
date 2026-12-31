"""Standard library records (MARC 21), bringing in existing books, and Urdu."""
from __future__ import annotations

import io
import json
import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import openpyxl
import pytest
from fastapi.testclient import TestClient
from pymarc import Field, Indicators, MARCReader, Record, Subfield
from pymarc.marcxml import parse_xml_to_array

from app.core.database import Base, SessionLocal, engine
from app.core.deps import get_current_admin_user, get_current_user
from app.library import marc, printing
from app.library.circulation import upgrade_library
from app.library.model import Book, Copy, Hold
from app.library.service import SearchBooksArgs, search_books
from app.library.text import plain
from app.main import app
from app.users.model import User

client = TestClient(app)
DESK = "/api/library/desk"

# From the catalogue of the Library of Congress, with a price and a series note added to check that they survive
BANG_I_DARA = """<record xmlns="http://www.loc.gov/MARC21/slim">
  <leader>00716cam a22002533  4500</leader>
  <controlfield tag="001">14952227</controlfield>
  <controlfield tag="008">070803s1949    xx            000 1 urdr </controlfield>
  <datafield tag="010" ind1=" " ind2=" "><subfield code="a">   76985797 </subfield></datafield>
  <datafield tag="050" ind1="0" ind2="0"><subfield code="a">PK2199.I65</subfield><subfield code="b">B3 1949</subfield></datafield>
  <datafield tag="100" ind1="1" ind2=" "><subfield code="6">880-02</subfield><subfield code="a">Iqbal, Muhammad,</subfield><subfield code="c">Sir, 1877-1938.</subfield></datafield>
  <datafield tag="245" ind1="1" ind2="0"><subfield code="6">880-01</subfield><subfield code="a">Bāng-i darā /</subfield><subfield code="c">Iqbāl.</subfield></datafield>
  <datafield tag="260" ind1=" " ind2=" "><subfield code="a">Lāhaur :</subfield><subfield code="b">Shaik̲h̲ G̲h̲ulām ʻAlī,</subfield><subfield code="c">c1949.</subfield></datafield>
  <datafield tag="300" ind1=" " ind2=" "><subfield code="a">16, 336 p. ;</subfield><subfield code="c">21 cm.</subfield></datafield>
  <datafield tag="500" ind1=" " ind2=" "><subfield code="a">In Urdu</subfield></datafield>
  <datafield tag="650" ind1=" " ind2="0"><subfield code="a">Urdu poetry</subfield><subfield code="y">20th century.</subfield></datafield>
  <datafield tag="880" ind1="1" ind2="0"><subfield code="6">245-01/(3/r</subfield><subfield code="a">بانگ درا /</subfield></datafield>
  <datafield tag="880" ind1="1" ind2=" "><subfield code="6">100-02/(3/r</subfield><subfield code="a">اقبال، محمد</subfield></datafield>
</record>"""


@pytest.fixture(autouse=True)
def library():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.add(User(username="admin", email="admin@example.com", is_admin=True))
        db.commit()
        upgrade_library(db)

    def signed_in():
        with SessionLocal() as db:
            return db.get(User, 1)

    app.dependency_overrides[get_current_admin_user] = app.dependency_overrides[get_current_user] = signed_in
    yield
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def _import(data, name="books.csv", save=True, columns=None, status=200):
    body = {"save": str(save).lower(), **({"columns": json.dumps(columns)} if columns else {})}
    res = client.post(f"{DESK}/import", files={"file": (name, data)}, data=body)
    assert res.status_code == status, res.text
    return res.json()


def _csv(*lines):
    return "\n".join(lines).encode("utf-8-sig")


def _excel(*rows):
    workbook, out = openpyxl.Workbook(), io.BytesIO()
    for row in rows:
        workbook.active.append(row)
    workbook.save(out)
    return out.getvalue()


def _books():
    with SessionLocal() as db:
        return {book.title: {
            "author": book.author, "copies": {c.accession_no: c.status for c in book.copies}, "year": book.year,
            "total": book.total_copies, "available": book.available_copies, "price": book.price and float(book.price),
            "call_number": book.call_number, "language": book.language, "alt_title": book.alt_title,
        } for book in db.query(Book)}


def _titles(text):
    return [book["title"] for book in json.loads(search_books(SearchBooksArgs(query=text))).get("results", [])]


# ── Spreadsheets ──────────────────────────────────────────────────────────────

REGISTER = [
    ["Government College Library, Lahore"],
    [],
    ["S.No", "Acc. No.", "Title of Book", "Author", "Class No.", "Author Mark", "Publisher", "Year", "Vol.", "Price", "Status", "زبان"],
    [1, 101, "بانگِ درا", "علامہ اقبال", 891.4391, "IQB", "Sheikh Ghulam Ali", "۱۹۹۸", None, "Rs. 1,250/-", None, "اردو"],
    [2, 102, "بانگ درا", "علامہ اقبال", 891.4391, "IQB", "Sheikh Ghulam Ali", 1998, None, "Rs. 1,250/-", "Lost", "اردو"],
    [3, "103-105", "Pakistan Studies", "Rabbani", 954.91, None, None, 2019.0, None, None, None, "English"],
    [4, 106, "Tarikh-e-Pakistan", None, None, None, None, "1419ھ", "Vol. 1", None, None, "Urdu"],
    [5, 107, "Tarikh-e-Pakistan", None, None, None, None, None, 2, None, None, "Urdu"],
    [6, "GC-77", "Physics", "Halliday"],
    [7, 101, "Chemistry", "Ebbing"],
    [8, 109, None, "No title"],
]


def test_accession_register_from_excel():
    told = _import(_excel(*REGISTER), "register.xlsx", save=False)
    assert _books() == {}  # nothing is added before it was confirmed
    assert (told["rows"], told["new_titles"], told["new_copies"], told["left_out"]) == (8, 5, 8, 2)

    done = _import(_excel(*REGISTER), "register.xlsx")
    assert (done["new_titles"], done["new_copies"], done["new_numbers"]) == (5, 8, [108, 108])
    books = _books()
    dara = books["بانگِ درا"]  # two lines of the register, one title
    assert dara["copies"] == {101: "available", 102: "lost"} and (dara["total"], dara["available"]) == (1, 1)
    assert (dara["year"], dara["price"], dara["call_number"], dara["language"]) == (1998, 1250.0, "891.4391 IQB", "Urdu")
    assert list(books["Pakistan Studies"]["copies"]) == [103, 104, 105]
    assert {"Tarikh-e-Pakistan (Vol. 1)", "Tarikh-e-Pakistan (Vol. 2)"} < set(books)
    assert books["Tarikh-e-Pakistan (Vol. 1)"]["author"] == "Unknown"
    assert list(books["Physics"]["copies"]) == [108]  # GC-77 cannot be scanned here
    assert "Chemistry" not in books

    problems = {p["line"]: p["text"] for p in done["problems"]}
    assert "1419" in problems[7] and "GC-77" in problems[9] and "101 already" in problems[10] and "no title" in problems[11]


def test_bringing_in_the_same_file_again_adds_nothing():
    plain_list = _csv("Title,Author,Copies", "Dune,Frank Herbert,3")
    for data, name in ((_excel(*REGISTER), "register.xlsx"), (plain_list, "list.csv")):
        _import(data, name)
        before = _books()
        again = _import(data, name)
        assert (again["new_titles"], again["new_copies"]) == (0, 0) and again["already_here"] >= 3
        assert _books() == before


def test_new_copies_of_a_known_title_go_to_who_is_waiting():
    _import(_csv("Accession No,Title,Author,Status", "1,Dune,Frank Herbert,lost"))
    with SessionLocal() as db:
        db.add(Hold(book_id=1, user_id=1))
        db.commit()
    done = _import(_csv("Accession No,Title,Author", "2,DUNE,frank herbert"))
    assert (done["new_titles"], done["new_copies"]) == (0, 1)
    assert _books()["Dune"]["copies"] == {1: "lost", 2: "on_hold"}


def test_columns_can_be_chosen_by_hand():
    data = _csv("Naam;Likhari;X", "Dune;Frank Herbert;7")
    told = _import(data, save=False)
    assert told["needs_title"] and [c["heading"] for c in told["columns"]] == ["Naam", "Likhari", "X"]
    assert "column holds the title" in _import(data, status=400)["detail"]
    _import(data, columns=["title", "author", "accession_no"])
    assert _books()["Dune"]["copies"] == {7: "available"}
    assert "Two columns" in _import(data, columns=["title", "title", ""], status=400)["detail"]
    assert "do not belong" in _import(data, columns=["title"], status=400)["detail"]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1256"])
def test_urdu_csv_files_in_every_encoding_excel_writes(encoding):
    text = "عنوان,مصنف\nدیوان غالب,مرزا غالب\n"
    if encoding == "cp1256":
        text = text.replace("ی", "ي")  # it has no Urdu ye, so Excel files in it have the Arabic one
    _import(text.encode(encoding))
    assert _titles("دیوان") and list(_books().values())[0]["author"] == "مرزا غالب"


@pytest.mark.parametrize("name, data, says", [
    ("a.xls", b"x", "old kind"), ("a.pdf", b"x", "Choose an Excel"), ("a.xlsx", b"x", "cannot be opened"),
    ("a.csv", b"", "empty"), ("a.mrc", b"nonsense", "MARC 21"), ("a.xml", b"<html>", "MARC 21"), ("a.xml", b"<a></a>", "MARC 21"),
])
def test_wrong_files_are_explained(name, data, says):
    assert says in _import(data, name, status=400)["detail"]


def test_template_can_be_filled_in_and_brought_in():
    res = client.get(f"{DESK}/import/template")
    done = _import(res.content, "books.xlsx")
    assert (done["new_titles"], done["new_copies"], done["problem_count"]) == (2, 4, 0)
    assert _books()["بانگ درا"]["alt_title"] == "Bang-e-Dara"


def test_large_catalogue():
    rows = 20_000
    data = _csv("Accession No,Title,Author", *(f"{i},Book {i // 2},Author {i % 50 // 2}" for i in range(1, rows + 1)))
    assert _import(data)["new_copies"] == rows


# ── Standard records ──────────────────────────────────────────────────────────

def _export(form="mrc", **params):
    res = client.get(f"{DESK}/export", params={"format": form, **params})
    assert res.status_code == 200
    return list(MARCReader(res.content)) if form == "mrc" else parse_xml_to_array(io.BytesIO(res.content))


def test_record_of_the_library_of_congress():
    done = _import(BANG_I_DARA.encode(), "loc.xml")
    assert (done["new_titles"], done["new_copies"]) == (1, 1)
    with SessionLocal() as db:
        book = db.query(Book).one()
        assert (book.title, book.alt_title) == ("Bāng-i darā", "بانگ درا")
        assert (book.author, book.alt_author) == ("Iqbal, Muhammad, Sir, 1877-1938", "اقبال، محمد")
        assert marc._clean("Ba\u0304ng-i dara\u0304.") == "B\u0101ng-i dar\u0101"  # accents that are typed separately
        assert (book.place, book.year, book.pages, book.language) == ("Lāhaur", 1949, "16, 336 p.", "Urdu")
        assert book.genre == "Urdu poetry - 20th century" and book.call_number == "PK2199.I65 B3 1949"


@pytest.mark.parametrize("form", ["mrc", "xml"])
def test_nothing_of_a_standard_record_is_lost(form):
    _import(BANG_I_DARA.encode(), "loc.xml")
    [out] = _export(form)
    [original] = parse_xml_to_array(io.BytesIO(BANG_I_DARA.encode()))
    kept = [str(field) for field in out.fields if field.tag not in ("040", "942", "952")]
    assert kept == [str(field) for field in original.fields]
    assert (out["952"]["p"], out["952"]["o"]) == ("1", "PK2199.I65 B3 1949")


def test_changes_made_here_are_in_the_exported_record():
    _import(BANG_I_DARA.encode(), "loc.xml")
    book = client.get(f"{DESK}/books/1").json()
    client.put(f"{DESK}/books/1", json={**book, "title": "Bang-e-Dara", "year": 1950, "call_number": "891.4391 IQB"})
    [out] = _export()
    assert out["245"]["a"] == "Bang-e-Dara" and out["264"]["c"] == "1950" and "260" not in out
    assert out["008"].data[7:11] == "1950" and out["008"].data[35:38] == "urd"
    assert (out["082"]["a"], out["082"]["b"]) == ("891.4391", "IQB")
    assert out["500"]["a"] == "In Urdu" and out["100"]["c"] == "Sir, 1877-1938."
    assert {f["6"]: f["a"] for f in out.get_fields("880")}["245-01/(3/r"] == "بانگ درا"


def test_own_books_make_the_same_trip_to_koha_and_back():
    _import(client.get(f"{DESK}/import/template").content, "books.xlsx")
    _import(_csv("Accession No,Title,Author,Status,Place,Language", "9,Old Book,Anon,missing,Quetta,Balochi", "10,Old Book,Anon,withdrawn,Quetta,Balochi"))
    before = _books()
    files = {form: client.get(f"{DESK}/export", params={"format": form}).content for form in ("mrc", "xml")}
    [quetta] = [r for r in _export() if r["245"]["a"] == "Old Book"]
    assert quetta["008"].data[15:18] == "pk " and quetta["008"].data[35:38] == "bal" and len(quetta["008"].data) == 40
    for form, data in files.items():
        with SessionLocal() as db:
            db.query(Copy).delete()
            db.query(Book).delete()
            db.commit()
        _import(data, f"catalogue.{form}")
        assert _books() == before


def test_file_that_does_not_say_it_is_utf8():
    record = Record()
    record.add_field(Field("245", Indicators("0", "0"), [Subfield("a", "کلیات اقبال")]))
    data = bytearray(record.as_marc())
    data[9:10] = b" "
    _import(bytes(data), "koha.mrc")
    assert "کلیات اقبال" in _books()


def test_one_book_can_be_exported():
    _import(client.get(f"{DESK}/import/template").content, "books.xlsx")
    assert [r["245"]["a"] for r in _export(book_id=2)] == ["Pakistan Studies"]


# ── Urdu ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "بانگ درا", "بانگِ درا", "bang e dara", "Bang-i Darā", "bang-e-dara iqbal", "اقبال", "علامہ اقبال کی کتابیں", "allama iqbal"])
def test_urdu_books_are_found_in_both_scripts(text):
    _import(client.get(f"{DESK}/import/template").content, "books.xlsx")
    assert _titles(text) == ["بانگ درا"]


def test_letters_of_an_arabic_keyboard_find_urdu_words():
    _import("عنوان\nاردو کی پہلی کتاب\nقرآن مجید\n".encode())
    assert _titles("كي پهلي") == ["اردو کی پہلی کتاب"]
    assert _titles("قران") == ["قرآن مجید"]
    assert plain("۱۲۳ Qurʼān") == "123 quran"


def test_books_from_before_can_be_searched_after_the_upgrade():
    with SessionLocal() as db:
        db.add(Book(title="Dune", author="Frank Herbert"))
        db.commit()
        db.query(Book).update({"search_text": None, "search_title": None})
        db.commit()
        assert _titles("dune") == []
        upgrade_library(db)
    assert _titles("dune") == ["Dune"]


def test_search_follows_changes():
    _import(_csv("Title,Author", "Dune,Frank Herbert"))
    client.put(f"{DESK}/books/1", json={"title": "Emma", "author": "Jane Austen"})
    assert _titles("dune") == [] and _titles("emma") == ["Emma"]


def test_assistant_reads_urdu_as_urdu():
    _import("عنوان\nدیوان غالب\n".encode())
    assert "دیوان غالب" in search_books(SearchBooksArgs(query="غالب"))


def test_urdu_is_printed_on_labels_and_cards(monkeypatch):
    drawn = []
    original = printing.Canvas.drawCentredString
    monkeypatch.setattr(printing.Canvas, "drawCentredString", lambda self, x, y, text, **k: (drawn.append((self._fontname, text)), original(self, x, y, text, **k))[1])
    _import("Accession No,Title,Author\n1,بانگ درا,اقبال\n2,Dune,Herbert\n".encode())
    assert client.get(f"{DESK}/labels?numbers=1-2").content.startswith(b"%PDF")
    fonts = {font for font, text in drawn if text == "Dune"}, {font for font, text in drawn if "\ufe8e" in text}
    assert fonts == ({"Helvetica"}, {"UrduRegular"})  # \ufe8e is an Alef that is joined to the letter before it


def test_languages():
    assert [marc.language_name(t) for t in ("urd", "اردو", "URDU", "Pushto", "Shina", "", None)] == ["Urdu", "Urdu", "Urdu", "Pashto", "Shina", None, None]
    assert [marc.language_code(t) for t in ("Saraiki", "سندھی", "Shina", None)] == ["lah", "snd", "und", "und"]
