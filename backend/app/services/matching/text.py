"""Bounded lexical matching using Search Engine's Vietnamese normalization."""

import unicodedata

from backend.app.services.search.relevance import normalize_text

_UNKNOWN = (
    "unknown", "not sure", "not visible", "uncertain", "n a", "none", "null",
    "khong xac dinh", "chua xac dinh", "khong ro", "khong biet",
)


def normalize_label(value: str | None) -> str | None:
    normalized = normalize_text(value)
    if not normalized or any(
        normalized == marker or normalized.startswith(marker + " ")
        for marker in _UNKNOWN
    ):
        return None
    return normalized


def normalize_model(value: str | None) -> str | None:
    if normalize_label(value) is None:
        return None
    # Model punctuation/digits distinguish variants: AB-12 must not become AB12.
    assert value is not None
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def text_similarity(first: str | None, second: str | None) -> float | None:
    """Token Dice in [0, 100]; absent text has no score, not a zero score."""
    left, right = set(normalize_text(first).split()), set(normalize_text(second).split())
    if not left or not right:
        return None
    return 200 * len(left & right) / (len(left) + len(right))


def set_similarity(first: tuple[str, ...], second: tuple[str, ...]) -> float | None:
    if not first or not second:
        return None
    left, right = set(first), set(second)
    return 200 * len(left & right) / (len(left) + len(right))
