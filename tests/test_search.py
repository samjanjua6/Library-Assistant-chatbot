"""Searching the catalogue with more than one word."""
from __future__ import annotations

import json
import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

import pytest

from app.core.database import Base, SessionLocal, engine
from app.library.model import Book
from app.library.service import MAX_SEARCH_RESULTS, SearchBooksArgs, matching_books, search_books


@pytest.fixture(autouse=True)
def catalogue():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.add_all([
            Book(title="Dune", author="Frank Herbert", genre="Sci-Fi", isbn="978-0-441-17271-9"),
            Book(title="A Biography of Frank Herbert", author="Tim O'Reilly", genre="Biography", keywords="dune"),
            Book(title="Murder on the Orient Express", author="Agatha Christie", genre="Mystery"),
            Book(title="It", author="Stephen King", genre="Horror"),
            Book(title="100% Cotton_Wool", author="C++ Fan"),
        ])
        db.commit()
    yield
    Base.metadata.drop_all(bind=engine)


def _search(text):
    return json.loads(search_books(SearchBooksArgs(query=text)))


def _titles(text):
    return [book["title"] for book in _search(text).get("results", [])]


@pytest.mark.parametrize("text", ["Dune Frank Herbert", "dune by herbert", "the book Dune, by Herbert!"])
def test_words_may_come_from_different_details_with_the_best_match_first(text):
    assert _titles(text) == ["Dune", "A Biography of Frank Herbert"]


@pytest.mark.parametrize("text, title", [
    ("sci fi", "Dune"), ("978-0-441-17271-9", "Dune"), ("it by stephen king", "It"), ("IT", "It"),
    ("orient express christie", "Murder on the Orient Express"), ("c++", "100% Cotton_Wool"),
])
def test_finds(text, title):
    assert title in _titles(text)


def test_closest_books_are_offered_when_nothing_matches_every_word():
    found = _search("mystery novels")
    assert [book["title"] for book in found["results"]] == ["Murder on the Orient Express"]
    assert "closest" in found["message"]


def test_special_characters_are_ordinary_text():
    assert _titles("%") == ["100% Cotton_Wool"]
    assert _search("zzz").get("status") == "no_results"
    with SessionLocal() as db:
        assert [book.title for book in matching_books(db, "_")] == ["100% Cotton_Wool"]


def test_long_results_are_cut_and_say_so():
    with SessionLocal() as db:
        db.add_all(Book(title=f"Atlas {i}", author="Someone") for i in range(100))
        db.commit()
    found = _search("atlas")
    assert (len(found["results"]), found["total"]) == (MAX_SEARCH_RESULTS, 100)
    assert "20 of 100" in found["message"]
    assert len(_search("")["results"]) == MAX_SEARCH_RESULTS
