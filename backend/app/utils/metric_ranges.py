"""Bounded parsing for provider-supplied metric text.

The ADS API returns several metrics as display strings (for example
``"1K - 5K"`` or ``"$100 - $250"``).  This module only translates those
strings into conservative numeric ranges.  It never invents a value and
returns ``None`` when the format is ambiguous.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

_RANGE_SEPARATOR = re.compile(r"\s*(?:-|–|—|\bto\b)\s*", re.IGNORECASE)
_NUMBER_TOKEN = re.compile(
    r"(?P<prefix>[<>]|less than|more than|under|over)?\s*"
    r"(?P<number>\d[\d.,]*)\s*"
    r"(?P<suffix>k|m|b|nghìn|triệu|tỷ)?",
    re.IGNORECASE,
)
_CURRENCY_PATTERN = re.compile(r"(?P<symbol>[$€£¥₩₫])|(?P<code>\b[A-Z]{3}\b)")
_MULTIPLIERS = {
    "k": Decimal(1_000),
    "m": Decimal(1_000_000),
    "b": Decimal(1_000_000_000),
    "nghìn": Decimal(1_000),
    "triệu": Decimal(1_000_000),
    "tỷ": Decimal(1_000_000_000),
}
_CURRENCY_SYMBOLS = {
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
    "₩": "KRW",
    "₫": "VND",
}


def _clean_number(raw: str) -> Decimal | None:
    """Parse a number that may use comma/dot thousands separators or a suffix."""

    value = raw.strip()
    if not value:
        return None
    if value.count(",") and value.count("."):
        # The right-most separator is the decimal separator.
        if value.rfind(",") > value.rfind("."):
            value = value.replace(".", "").replace(",", ".")
        else:
            value = value.replace(",", "")
    elif value.count(","):
        parts = value.split(",")
        if all(len(part) == 3 for part in parts[1:]):
            value = "".join(parts)
        else:
            value = value.replace(",", ".")
    elif value.count("."):
        parts = value.split(".")
        if len(parts) > 2 and all(len(part) == 3 for part in parts[1:]):
            value = "".join(parts)
        elif len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3:
            # Ambiguous: "1.000" is one thousand in vi-VN and one in en-US.
            # Provider display strings are overwhelmingly thousand-separated.
            value = "".join(parts)
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _parse_token(token: str) -> tuple[Decimal | None, Decimal | None]:
    """Return ``(minimum, maximum)`` for one token, preserving open bounds."""

    text = token.strip()
    if not text:
        return None, None
    match = _NUMBER_TOKEN.fullmatch(text.removesuffix("+").strip())
    if match is None:
        return None, None
    number = _clean_number(match.group("number"))
    if number is None:
        return None, None
    suffix = (match.group("suffix") or "").casefold()
    if suffix:
        number *= _MULTIPLIERS.get(suffix, Decimal(1))
    prefix = (match.group("prefix") or "").casefold()
    if prefix in {"<", "less than", "under"}:
        return None, number
    if prefix in {">", "more than", "over"}:
        return number, None
    if text.rstrip().endswith("+"):
        return number, None
    return number, number


def _coerce_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _dict_bounds(value: dict[str, Any]) -> tuple[Any, Any] | None:
    for lower_key, upper_key in (
        ("lower_bound", "upper_bound"),
        ("lower", "upper"),
        ("min", "max"),
        ("low", "high"),
        ("minimum", "maximum"),
    ):
        if lower_key in value or upper_key in value:
            return value.get(lower_key), value.get(upper_key)
    if "value" in value:
        return value.get("value"), value.get("value")
    return None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, str):
        return _clean_number(value)
    return None


def parse_count_range(value: Any) -> tuple[int | None, int | None] | None:
    """Map a count/impressions display value to a non-negative integer range."""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict):
        if "impressions_text" in value:
            return parse_count_range(value.get("impressions_text"))
        bounds = _dict_bounds(value)
        if bounds is None:
            return None
        lower, upper = bounds
        lower_value, upper_value = _to_decimal(lower), _to_decimal(upper)
        if lower_value is None and upper_value is None:
            return None
        lower_int = int(lower_value) if lower_value is not None and lower_value >= 0 else None
        upper_int = int(upper_value) if upper_value is not None and upper_value >= 0 else None
        if lower_int is not None and upper_int is not None and upper_int < lower_int:
            return None
        return lower_int, upper_int
    if isinstance(value, (int, float, Decimal)):
        number = _to_decimal(value)
        if number is None or number < 0:
            return None
        return int(number), int(number)
    text = _coerce_text(value)
    if text is None:
        return None
    if text.startswith("-") or len(_RANGE_SEPARATOR.split(text)) > 2:
        return None
    lower_token, upper_token = _split_range(text)
    lower, upper = _parse_token(lower_token)
    if upper_token is not None:
        _, upper = _parse_token(upper_token)
        if lower is None or upper is None:
            return None
    lower_int = int(lower) if lower is not None and lower >= 0 else None
    upper_int = int(upper) if upper is not None and upper >= 0 else None
    if lower_int is not None and upper_int is not None and upper_int < lower_int:
        return None
    if lower_int is None and upper_int is None:
        return None
    return lower_int, upper_int


def parse_money_range(
    value: Any, default_currency: str | None = None
) -> tuple[Decimal | None, Decimal | None, str | None] | None:
    """Map a spend display value to Decimal bounds and a 3-letter currency."""

    if value is None or isinstance(value, bool):
        return None
    currency = _normalize_currency(default_currency)
    if isinstance(value, dict):
        if "spend_text" in value:
            return parse_money_range(value.get("spend_text"), default_currency)
        bounds = _dict_bounds(value)
        if bounds is None:
            return None
        lower, upper = bounds
        lower_value, upper_value = _to_decimal(lower), _to_decimal(upper)
        if lower_value is None and upper_value is None:
            return None
        return lower_value, upper_value, currency
    if isinstance(value, (int, float, Decimal)):
        number = _to_decimal(value)
        if number is None or number < 0:
            return None
        return number, number, currency
    text = _coerce_text(value)
    if text is None:
        return None
    detected = _detect_currency(text)
    if detected is not None:
        currency = detected
    cleaned = _CURRENCY_PATTERN.sub(" ", text)
    if cleaned.strip().startswith("-") or len(_RANGE_SEPARATOR.split(cleaned.strip())) > 2:
        return None
    lower_token, upper_token = _split_range(cleaned)
    lower, upper = _parse_token(lower_token)
    if upper_token is not None:
        _, upper = _parse_token(upper_token)
        if lower is None or upper is None:
            return None
    if lower is None and upper is None:
        return None
    if lower is not None and lower < 0:
        return None
    if upper is not None and upper < 0:
        return None
    if lower is not None and upper is not None and upper < lower:
        return None
    return lower, upper, currency


def parse_duration_seconds(value: Any) -> int | None:
    """Map a duration value to whole seconds; ambiguous formats stay unknown."""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict):
        for key in ("seconds", "duration_seconds", "total_active_time", "value"):
            if key in value:
                return parse_duration_seconds(value.get(key))
        return None
    if isinstance(value, (int, float, Decimal)):
        number = _to_decimal(value)
        if number is None or number < 0:
            return None
        return int(number)
    text = _coerce_text(value)
    if text is None:
        return None
    match = _NUMBER_TOKEN.search(text)
    if match is None:
        return None
    number = _clean_number(match.group("number"))
    if number is None:
        return None
    lowered = text.casefold()
    if "day" in lowered or "ngày" in lowered:
        number *= Decimal(86_400)
    elif "hour" in lowered or "giờ" in lowered:
        number *= Decimal(3_600)
    elif "minute" in lowered or "phút" in lowered:
        number *= Decimal(60)
    return int(number) if number >= 0 else None


def _split_range(text: str) -> tuple[str, str | None]:
    parts = [part for part in _RANGE_SEPARATOR.split(text.strip()) if part.strip()]
    if not parts:
        return text.strip(), None
    if len(parts) == 1:
        return parts[0], None
    return parts[0], parts[1]


def _normalize_currency(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip().upper()
    return candidate if len(candidate) == 3 and candidate.isalpha() else None


def _detect_currency(text: str) -> str | None:
    for match in _CURRENCY_PATTERN.finditer(text):
        symbol = match.group("symbol")
        if symbol:
            return _CURRENCY_SYMBOLS.get(symbol)
        code = match.group("code")
        if code:
            return code.upper()
    return None
