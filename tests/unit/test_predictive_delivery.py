from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.app.schemas.analytics import (
    AdAnalytics,
    DeliveryAssumptions,
    ScenarioValues,
)
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.predictive import project_delivery
from tests.fixtures.estimation import (
    ESTIMATION_NOW,
    make_benchmark_registry,
    make_metric_context,
)
from tests.fixtures.local_search import make_local_search_ad


def calculate(fields=None, overrides=None, *, benchmarks=None, context=None):
    ad = make_local_search_ad().model_copy(update=fields or {})
    return project_delivery(ad, AdAnalytics(comparison_context=context), benchmarks or BenchmarkRegistry(),
                            ESTIMATION_NOW, overrides)


# Test override to bypass benchmark requirement for running_days logic tests
TEST_OVERRIDE = DeliveryAssumptions(
    daily_impressions=ScenarioValues(low=500, base=1000, high=2000),
    cpm=ScenarioValues(low=2, base=4, high=8),
    frequency=ScenarioValues(low=1, base=2, high=3),
    currency="USD",
)


def test_shared_group_does_not_multiply_spend_or_turn_variants_into_ad_sets():
    result = calculate(
        {"active_duration_seconds": 43200, "duplicate_count": 1, "creative_group_id": uuid4(),
         "ad_variant_count": 8, "burst_index": 0.0},
        overrides=TEST_OVERRIDE
    )
    assert result.mode == "SCENARIO" and result.confidence_level == "low"
    assert result.running_days == 8
    # With TEST_OVERRIDE: daily=500/1000/2000, cpm=2/4/8, freq=1/2/3, members=2, days=8
    # lower = 500*8/2=2000, base=1000*8/2=4000, upper=2000*8=16000
    # spend: 2000*2/1000=4, 4000*4/1000=16, 16000*8/1000=128
    # reach: 2000/3=667, 4000/2=2000, 16000/1=16000
    assert (result.estimated_spend_min, result.estimated_spend_base, result.estimated_spend_max) == (
        Decimal("4.00"), Decimal("16.00"), Decimal("128.00"))
    assert (result.estimated_reach_min, result.estimated_reach_base, result.estimated_reach_max) == (666, 2000, 16000)
    assert result.observed_group_size == 2
    assert result.burst_index == 0 and result.scaling_score is None
    assert any("8 biến thể" in s for s in result.assumptions)
    # running_days=1, no duplicates: base = 1000*1/1=1000, spend = 1000*4/1000=4
    # Need start_date = ESTIMATION_NOW.date() to get 1 day
    assert calculate({"start_date": "2026-12-02", "end_date": None, "ad_variant_count": 20}, overrides=TEST_OVERRIDE).estimated_spend_base == Decimal("4.00")


def test_incomplete_or_conflicting_duration_abstains_and_reported_zero_survives():
    for fields in (
        {"running_days": None, "start_date": None},
        {"status": "inactive", "start_date": "2026-12-01", "end_date": "2026-11-30"},
    ):
        result = calculate(fields, overrides=TEST_OVERRIDE)
        assert result.mode == "INSUFFICIENT_DATA" and result.estimated_reach_base is None
    assert calculate({"active_duration_seconds": 0}, overrides=TEST_OVERRIDE).estimated_spend_max == 128


def test_matched_empirical_benchmark_and_manual_override_are_distinguishable():
    ctx = make_metric_context()
    matched = calculate(benchmarks=make_benchmark_registry(), context=ctx)
    assert matched.parameters.cpm.low == 2 and "offline-fixture" in matched.benchmark_source["cpm"]
    # Other market (PL) has no matching benchmark - should return INSUFFICIENT_DATA
    other_market = calculate({"country_code": "PL"}, benchmarks=make_benchmark_registry(), context=ctx)
    assert other_market.mode == "INSUFFICIENT_DATA"
    assert "context/platform/geography mismatch" in str(other_market.assumptions)
    values = {"low": 1000, "base": 2000, "high": 3000}
    inputs = DeliveryAssumptions.model_validate({"daily_impressions": values, "currency": "VND", "cpm": values,
                                                 "frequency": {"low": 1, "base": 2, "high": 3}})
    custom = calculate({"running_days": 1}, overrides=inputs, benchmarks=make_benchmark_registry(), context=ctx)
    assert custom.currency == "VND" and custom.estimated_spend_base == 32000 and custom.estimated_reach_base == 8000
    assert "người dùng" in custom.benchmark_source["frequency"]
    with pytest.raises(ValidationError):
        DeliveryAssumptions.model_validate({**inputs.model_dump(), "cpm": {"low": 3, "base": 1, "high": 2}})

def test_fresh_search_record_uses_known_dates_even_before_running_days_is_stored():
    result = calculate(
        {"running_days": None, "start_date": "2026-11-30", "end_date": "2026-12-01",
         "status": "inactive", "running_days_cutoff": None},
        overrides=TEST_OVERRIDE
    )
    assert result.running_days == 2
    # days=2, no duplicates: base = 1000*2/1=2000, spend = 2000*4/1000=8
    assert result.estimated_spend_base == Decimal("8.00")
    assert any("2026-12-01" in note for note in result.assumptions)


def test_verified_active_ignores_stale_end_and_drives_both_estimates():
    result = calculate({
        "status": "active",
        "start_date": "2026-11-25",
        "end_date": "2026-11-30",
        "running_days": 0,
    }, overrides=TEST_OVERRIDE)
    assert result.running_days == 8
    # days=8, no duplicates: base = 1000*8/1=8000, spend = 8000*4/1000=32
    assert result.estimated_spend_base == Decimal("32.00")
    # reach = 8000/2=4000
    assert result.estimated_reach_base == 4000

    starts_today = calculate({"start_date": "2026-12-02", "end_date": None}, overrides=TEST_OVERRIDE)
    assert starts_today.running_days == 1


def test_unknown_and_stale_active_status_withhold_days_and_estimates():
    unknown = calculate({"status": "unknown", "active_duration_seconds": 86400}, overrides=TEST_OVERRIDE)
    stale = calculate({
        "status": "active",
        "last_seen_at": datetime(2026, 12, 1, 10, tzinfo=UTC),
        "end_date": "2026-11-30",
    }, overrides=TEST_OVERRIDE)
    for result in (unknown, stale):
        assert result.mode == "INSUFFICIENT_DATA"
        assert result.running_days is None
        assert result.estimated_spend_base is None
        assert result.estimated_reach_base is None


def test_timestamp_inputs_are_converted_to_utc_and_multi_year_span_is_inclusive():
    timestamp = calculate({"start_date": "2026-12-02T00:30:00+02:00"}, overrides=TEST_OVERRIDE)
    assert timestamp.running_days == 2

    long_running = calculate({"start_date": "2023-01-01"}, overrides=TEST_OVERRIDE)
    expected_days = (date(2026, 12, 2) - date(2023, 1, 1)).days + 1
    assert long_running.running_days == expected_days
    assert long_running.mode == "SCENARIO"


def test_naive_timestamp_and_missing_start_do_not_create_a_duration():
    for start in (None, "2026-12-01T00:30:00"):
        result = calculate({"start_date": start})
        assert result.mode == "INSUFFICIENT_DATA"
        assert result.running_days is None
