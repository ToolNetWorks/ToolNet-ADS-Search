"""Behavioural arithmetic, normalization, scope and benchmark safety tests."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

import pytest
from pydantic import ValidationError

from backend.app.schemas.metrics import MetricScope
from backend.app.services.analytics.estimation import (
    AdEstimationService,
    BenchmarkRegistry,
    MetaOfficialMetricPayload,
    estimate_metric,
    normalize_metric_evidence,
)
from backend.app.services.search import LocalSearchFilters, LocalSearchQuery
from tests.fixtures.estimation import (
    ESTIMATION_NOW,
    make_benchmark_registry,
    make_metric_benchmark,
    make_metric_context,
    make_metric_evidence,
    make_metric_scope,
)
from tests.fixtures.local_search import make_local_search_settings


def impressions(**overrides: Any):
    return next(item for item in normalize_metric_evidence(make_metric_evidence(**overrides)) if item.metric_name == "impressions")


def test_source_reported_spend_stays_separate_from_modelled_spend():
    evidence = make_metric_evidence(spend_min=Decimal("90.25"), spend_max=Decimal(120), currency="EUR", impressions_classification="SOURCE_ESTIMATED")
    metrics = {item.metric_name: item for item in normalize_metric_evidence(evidence)}
    source = metrics["spend"]
    assert source.lower_bound == Decimal("90.25") and source.currency == "EUR"
    assert source.metric_classification == "SOURCE_REPORTED"
    assert metrics["impressions"].metric_classification == "SOURCE_ESTIMATED"
    estimate = estimate_metric(metric_name="spend", impressions=metrics["impressions"], context=make_metric_context(), benchmarks=make_benchmark_registry(), calculated_at=ESTIMATION_NOW)
    assert (estimate.lower_bound, estimate.upper_bound, estimate.currency) == (Decimal(2), Decimal(10), "USD")
    assert estimate.metric_classification == "TOOLNET_ESTIMATED"
    assert source.lower_bound == Decimal("90.25") and source.currency == "EUR"


def test_meta_official_eu_only_sample_does_not_invent_impressions_or_vn_reach():
    payload = MetaOfficialMetricPayload.model_validate({"eu_total_reach": 1250, "views": 9999, "clicks": 55, "query_country": "VN"})
    evidence = payload.to_evidence(metric_scope=make_metric_scope(), observed_at=ESTIMATION_NOW, evidence_reference="offline-fixture-only:ads-archive-v26-compatibility")
    assert evidence.source_provider == "meta_official"
    assert evidence.spend_min is evidence.impressions_min is evidence.reach_min is None
    metrics = normalize_metric_evidence(evidence)
    assert len(metrics) == 1 and metrics[0].metric_name == "eu_total_reach"
    assert metrics[0].metric_scope.geographic_scope == "region:EU"
    assert metrics[0].lower_bound == 1250 and "not Vietnam" in metrics[0].limitations[0]
    result = estimate_metric(metric_name="reach", impressions=metrics[0], context=make_metric_context(), benchmarks=make_benchmark_registry(), calculated_at=ESTIMATION_NOW)
    assert result.estimation_status == "INSUFFICIENT_DATA" and result.lower_bound is result.upper_bound is None


def test_meta_numeric_strings_are_normalized_only_at_offline_wire_boundary():
    wire = MetaOfficialMetricPayload.model_validate({"spend": {"lower_bound": "12.5", "upper_bound": "20"}, "currency": "USD", "impressions": {"lower_bound": "1000", "upper_bound": "2000"}, "estimated_audience_size": {"lower_bound": "5000", "upper_bound": "10000"}})
    evidence = wire.to_evidence(metric_scope=make_metric_scope(), observed_at=ESTIMATION_NOW, evidence_reference="offline-fixture-only:wire")
    assert evidence.impressions_min == 1000 and evidence.spend_min == Decimal("12.5")
    assert evidence.impressions_classification == evidence.spend_classification == "SOURCE_ESTIMATED"
    assert evidence.data_quality == "unverified"
    invalid = MetaOfficialMetricPayload.model_validate({"impressions": {"lower_bound": "1.5"}})
    with pytest.raises(ValueError):
        invalid.to_evidence(metric_scope=make_metric_scope(), observed_at=ESTIMATION_NOW, evidence_reference="offline-fixture-only:invalid")


def test_potential_audience_never_becomes_actual_reach_or_impressions():
    evidence = make_metric_evidence(impressions_min=None, impressions_max=None, estimated_audience_size=100_000)
    metrics = normalize_metric_evidence(evidence)
    assert len(metrics) == 1 and metrics[0].unit == "potential_people"
    assert metrics[0].metric_classification == "SOURCE_ESTIMATED"
    assert "not observed reach" in metrics[0].limitations[0]
    for name in ("spend", "reach"):
        result = estimate_metric(metric_name=name, impressions=metrics[0], context=make_metric_context(), benchmarks=make_benchmark_registry(), calculated_at=ESTIMATION_NOW)
        assert result.lower_bound is None and result.metric_classification == "INSUFFICIENT_DATA"


@pytest.mark.parametrize("invalid", [
    {"impressions_min": -1}, {"impressions_max": True}, {"impressions_min": 1.5},
    {"impressions_min": "1000"}, {"impressions_min": 10, "impressions_max": 1},
    {"spend_min": "-1", "currency": "USD"}, {"spend_min": "NaN", "currency": "USD"},
    {"spend_min": 1}, {"spend_min": 1, "currency": "usd"},
    {"reach_min": 2001}, {"reach_max": 2001}, {"eu_total_reach": -1},
    {"source_updated_at": ESTIMATION_NOW + timedelta(seconds=1)},
    {"observed_at": datetime(2026, 12, 2)},
])
def test_invalid_canonical_metric_evidence_is_rejected(invalid):
    with pytest.raises(ValidationError):
        make_metric_evidence(**invalid)


def test_missing_metrics_and_open_range_remain_unknown_not_zero():
    assert normalize_metric_evidence(make_metric_evidence(impressions_min=None, impressions_max=None)) == ()
    result = estimate_metric(metric_name="spend", impressions=impressions(impressions_min=None), context=make_metric_context(), benchmarks=make_benchmark_registry(), calculated_at=ESTIMATION_NOW)
    assert result.lower_bound is result.upper_bound is None
    assert result.reasons == ("incomplete_impressions_range",)


@pytest.mark.parametrize("name", ["spend", "reach"])
def test_verified_formulas_versions_and_explanations(name: Literal["spend", "reach"]):
    result = estimate_metric(metric_name=name, impressions=impressions(), context=make_metric_context(), benchmarks=make_benchmark_registry(), calculated_at=ESTIMATION_NOW)
    expected = (Decimal(2), Decimal(10)) if name == "spend" else (Decimal(250), Decimal(1000))
    assert (result.lower_bound, result.upper_bound) == expected
    assert result.formula_version == ("spend-cpm-v1.0" if name == "spend" else "reach-frequency-v1.0")
    assert result.configuration_version == "fixture-config-v1"
    assert result.benchmark_version and len(result.evidence_references) == 2
    assert result.assumptions and result.limitations and result.calculated_at == ESTIMATION_NOW
    assert result.data_quality == "verified_input_modelled_output"
    assert "probability" not in result.model_dump()
    assert result == estimate_metric(metric_name=name, impressions=impressions(), context=make_metric_context(), benchmarks=make_benchmark_registry(), calculated_at=ESTIMATION_NOW)


@pytest.mark.parametrize("name", ["spend", "reach"])
def test_zero_impressions_can_compute_zero_but_missing_benchmark_cannot(name: Literal["spend", "reach"]):
    source = impressions(impressions_min=0, impressions_max=0)
    valid = estimate_metric(metric_name=name, impressions=source, context=make_metric_context(), benchmarks=make_benchmark_registry(), calculated_at=ESTIMATION_NOW)
    assert valid.lower_bound == valid.upper_bound == 0 and valid.estimation_status == "COMPUTED"
    missing = estimate_metric(metric_name=name, impressions=source, context=make_metric_context(), benchmarks=BenchmarkRegistry(), calculated_at=ESTIMATION_NOW)
    assert missing.lower_bound is missing.upper_bound is None
    assert missing.reasons == (f"missing_verified_{'cpm' if name == 'spend' else 'frequency'}_benchmark",)


@pytest.mark.parametrize(("override", "reason"), [
    ({"currency": "EUR"}, "benchmark_currency_mismatch"),
    ({"geographic_scope": "region:EU"}, "benchmark_scope_mismatch"),
    ({"platform": "instagram"}, "benchmark_scope_mismatch"),
    ({"media_type": "video"}, "benchmark_scope_mismatch"),
    ({"verified": False}, "benchmark_unverified"),
    ({"valid_until": ESTIMATION_NOW}, "benchmark_expired_or_period_mismatch"),
    ({"valid_from": ESTIMATION_NOW - timedelta(days=1)}, "benchmark_expired_or_period_mismatch"),
])
def test_benchmark_must_match_currency_geography_platform_media_period_and_verification(override, reason):
    result = estimate_metric(metric_name="spend", impressions=impressions(), context=make_metric_context(), benchmarks=BenchmarkRegistry((make_metric_benchmark(**override),)), calculated_at=ESTIMATION_NOW)
    assert result.estimation_status == "INSUFFICIENT_DATA" and result.reasons == (reason,)
    assert result.lower_bound is result.upper_bound is None


@pytest.mark.parametrize("override", [
    {"kind": "frequency", "currency": None, "lower_bound": Decimal("0.9")},
    {"lower_bound": 6, "upper_bound": 5}, {"currency": None},
    {"valid_from": ESTIMATION_NOW, "valid_until": ESTIMATION_NOW},
    {"source_reference": ""}, {"methodology": ""}, {"geographic_scope": "unknown"},
])
def test_invalid_benchmark_configuration_is_rejected(override):
    with pytest.raises(ValidationError):
        make_metric_benchmark(**override)


def test_ambiguous_benchmark_does_not_select_a_convenient_value():
    benchmark = make_metric_benchmark()
    result = estimate_metric(metric_name="spend", impressions=impressions(), context=make_metric_context(), benchmarks=BenchmarkRegistry((benchmark, benchmark.model_copy(update={"benchmark_version": "fixture-v2"}))), calculated_at=ESTIMATION_NOW)
    assert result.reasons == ("ambiguous_benchmark_configuration",) and result.lower_bound is None


def test_spend_uses_outward_decimal_rounding_and_safe_overflow_handling():
    benchmark = make_metric_benchmark(lower_bound=Decimal("2.123456"), upper_bound=Decimal("2.123456"))
    result = estimate_metric(metric_name="spend", impressions=impressions(impressions_min=1001, impressions_max=1001), context=make_metric_context(), benchmarks=BenchmarkRegistry((benchmark,)), calculated_at=ESTIMATION_NOW)
    assert (result.lower_bound, result.upper_bound) == (Decimal("2.125579"), Decimal("2.125580"))
    huge = make_metric_benchmark(lower_bound=Decimal(999_999_999_999_999_999), upper_bound=Decimal(999_999_999_999_999_999))
    overflow = estimate_metric(metric_name="spend", impressions=impressions(impressions_min=999_999_999_999_999_999, impressions_max=999_999_999_999_999_999), context=make_metric_context(), benchmarks=BenchmarkRegistry((huge,)), calculated_at=ESTIMATION_NOW)
    assert overflow.lower_bound is None and overflow.reasons == ("estimated_range_exceeds_supported_precision",)


def test_same_instant_timestamps_have_identical_evidence_fingerprints():
    from datetime import timezone

    first = normalize_metric_evidence(make_metric_evidence())
    second = normalize_metric_evidence(make_metric_evidence(observed_at=ESTIMATION_NOW.astimezone(timezone(timedelta(hours=7)))))
    assert first[0].fingerprint == second[0].fingerprint


@pytest.mark.parametrize("invalid_scope", [
    {"period_start": date(2026, 11, 1)},
    {"period_start": date(2026, 11, 2), "period_end": date(2026, 11, 1)},
    {"geographic_scope": "VN"},
])
def test_invalid_measurement_scope_is_rejected(invalid_scope):
    with pytest.raises(ValidationError):
        MetricScope(**invalid_scope)


def test_reach_rounds_outwards_and_never_exceeds_impressions():
    registry = BenchmarkRegistry((make_metric_benchmark(kind="frequency", currency=None, lower_bound=Decimal(1), upper_bound=Decimal(3)),))
    result = estimate_metric(metric_name="reach", impressions=impressions(impressions_min=1001, impressions_max=1001), context=make_metric_context(currency=None), benchmarks=registry, calculated_at=ESTIMATION_NOW)
    assert (result.lower_bound, result.upper_bound) == (Decimal(333), Decimal(1001))
    assert result.upper_bound <= 1001 and result.currency is None


@pytest.mark.parametrize(("override", "reason"), [
    ({"data_quality": "unverified"}, "unverified_impressions_evidence"),
    ({"observed_at": ESTIMATION_NOW + timedelta(seconds=1)}, "future_metric_observation"),
    ({"source_provider": "toolzerhub"}, "incompatible_metric_scope_or_provider"),
    ({"metric_scope": make_metric_scope(geographic_scope="region:EU")}, "incompatible_metric_scope_or_provider"),
])
def test_incompatible_unverified_and_future_inputs_fail_closed(override, reason):
    result = estimate_metric(metric_name="reach", impressions=impressions(**override), context=make_metric_context(), benchmarks=make_benchmark_registry(), calculated_at=ESTIMATION_NOW)
    assert result.reasons == (reason,) and result.lower_bound is None


def test_expired_evidence_and_incomplete_period_are_not_estimated():
    expired = estimate_metric(metric_name="reach", impressions=impressions(), context=make_metric_context(), benchmarks=make_benchmark_registry(), calculated_at=ESTIMATION_NOW, retention_expires_at=ESTIMATION_NOW)
    assert expired.reasons == ("evidence_retention_expired",)
    scope = make_metric_scope(period_end=date(2026, 12, 3))
    incomplete = estimate_metric(metric_name="reach", impressions=impressions(metric_scope=scope), context=make_metric_context(metric_scope=scope), benchmarks=make_benchmark_registry(), calculated_at=ESTIMATION_NOW)
    assert incomplete.reasons == ("incomplete_measurement_period",)


def test_comparison_context_is_required_and_bound_to_query_fingerprint():
    from backend.app.services.search.pagination import local_query_fingerprint

    context = make_metric_context()
    filters = LocalSearchFilters(estimation_context=context, estimated_spend_min=Decimal("1.000001"), estimated_spend_max=Decimal(9), estimated_reach_min=100, estimated_reach_max=1000)
    query = LocalSearchQuery(filters=filters, sort_by="estimated_spend")
    assert query.resolved_sort_by == "estimated_spend"
    assert filters.estimated_spend_min == Decimal("1.000001")
    changed = LocalSearchQuery(filters=LocalSearchFilters(estimation_context=make_metric_context(currency="EUR")), sort_by="estimated_spend")
    assert local_query_fingerprint(query) != local_query_fingerprint(changed)
    with pytest.raises(ValidationError):
        LocalSearchFilters(estimation_context=context, estimated_spend_min=9, estimated_spend_max=1)
    with pytest.raises(ValidationError):
        LocalSearchFilters(estimation_context=context, estimated_reach_min=-1)
    with pytest.raises(ValidationError):
        LocalSearchFilters(estimation_context=make_metric_context(currency=None), estimated_spend_min=1)
    with pytest.raises(ValidationError):
        make_metric_context(metric_scope=MetricScope())


@pytest.mark.asyncio
async def test_default_registry_and_service_do_not_open_sessions_or_network():
    def forbidden():
        raise AssertionError("Fail-closed empty registry must not access database/network.")

    service = AdEstimationService(settings=make_local_search_settings(), session_factory=forbidden)
    assert service.benchmarks.benchmarks == ()
    response = await service.estimate_advertisement_batch(context=make_metric_context())
    assert response.results == () and response.evaluated_count == response.persisted_count == 0
