"""Small deterministic date helpers for source-provided calendar values."""

from __future__ import annotations

from datetime import UTC, date, datetime


def parse_source_calendar_date(value: str | None) -> date | None:
    """Parse a date or an aware timestamp, deriving timestamps in UTC only."""

    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    try:
        if len(candidate) == 10:
            return date.fromisoformat(candidate)
        timestamp = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        return None
    return timestamp.astimezone(UTC).date()
