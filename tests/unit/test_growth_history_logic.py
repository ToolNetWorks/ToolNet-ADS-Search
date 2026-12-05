"""Offline unit tests for running duration, windows, gaps, growth deltas & validation."""

from __future__ import annotations

import socket
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from backend.app.services.analytics.domain.exceptions import ExcludedDomainError
from backend.app.services.analytics.history import (
    MAX_HISTORY_WINDOW_DAYS,
    AdGrowthHistoryService,
    ComparisonScopeSpec,
    GrowthSummaryMetrics,
    InvalidHistoryQueryError,
    build_period_comparison,
    compute_metric_delta,
    compute_running_duration,
    evaluate_data_coverage,
    resolve_history_window,
    resolve_report_date,
)
from backend.app.services.collector.policy import SourcePolicyRegistry


def _metrics(**overrides: int) -> GrowthSummaryMetrics:
    base = {
        "observed_ads": 0,
        "active_ads": 0,
        "stopped_ads": 0,
        "unknown_status_ads": 0,
        "newly_launched_ads": 0,
        "newly_discovered_ads": 0,
        "creative_groups": 0,
        "exact_duplicate_ads": 0,
        "near_duplicate_ads": 0,
        "fanpage_related_ads": 0,
        "domain_related_ads": 0,
        "distinct_fanpages": 0,
        "ads_with_start_date_count": 0,
    }
    base.update(overrides)
    return GrowthSummaryMetrics(**base)


def test_running_duration_active_inactive_paused_unknown_and_missing_dates():
    as_of = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    # Active: start_date 2026-11-28 -> 5 calendar days through 2026-12-02,
    # even when only 2 calendar dates have verified active observations.
    active = compute_running_duration(
        status="active",
        start_date=date(2026, 11, 28),
        end_date=None,
        as_of=as_of,
        status_observed_at=as_of,
        verified_active_dates=[date(2026, 11, 28), date(2026, 12, 2)],
    )
    assert active.running_days == 5
    assert active.calendar_span_days == 5
    assert active.confirmed_active_days == 2
    assert active.is_continuous_verified is False
    assert active.continuous_delivery_claimed is False
    assert active.basis == "start_to_utc_today"

    # Active with every calendar day verified -> continuous_verified is True.
    continuous = compute_running_duration(
        status="active",
        start_date=date(2026, 11, 30),
        end_date=None,
        as_of=as_of,
        status_observed_at=as_of,
        verified_active_dates=[
            date(2026, 11, 30),
            date(2026, 12, 1),
            date(2026, 12, 2),
        ],
    )
    assert continuous.running_days == 3
    assert continuous.is_continuous_verified is True
    assert continuous.continuous_delivery_claimed is True

    # Inactive with verified end_date stops counting at end_date, never cutoff.
    inactive_verified = compute_running_duration(
        status="inactive",
        start_date=date(2026, 11, 20),
        end_date=date(2026, 11, 24),
        as_of=as_of,
        verified_active_dates=[date(2026, 11, 20), date(2026, 11, 22)],
    )
    assert inactive_verified.running_days == 5
    assert inactive_verified.basis == "start_to_verified_end"
    assert inactive_verified.confirmed_active_days == 2

    # Inactive without end_date returns None (cannot guess stop date).
    inactive_missing_end = compute_running_duration(
        status="inactive",
        start_date=date(2026, 11, 20),
        end_date=None,
        as_of=as_of,
        verified_active_dates=[date(2026, 11, 20)],
    )
    assert inactive_missing_end.running_days is None
    assert inactive_missing_end.data_quality == "insufficient_missing_end_date"

    # Paused never claims continuous delivery and sets running_days=None.
    paused = compute_running_duration(
        status="paused",
        start_date=date(2026, 11, 25),
        end_date=None,
        as_of=as_of,
        verified_active_dates=[date(2026, 11, 25), date(2026, 11, 26)],
    )
    assert paused.running_days is None
    assert paused.calendar_span_days == 8
    assert paused.confirmed_active_days == 2
    assert paused.continuous_delivery_claimed is False
    assert paused.is_continuous_verified is False
    assert paused.basis == "paused_noncontinuous"

    # Unknown status or missing start_date strictly returns None.
    unknown = compute_running_duration(
        status="unknown",
        start_date=date(2026, 11, 25),
        end_date=None,
        as_of=as_of,
    )
    assert unknown.running_days is None
    assert unknown.data_quality == "unknown_status"

    missing_start = compute_running_duration(
        status="active",
        start_date=None,
        end_date=None,
        as_of=as_of,
        verified_active_dates=[date(2026, 12, 1), date(2026, 12, 2)],
    )
    assert missing_start.running_days is None
    assert missing_start.calendar_span_days is None
    assert missing_start.confirmed_active_days == 2
    assert missing_start.data_quality == "insufficient_missing_start_date"


def test_running_duration_timezones_future_dates_and_invalid_ranges():
    # 2026-12-01T23:30:00Z is still 2026-12-01 in UTC, but 2026-12-02 in Asia/Ho_Chi_Minh (+07:00).
    utc_dt = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)
    d_utc, _, _ = resolve_report_date(utc_dt, timezone_name="UTC")
    d_vn, _, _ = resolve_report_date(utc_dt, timezone_name="Asia/Ho_Chi_Minh")
    assert d_utc == date(2026, 12, 1)
    assert d_vn == date(2026, 12, 2)

    dur_utc = compute_running_duration(
        status="active",
        start_date=date(2026, 11, 30),
        end_date=None,
        as_of=utc_dt,
        timezone_name="UTC",
        status_observed_at=utc_dt,
    )
    dur_vn = compute_running_duration(
        status="active",
        start_date=date(2026, 11, 30),
        end_date=None,
        as_of=utc_dt,
        timezone_name="Asia/Ho_Chi_Minh",
        status_observed_at=utc_dt,
    )
    assert dur_utc.running_days == 2
    assert dur_vn.running_days == 2

    # Future start_date or end_date < start_date or invalid inactive future end_date -> None.
    future_start = compute_running_duration(
        status="active",
        start_date=date(2026, 12, 5),
        end_date=None,
        as_of=utc_dt,
    )
    assert future_start.running_days is None
    assert future_start.data_quality == "invalid_future_start_date"

    reversed_dates = compute_running_duration(
        status="inactive",
        start_date=date(2026, 11, 28),
        end_date=date(2026, 11, 25),
        as_of=utc_dt,
    )
    assert reversed_dates.running_days is None
    assert reversed_dates.data_quality == "invalid_date_order"

    future_end_inactive = compute_running_duration(
        status="inactive",
        start_date=date(2026, 11, 25),
        end_date=date(2026, 12, 10),
        as_of=utc_dt,
    )
    assert future_end_inactive.running_days is None
    assert future_end_inactive.data_quality == "invalid_future_end_date"

    # Naive datetime and unknown timezone must fail validation early.
    with pytest.raises(InvalidHistoryQueryError):
        resolve_report_date(datetime(2026, 12, 1, 10, 0), timezone_name="UTC")
    with pytest.raises(InvalidHistoryQueryError):
        resolve_report_date(utc_dt, timezone_name="Mars/Phobos")


def test_history_windows_coverage_gaps_zero_baseline_and_incompatible_scopes():
    cutoff = date(2026, 12, 2)
    for preset, expected_days in (("5d", 5), ("7d", 7), ("14d", 14), ("30d", 30)):
        win = resolve_history_window(window_preset=preset, as_of_date=cutoff)  # type: ignore[arg-type]
        assert win.window_days == expected_days
        assert (win.current_end - win.current_start).days + 1 == expected_days
        assert (win.baseline_end - win.baseline_start).days + 1 == expected_days
        assert win.baseline_end == win.current_start - timedelta(days=1)

    custom = resolve_history_window(
        window_preset="custom",
        start_date=date(2026, 11, 20),
        end_date=date(2026, 11, 29),
        as_of_date=cutoff,
    )
    assert custom.window_days == 10
    assert custom.baseline_start == date(2026, 11, 10)
    assert custom.baseline_end == date(2026, 11, 19)

    with pytest.raises(InvalidHistoryQueryError):
        resolve_history_window(
            window_preset="custom",
            start_date=date(2026, 8, 1),
            end_date=date(2026, 8, 1) + timedelta(days=MAX_HISTORY_WINDOW_DAYS),
            as_of_date=cutoff,
        )
    with pytest.raises(InvalidHistoryQueryError):
        resolve_history_window(
            window_preset="custom",
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 5),
            as_of_date=cutoff,
        )

    cov = evaluate_data_coverage(
        window_start=date(2026, 11, 28),
        window_end=date(2026, 12, 2),
        observed_dates=[date(2026, 11, 28), date(2026, 12, 1)],
    )
    assert cov.requested_days == 5
    assert cov.observed_days == 2
    assert cov.missing_days == 3
    assert cov.interpolated is False
    assert cov.missing_observation_dates == [
        date(2026, 11, 29),
        date(2026, 11, 30),
        date(2026, 12, 2),
    ]

    # Baseline 0 -> absolute delta returned, percentage_change strictly None.
    zero_delta = compute_metric_delta(5, 0, sufficient=True, compatible=True)
    assert zero_delta.absolute_change == 5
    assert zero_delta.percentage_change is None
    assert zero_delta.basis == "zero_or_invalid_baseline"

    pos_delta = compute_metric_delta(3, 2, sufficient=True, compatible=True)
    assert pos_delta.absolute_change == 1
    assert pos_delta.percentage_change == 50.0
    assert pos_delta.basis == "relative_to_baseline"

    # PeriodComparison rejects incompatible scopes safely.
    curr_cov = evaluate_data_coverage(
        window_start=date(2026, 11, 26),
        window_end=date(2026, 12, 2),
        observed_dates=[date(2026, 12, 2)],
    )
    base_cov = evaluate_data_coverage(
        window_start=date(2026, 11, 19),
        window_end=date(2026, 11, 25),
        observed_dates=[date(2026, 11, 25)],
    )
    comp_bad = build_period_comparison(
        current_metrics=_metrics(observed_ads=10),
        baseline_metrics=_metrics(observed_ads=5),
        current_coverage=curr_cov,
        baseline_coverage=base_cov,
        current_scope=ComparisonScopeSpec(
            entity_type="fanpage",
            entity_key="meta:123",
            window_days=7,
            permitted_providers=("toolzerhub",),
        ),
        baseline_scope=ComparisonScopeSpec(
            entity_type="fanpage",
            entity_key="meta:123",
            window_days=7,
            permitted_providers=("toolzerhub", "rapidapi"),
        ),
    )
    assert comp_bad.comparison_status == "incompatible_scope"
    assert comp_bad.is_scope_compatible is False
    assert comp_bad.observed_ads.absolute_change is None
    assert comp_bad.observed_ads.percentage_change is None


@pytest.mark.asyncio
async def test_service_rejects_excluded_domains_invalid_cursors_and_blocks_network(
    monkeypatch: pytest.MonkeyPatch,
):
    def no_network(*args, **kwargs):
        raise AssertionError("History service may never open network sockets.")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)

    svc = AdGrowthHistoryService(policy_registry=SourcePolicyRegistry())

    with pytest.raises(ExcludedDomainError):
        await svc.get_domain_history(domain_or_url="https://www.facebook.com/page")

    with pytest.raises(ExcludedDomainError):
        await svc.get_domain_history(domain_or_url="https://bit.ly/3abc")

    with pytest.raises(InvalidHistoryQueryError):
        await svc.get_advertisement_history(
            advertisement_id=uuid4(),
            cursor="history.v1.corrupted-base64",
        )

    # Empty policy fails closed offline without DB/network access on overview.
    overview = await svc.get_growth_overview(window="7d")
    assert overview.summary.observed_ads == 0
    assert overview.daily_timeline == []
    assert overview.period_comparison.comparison_status == "insufficient_data"
    assert "scaling_score" not in overview.model_dump()
    assert "burst_index" not in overview.model_dump()
