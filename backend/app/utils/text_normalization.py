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
