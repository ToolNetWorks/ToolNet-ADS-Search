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
    phrases: tuple[str, ...] = ("váy body", "đầm body", "váy ôm", "đầm ôm")
    words = " ".join(_WORD_TOKEN_RE.findall(unicodedata.normalize("NFC", query.casefold())))
    if words == normalize_search_text(words):
        phrases = tuple(normalize_search_text(p) for p in phrases)
    for phrase in phrases:
        if f" {phrase} " in f" {words} ":
            return (phrase, *(p for p in phrases if p != phrase))
    return ()


# Product nouns only. Material, audience and other qualifiers belong to the query.
_PRODUCT_NOUNS = (
    ("ví", "bóp"),
    ("ba lô", "balo"),
    ("quần jean", "quần jeans", "quần bò"),
)


def product_noun_queries(query: str) -> tuple[str, ...]:
    """Return complete alternative names, retaining word boundaries and qualifiers."""
    words = " ".join(_WORD_TOKEN_RE.findall(unicodedata.normalize("NFC", query.casefold())))
    folded = words == normalize_search_text(words)
    for family in _PRODUCT_NOUNS:
        for noun in family:
            surface = normalize_search_text(noun) if folded else noun
            if words != surface and not words.startswith(surface + " "):
                continue
            suffix = words[len(surface):]
            return tuple(name + suffix for name in (noun, *(n for n in family if n != noun)))
    return ()


def product_query_variants(query: str) -> tuple[str, ...]:
    """Index and retrieve the same synonyms that Search can verify in ad copy."""
    variants = product_noun_queries(query)
    if variants:
        if normalize_search_text(query) == " ".join(_WORD_TOKEN_RE.findall(query.casefold())):
            return tuple(normalize_search_text(name) for name in variants)
        return variants
    family = dress_query_phrases(query)
    if not family:
        return ()
    words = " ".join(_WORD_TOKEN_RE.findall(unicodedata.normalize("NFC", query.casefold())))
    return tuple(f" {words} ".replace(f" {family[0]} ", f" {name} ", 1).strip() for name in family)
