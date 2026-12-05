"""Deterministic advertisement running-duration calculator with UTC/timezone safety."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.app.services.analytics.history.exceptions import InvalidHistoryQueryError
from backend.app.services.analytics.history.schemas import RunningDurationAssessment
from backend.app.utils.running_duration import compute_verified_running_days


def resolve_report_date(
    as_of: datetime, *, timezone_name: str = "UTC"
) -> tuple[date, datetime, str]:
    """Validate aware timestamp + IANA timezone and return `(local_date, utc_dt, tz)`."""

    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise InvalidHistoryQueryError()

    tz_clean = timezone_name.strip() if isinstance(timezone_name, str) else ""
    if not tz_clean:
        raise InvalidHistoryQueryError()

    try:
        tz = ZoneInfo(tz_clean)
    except ZoneInfoNotFoundError:
        raise InvalidHistoryQueryError() from None

    utc_dt = as_of.astimezone(UTC)
    report_date = utc_dt.astimezone(tz).date()
    return report_date, utc_dt, tz_clean


def compute_running_duration(
    *,
    status: str,
    start_date: date | None,
    end_date: date | None,
    as_of: datetime,
    status_observed_at: datetime | None = None,
    status_freshness_seconds: int = 86_400,
    verified_active_dates: Sequence[date] = (),
    timezone_name: str = "UTC",
) -> RunningDurationAssessment:
    """Compute inclusive UTC duration from verified status and source dates."""

    del timezone_name  # Running-day calculations are defined in UTC.
    report_date, utc_as_of, tz_clean = resolve_report_date(as_of, timezone_name="UTC")
    if status_freshness_seconds < 1:
        raise InvalidHistoryQueryError()
    active_dates_sorted = sorted(
        {day for day in verified_active_dates if day <= report_date}
    )

    if start_date is None:
        return RunningDurationAssessment(
            running_days=None,
            calendar_span_days=None,
            confirmed_active_days=len(active_dates_sorted),
            is_continuous_verified=False,
            continuous_delivery_claimed=False,
            basis=None,
            start_date=None,
            end_date=end_date,
            report_cutoff_date=report_date,
            timezone_name=tz_clean,
            data_quality="insufficient_missing_start_date",
            note=(
                "Cannot determine running duration without a source-provided start_date; "
                "first_seen_at is never substituted for start_date."
            ),
        )

    if start_date > report_date:
        return RunningDurationAssessment(
            running_days=None,
            calendar_span_days=None,
            confirmed_active_days=0,
            is_continuous_verified=False,
            continuous_delivery_claimed=False,
            basis=None,
            start_date=start_date,
            end_date=end_date,
            report_cutoff_date=report_date,
            timezone_name=tz_clean,
            data_quality="invalid_future_start_date",
            note=(
                f"Source start_date ({start_date.isoformat()}) exceeds report cutoff date "
                f"({report_date.isoformat()}); duration is null."
            ),
        )

    if end_date is not None and end_date < start_date:
        return RunningDurationAssessment(
            running_days=None,
            calendar_span_days=None,
            confirmed_active_days=0,
            is_continuous_verified=False,
            continuous_delivery_claimed=False,
            basis=None,
            start_date=start_date,
            end_date=end_date,
            report_cutoff_date=report_date,
            timezone_name=tz_clean,
            data_quality="invalid_date_order",
            note="Source end_date precedes start_date; running duration is null.",
        )

    normalized_status = status.strip().casefold() if isinstance(status, str) else "unknown"

    if normalized_status == "active":
        running_days = compute_verified_running_days(
            status=normalized_status,
            start_date=start_date,
            end_date=end_date,
            as_of=utc_as_of,
            status_observed_at=status_observed_at,
            status_freshness_seconds=status_freshness_seconds,
        )
        if running_days is None:
            return _unverified_active_duration(
                start_date=start_date,
                end_date=end_date,
                report_date=report_date,
                tz_clean=tz_clean,
                active_dates_sorted=active_dates_sorted,
            )
        if status_observed_at is None:
            return _unverified_active_duration(
                start_date=start_date,
                end_date=end_date,
                report_date=report_date,
                tz_clean=tz_clean,
                active_dates_sorted=active_dates_sorted,
            )
        observed_utc = status_observed_at.astimezone(UTC)
        status_age = utc_as_of - observed_utc
        if status_age < timedelta(0) or status_age > timedelta(seconds=status_freshness_seconds):
            return _unverified_active_duration(
                start_date=start_date,
                end_date=end_date,
                report_date=report_date,
                tz_clean=tz_clean,
                active_dates_sorted=active_dates_sorted,
            )
        return _duration_for_active(
            start_date=start_date,
            end_date=end_date,
            report_date=report_date,
            tz_clean=tz_clean,
            active_dates_sorted=active_dates_sorted,
            running_days=running_days,
        )

    if normalized_status == "inactive":
        running_days = compute_verified_running_days(
            status=normalized_status,
            start_date=start_date,
            end_date=end_date,
            as_of=utc_as_of,
            status_observed_at=status_observed_at,
            status_freshness_seconds=status_freshness_seconds,
        )
        return _duration_for_inactive(
            start_date=start_date,
            end_date=end_date,
            report_date=report_date,
            tz_clean=tz_clean,
            active_dates_sorted=active_dates_sorted,
            running_days=running_days,
        )

    if normalized_status == "paused":
        return _duration_for_paused(
            start_date=start_date,
            end_date=end_date,
            report_date=report_date,
            tz_clean=tz_clean,
            active_dates_sorted=active_dates_sorted,
        )

    confirmed = sum(1 for day in active_dates_sorted if day >= start_date)
    return RunningDurationAssessment(
        running_days=None,
        calendar_span_days=None,
        confirmed_active_days=confirmed,
        is_continuous_verified=False,
        continuous_delivery_claimed=False,
        basis=None,
        start_date=start_date,
        end_date=end_date,
        report_cutoff_date=report_date,
        timezone_name=tz_clean,
        data_quality="unknown_status",
        note="Status is unknown; running duration is withheld until status evidence is available.",
    )


def _duration_for_active(
    *,
    start_date: date,
    end_date: date | None,
    report_date: date,
    tz_clean: str,
    active_dates_sorted: Sequence[date],
    running_days: int,
) -> RunningDurationAssessment:
    # A fresh source status confirms the ad is active now. Old stored end dates
    # are not used to truncate this verified ACTIVE period.
    span = running_days
    confirmed = sum(1 for day in active_dates_sorted if start_date <= day <= report_date)
    continuous = confirmed == span
    return RunningDurationAssessment(
        running_days=span,
        calendar_span_days=span,
        confirmed_active_days=confirmed,
        is_continuous_verified=continuous,
        continuous_delivery_claimed=continuous,
        basis="start_to_utc_today",
        start_date=start_date,
        end_date=end_date,
        report_cutoff_date=report_date,
        timezone_name=tz_clean,
        data_quality="verified",
        note=(
            "Fresh ACTIVE status verified; calendar span computed from start_date to current UTC date; "
            f"confirmed active on {confirmed} of {span} day(s)."
        ),
    )


def _unverified_active_duration(
    *,
    start_date: date,
    end_date: date | None,
    report_date: date,
    tz_clean: str,
    active_dates_sorted: Sequence[date],
) -> RunningDurationAssessment:
    # Calendar span is always computable from start_date to report_date (or end_date if earlier)
    # but running_days remains None since status is not verified fresh.
    if end_date is not None and end_date < report_date:
        span = (end_date - start_date).days + 1
    else:
        span = (report_date - start_date).days + 1
    confirmed = sum(1 for day in active_dates_sorted if start_date <= day <= report_date)
    return RunningDurationAssessment(
        running_days=None,
        calendar_span_days=span,
        confirmed_active_days=confirmed,
        is_continuous_verified=False,
        continuous_delivery_claimed=False,
        basis=None,
        start_date=start_date,
        end_date=end_date,
        report_cutoff_date=report_date,
        timezone_name=tz_clean,
        data_quality="stale_or_unverified_active_status",
        note="ACTIVE status is stale or lacks a recent source observation; running_days is null; calendar_span_days reflects schedule only.",
    )


def _duration_for_inactive(
    *,
    start_date: date,
    end_date: date | None,
    report_date: date,
    tz_clean: str,
    active_dates_sorted: Sequence[date],
    running_days: int | None,
) -> RunningDurationAssessment:
    if end_date is None:
        confirmed = sum(1 for day in active_dates_sorted if day >= start_date)
        return RunningDurationAssessment(
            running_days=None,
            calendar_span_days=None,
            confirmed_active_days=confirmed,
            is_continuous_verified=False,
            continuous_delivery_claimed=False,
            basis=None,
            start_date=start_date,
            end_date=None,
            report_cutoff_date=report_date,
            timezone_name=tz_clean,
            data_quality="insufficient_missing_end_date",
            note="Advertisement is inactive without a verified end_date; duration is null.",
        )

    if end_date > report_date or running_days is None:
        return RunningDurationAssessment(
            running_days=None,
            calendar_span_days=None,
            confirmed_active_days=0,
            is_continuous_verified=False,
            continuous_delivery_claimed=False,
            basis=None,
            start_date=start_date,
            end_date=end_date,
            report_cutoff_date=report_date,
            timezone_name=tz_clean,
            data_quality="invalid_future_end_date",
            note=(
                f"Inactive end_date ({end_date.isoformat()}) exceeds report cutoff date "
                f"({report_date.isoformat()}); duration is null."
            ),
        )

    span = running_days
    confirmed = sum(1 for day in active_dates_sorted if start_date <= day <= end_date)
    continuous = confirmed == span
    return RunningDurationAssessment(
        running_days=span,
        calendar_span_days=span,
        confirmed_active_days=confirmed,
        is_continuous_verified=continuous,
        continuous_delivery_claimed=continuous,
        basis="start_to_verified_end",
        start_date=start_date,
        end_date=end_date,
        report_cutoff_date=report_date,
        timezone_name=tz_clean,
        data_quality="verified",
        note=(
            "Inactive ad span bounded by start_date and verified end_date; "
            f"confirmed active on {confirmed} of {span} day(s)."
        ),
    )


def _duration_for_paused(
    *,
    start_date: date,
    end_date: date | None,
    report_date: date,
    tz_clean: str,
    active_dates_sorted: Sequence[date],
) -> RunningDurationAssessment:
    if end_date is not None and end_date > report_date:
        return RunningDurationAssessment(
            running_days=None,
            calendar_span_days=None,
            confirmed_active_days=0,
            is_continuous_verified=False,
            continuous_delivery_claimed=False,
            basis=None,
            start_date=start_date,
            end_date=end_date,
            report_cutoff_date=report_date,
            timezone_name=tz_clean,
            data_quality="invalid_future_end_date",
            note="Paused ad end_date exceeds report cutoff date; calendar span withheld.",
        )

    anchor_end = end_date if end_date is not None else report_date
    span = (anchor_end - start_date).days + 1
    confirmed = sum(1 for day in active_dates_sorted if start_date <= day <= anchor_end)
    return RunningDurationAssessment(
        running_days=None,
        calendar_span_days=span,
        confirmed_active_days=confirmed,
        is_continuous_verified=False,
        continuous_delivery_claimed=False,
        basis="paused_noncontinuous",
        start_date=start_date,
        end_date=end_date,
        report_cutoff_date=report_date,
        timezone_name=tz_clean,
        data_quality="paused_noncontinuous",
        note=(
            "Advertisement status is paused; calendar span since start_date is shown "
            "separately and does not assert continuous active delivery."
        ),
    )
