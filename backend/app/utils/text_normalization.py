"""Deterministic Unicode and Vietnamese text normalization for search indexing."""

from __future__ import annotations

import re
import unicodedata

_WORD_TOKEN_RE = re.compile(r"[^\W_]+")


def normalize_search_text(value: str | None) -> str:
    """Fold case, NFC/NFD accents, Vietnamese đ/Đ, punctuation, and extra spaces."""

    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value.casefold()).replace("đ", "d")
    unaccented = "".join(
        character for character in decomposed if not unicodedata.combining(character)
    )
    return " ".join(_WORD_TOKEN_RE.findall(unaccented))


def normalize_optional_search_text(value: str | None) -> str | None:
    """Normalize nullable text while preserving SQL NULL for missing fields."""

    if value is None:
        return None
    return normalize_search_text(value)


def dress_query_phrases(query: str) -> tuple[str, ...]:
    """Vietnamese product names for a fitted dress, with the queried name first."""
    phrases = ("váy body", "đầm body", "váy ôm", "đầm ôm")
    words = " ".join(_WORD_TOKEN_RE.findall(unicodedata.normalize("NFC", query.casefold())))
    if words == normalize_search_text(words):
        phrases = tuple(normalize_search_text(p) for p in phrases)
    for phrase in phrases:
        if f" {phrase} " in f" {words} ":
            return (phrase, *(p for p in phrases if p != phrase))
    return ()
