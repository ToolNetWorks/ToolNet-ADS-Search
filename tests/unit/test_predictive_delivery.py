from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.app.schemas.analytics import AdAnalytics, DeliveryAssumptions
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


def test_shared_group_does_not_multiply_spend_or_turn_variants_into_ad_sets():
    result = calculate({"active_duration_seconds": 43200, "duplicate_count": 1, "creative_group_id": uuid4(),
                        "ad_variant_count": 8, "burst_index": 0.0})
    assert result.mode == "SCENARIO" and result.confidence_level == "low"
    assert (result.estimated_spend_min, result.estimated_spend_base, result.estimated_spend_max) == (
        Decimal(".37"), Decimal("1.25"), 8)
    assert (result.estimated_reach_min, result.estimated_reach_base, result.estimated_reach_max) == (62, 167, 1000)
    assert result.observed_group_size == 2
    assert result.burst_index == 0 and result.scaling_score is None
    assert any("8 biến thể" in s for s in result.assumptions)
    assert calculate({"running_days": 1, "ad_variant_count": 20}).estimated_spend_base == 5


def test_incomplete_or_conflicting_duration_abstains_and_reported_zero_survives():
    for fields in ({"running_days": None, "start_date": None}, {"running_days": 1, "active_duration_seconds": 86401}):
        result = calculate(fields)
        assert result.mode == "INSUFFICIENT_DATA" and result.estimated_reach_base is None
    assert calculate({"active_duration_seconds": 0}).estimated_spend_max == 0


def test_matched_empirical_benchmark_and_manual_override_are_distinguishable():
    ctx = make_metric_context()
    matched = calculate(benchmarks=make_benchmark_registry(), context=ctx)
    assert matched.parameters.cpm.low == 2 and "offline-fixture" in matched.benchmark_source["cpm"]
    other_market = calculate({"country_code": "PL"}, benchmarks=make_benchmark_registry(), context=ctx)
    assert "Giả định" in other_market.benchmark_source["cpm"]
    values = {"low": 1000, "base": 2000, "high": 3000}
    inputs = DeliveryAssumptions.model_validate({"daily_impressions": values, "currency": "VND", "cpm": values,
                                                 "frequency": {"low": 1, "base": 2, "high": 3}})
    custom = calculate({"running_days": 1}, overrides=inputs, benchmarks=make_benchmark_registry(), context=ctx)
    assert custom.currency == "VND" and custom.estimated_spend_base == 4000 and custom.estimated_reach_base == 1000
    assert "người dùng" in custom.benchmark_source["frequency"]
    with pytest.raises(ValidationError):
        DeliveryAssumptions.model_validate({**inputs.model_dump(), "cpm": {"low": 3, "base": 1, "high": 2}})

def test_fresh_search_record_uses_known_dates_even_before_running_days_is_stored():
    result = calculate({"running_days": None, "start_date": "2026-11-30", "end_date": "2026-12-01",
                        "status": "inactive", "running_days_cutoff": None})
    assert result.running_days == 2
    assert result.estimated_spend_base == 10
    assert any("2026-12-01" in note for note in result.assumptions)
