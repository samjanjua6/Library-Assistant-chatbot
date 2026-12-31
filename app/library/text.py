"""Comparing words the way people do: without accents, capitals or the many ways to type one Urdu letter."""
from __future__ import annotations

import re
import unicodedata

# Arabic keyboards write some letters differently from Urdu ones, and they look the same on screen
_SAME_LETTERS = str.maketrans({
    "ي": "ی", "ى": "ی", "ې": "ی", "ۍ": "ی", "ك": "ک", "ڪ": "ک", "ه": "ہ", "ة": "ہ", "ۃ": "ہ", "ۀ": "ہ", "ە": "ہ",
    # Apostrophes: Qur'an, Qurʼān and Quran are one word
    **dict.fromkeys("'’‘ʼʻʿʾ`´", ""),
})
_ARABIC_SCRIPT = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]")


def plain(text: str | None) -> str:
    """The text as it is stored for searching: 'Bāng-i Darā' becomes 'bang-i dara', and بانگِ becomes بانگ."""
    letters = []
    for letter in unicodedata.normalize("NFKD", text or ""):
        kind = unicodedata.category(letter)
        if kind == "Nd":
            letters.append(str(unicodedata.decimal(letter)))
        elif kind not in ("Mn", "Cf") and letter != "ـ":  # vowel marks, invisible joiners, stretched letters
            letters.append(letter)
    return "".join(letters).translate(_SAME_LETTERS).lower()


def words(text: str | None) -> list[str]:
    return re.findall(r"[\w+#]+", plain(text))


def western_digits(text: str) -> str:
    """۱۹۹۸ becomes 1998."""
    return "".join(str(unicodedata.decimal(c)) if unicodedata.category(c) == "Nd" else c for c in text)


def is_urdu_script(text: str | None) -> bool:
    """Whether the text uses the letters of Urdu, Arabic, Persian, Sindhi or Pashto."""
    return bool(_ARABIC_SCRIPT.search(text or ""))
