"""Currency precision rules and finite Decimal guards for Campaign Budget Planner V2."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

# ISO-4217 zero-decimal currencies (e.g., VND, JPY, KRW)
_ZERO_DECIMAL_CURRENCIES: frozenset[str] = frozenset(
    {
        "BIF",
        "CLP",
        "DJF",
        "GNF",
        "ISK",
        "JPY",
        "KMF",
        "KRW",
        "PYG",
        "RWF",
        "UGX",
        "VND",
        "VUV",
        "XAF",
        "XOF",
        "XPF",
    }
)

# ISO-4217 three-decimal currencies
_THREE_DECIMAL_CURRENCIES: frozenset[str] = frozenset(
    {"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"}
)

MAX_SUPPORTED_AMOUNT = Decimal("999999999999999999.999999")
RATE_QUANTUM = Decimal("0.000001")
COUNT_QUANTUM = Decimal(1)


def currency_quantum(currency: str | None) -> Decimal:
    """Return final output rounding quantum for an ISO-4217 currency code."""
    if currency is None:
        return Decimal("0.01")
    code = currency.strip().upper()
    if code in _ZERO_DECIMAL_CURRENCIES:
        return Decimal(1)
    if code in _THREE_DECIMAL_CURRENCIES:
        return Decimal("0.001")
    return Decimal("0.01")


def round_currency(value: Decimal, currency: str | None) -> Decimal:
    """Round a monetary Decimal at the final output boundary using currency precision."""
    return value.quantize(currency_quantum(currency), rounding=ROUND_HALF_UP)


def round_count(value: Decimal) -> Decimal:
    """Round derived count metrics (impressions, reach, clicks, conversations) at final output."""
    return value.quantize(COUNT_QUANTUM, rounding=ROUND_HALF_UP)


def round_rate(value: Decimal) -> Decimal:
    """Round dimensionless rates/ratios (CTR, CVR, Frequency) at final output."""
    return value.quantize(RATE_QUANTUM, rounding=ROUND_HALF_UP)


def ensure_finite_decimal(raw: Any, *, field_name: str) -> Decimal:
    """Convert strict numeric inputs (never bool or Python float) into a finite Decimal."""
    if isinstance(raw, bool):
        raise TypeError(f"{field_name} cannot be a boolean.")
    if isinstance(raw, float):
        raise TypeError(f"{field_name} cannot use float in financial calculations; use Decimal, int, or numeric string.")
    if isinstance(raw, Decimal):
        val = raw
    elif isinstance(raw, (int, str)):
        val = Decimal(str(raw).strip())
    else:
        raise TypeError(f"{field_name} must be Decimal, int, or numeric string.")
    if not val.is_finite():
        raise ValueError(f"{field_name} must be finite (NaN/Infinity rejected).")
    return val
