"""Canonical status-aware UTC calendar duration for source-backed advertisements."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta


def compute_verified_running_days(
    *,
    status: str,
    start_date: date | None,
    end_date: date | None,
    as_of: datetime,
    status_observed_at: datetime | None,
    status_freshness_seconds: int = 86_400,
) -> int | None:
    """Return inclusive days only when status and source dates establish a valid span."""

    if as_of.tzinfo is None or as_of.utcoffset() is None or status_freshness_seconds < 1:
        return None
    if start_date is None:
        return None
    as_of_utc = as_of.astimezone(UTC)
    utc_today = as_of_utc.date()
    if start_date > utc_today or (end_date is not None and end_date < start_date):
        return None

    normalized_status = status.strip().casefold() if isinstance(status, str) else "unknown"
    if normalized_status == "active":
        if status_observed_at is None or status_observed_at.tzinfo is None or status_observed_at.utcoffset() is None:
            return None
        status_age = as_of_utc - status_observed_at.astimezone(UTC)
        if status_age < timedelta(0) or status_age > timedelta(seconds=status_freshness_seconds):
            return None
        return (utc_today - start_date).days + 1

    if normalized_status != "inactive" or end_date is None or end_date > utc_today:
        return None
    return (end_date - start_date).days + 1
