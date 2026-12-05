"""TASK 11.1 mathematical and contract acceptance with synthetic local inputs only."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.app.schemas.analytics import AdAnalytics, AnalyticsMetric, BudgetTarget
from backend.app.schemas.metrics import metric_fingerprint
from backend.app.schemas.search import SearchQuery
from backend.app.services.analytics.estimation import (
    BenchmarkRegistry,
    estimate_intelligence,
    normalize_metric_evidence,
    project_budget,
)
from backend.app.services.search.schemas import SearchAd
from tests.fixtures.estimation import (
    ESTIMATION_NOW,
    make_metric_benchmark,
    make_metric_context,
    make_metric_evidence,
    make_metric_scope,
)
from tests.fixtures.gateway import gateway_response, make_service


def source_metrics(**overrides):
    return normalize_metric_evidence(make_metric_evidence(
        **{"spend_min":Decimal(100), "spend_max":Decimal(100), "currency":"USD",
           "impressions_min":10000, "impressions_max":10000, "reach_min":5000, "reach_max":5000,
           "clicks_min":200, "clicks_max":200, "conversations_min":50, "conversations_max":50,
           **overrides}))


def calculate(**overrides):
    return estimate_intelligence(**{"source_metrics":source_metrics(), "context":make_metric_context(),
        "benchmarks":BenchmarkRegistry(), "calculated_at":ESTIMATION_NOW, **overrides})


def test_source_metrics_compute_all_fourteen_metrics_with_decimal_and_evidence():
    result = calculate()
    expected = {
        "estimated_total_spend":"100", "estimated_daily_spend":"3.333333", "estimated_impressions":"10000",
        "estimated_reach":"5000", "estimated_frequency":"2", "estimated_cpm":"10",
        "estimated_cost_per_reach":"0.02", "estimated_cost_per_1000_reach":"20", "estimated_ctr":"0.02",
        "estimated_clicks":"200", "estimated_cpc":"0.5", "estimated_conversations":"50",
        "estimated_conversation_rate":"0.01", "estimated_cost_per_conversation":"2",
    }
    for group in (result.estimated_metrics, result.cost_metrics, result.performance_metrics):
        for name in type(group).model_fields:
            metric = getattr(group, name)
            assert metric.value == Decimal(expected[name])
            assert metric.status == "AVAILABLE" and metric.evidence_references and metric.methodology
            assert metric.lower_bound <= metric.value <= metric.upper_bound
    assert result.data_quality == "AVAILABLE" and result.updated_at == ESTIMATION_NOW
    assert result.estimated_metrics.estimated_total_spend.classification == "SOURCE_REPORTED"
    assert all(item.status == "AVAILABLE" and not item.reason_codes for item in result.source_metrics)
    assert result.budget_projection.projected_budget.value is None
    assert result.budget_projection.projected_budget.reason_codes == ("missing_budget_target",)


@pytest.mark.parametrize(("metric", "amount", "budget"), [("reach",10000,200), ("clicks",100,50), ("conversations",100,200)])
def test_budget_projection_is_labelled_simulation_for_each_future_task13_goal(metric, amount, budget):
    result = calculate()
    projection = project_budget(result, target=BudgetTarget(metric=metric, amount=amount), evaluated_at=ESTIMATION_NOW)
    assert projection.projected_budget.value == Decimal(budget)
    assert projection.projected_budget.classification == "SIMULATED_BUDGET"
    assert projection.projected_budget.scenarios.low == projection.projected_budget.scenarios.high == budget
    assert "never a competitor" in projection.disclaimer


def test_scenarios_reuse_accepted_spend_reach_formulas_and_percent_benchmarks():
    registry = BenchmarkRegistry((
        make_metric_benchmark(base_value=Decimal(3)),
        make_metric_benchmark(kind="frequency",currency=None,lower_bound=Decimal(2),base_value=Decimal(3),upper_bound=Decimal(4)),
        make_metric_benchmark(kind="ctr",currency=None,lower_bound=Decimal(1),base_value=Decimal(2),upper_bound=Decimal(3),rate_unit="percent"),
        make_metric_benchmark(kind="conversation_rate",currency=None,lower_bound=Decimal("0.01"),base_value=Decimal("0.02"),upper_bound=Decimal("0.03")),
    ))
    result = calculate(source_metrics=normalize_metric_evidence(make_metric_evidence()),benchmarks=registry)
    spend = result.estimated_metrics.estimated_total_spend
    assert (spend.scenarios.low,spend.scenarios.base,spend.scenarios.high) == (Decimal(2),Decimal("4.5"),Decimal(10))
    assert "spend-cpm-v1.0" in spend.methodology
    assert result.estimated_metrics.estimated_reach.lower_bound == 250
    assert result.estimated_metrics.estimated_reach.upper_bound == 1000
    assert result.performance_metrics.estimated_ctr.value == Decimal("0.02")
    assert result.performance_metrics.estimated_clicks.lower_bound == 10
    assert result.performance_metrics.estimated_clicks.upper_bound == 60
    assert result.benchmark_configuration and all(item["source_reference"] for item in result.benchmark_configuration)


def test_impressions_can_be_modelled_from_verified_reach_and_frequency_without_relabelling_source():
    metrics = source_metrics(impressions_min=None,impressions_max=None,frequency_min=Decimal(2),frequency_max=Decimal(2))
    result = calculate(source_metrics=metrics)
    assert result.estimated_metrics.estimated_impressions.value == 10000
    assert result.estimated_metrics.estimated_impressions.classification == "TOOLNET_ESTIMATED"
    assert not any(item.metric_name == "impressions" for item in result.source_metrics)


def test_zero_denominators_and_missing_inputs_never_create_zero_costs():
    result = calculate(source_metrics=source_metrics(impressions_min=0,impressions_max=0,reach_min=0,reach_max=0,
        clicks_min=0,clicks_max=0,conversations_min=0,conversations_max=0))
    for metric in (result.cost_metrics.estimated_cost_per_reach,result.cost_metrics.estimated_cost_per_1000_reach,
                   result.cost_metrics.estimated_cpm,result.cost_metrics.estimated_cpc,result.cost_metrics.estimated_cost_per_conversation):
        assert metric.value is None and metric.reason_codes
    empty = calculate(source_metrics=())
    assert all(metric.value is None and metric.reason_codes for metric in empty.metric_values())


@pytest.mark.parametrize("changed", [{"geographic_scope":"region:EU"},{"industry":"retail"},{"ad_objective":"messages"},{"platform":"instagram"},{"media_type":"video"}])
def test_benchmarks_match_every_requested_segment(changed):
    benchmark = make_metric_benchmark(**changed)
    result = calculate(source_metrics=normalize_metric_evidence(make_metric_evidence()),benchmarks=BenchmarkRegistry((benchmark,)))
    assert result.estimated_metrics.estimated_total_spend.value is None
    assert "benchmark_scope_mismatch" in result.estimated_metrics.estimated_total_spend.reason_codes


def test_optional_cpc_and_conversation_benchmarks_are_evidenced_and_currency_bound():
    registry = BenchmarkRegistry((make_metric_benchmark(kind="cpc",lower_bound=Decimal("0.2"),base_value=Decimal("0.3"),upper_bound=Decimal("0.5")),
        make_metric_benchmark(kind="cost_per_conversation",lower_bound=Decimal(1),upper_bound=Decimal(3))))
    result = calculate(source_metrics=(),benchmarks=registry)
    assert result.cost_metrics.estimated_cpc.value == Decimal("0.3")
    assert result.cost_metrics.estimated_cost_per_conversation.value == 2
    assert result.estimated_metrics.estimated_total_spend.value is None
    mismatch = calculate(source_metrics=(),benchmarks=registry,context=make_metric_context(currency="EUR"))
    assert mismatch.cost_metrics.estimated_cpc.value is None


def test_observed_costs_and_rates_take_precedence_over_incompatible_benchmark_values():
    registry = BenchmarkRegistry((make_metric_benchmark(),
        make_metric_benchmark(kind="frequency",currency=None,lower_bound=4,upper_bound=6),
        make_metric_benchmark(kind="ctr",currency=None,lower_bound=Decimal("0.1"),upper_bound=Decimal("0.2")),
        make_metric_benchmark(kind="conversation_rate",currency=None,lower_bound=Decimal("0.1"),upper_bound=Decimal("0.2"))))
    result = calculate(benchmarks=registry)
    assert result.estimated_metrics.estimated_frequency.value == 2
    assert result.cost_metrics.estimated_cpm.value == 10
    assert result.performance_metrics.estimated_ctr.value == Decimal("0.02")
    assert result.performance_metrics.estimated_conversation_rate.value == Decimal("0.01")


def test_eu_reach_never_combines_with_vietnam_cpm_and_potential_audience_is_not_reach():
    evidence = make_metric_evidence(impressions_min=None,impressions_max=None,eu_total_reach=10000,estimated_audience_size=999999)
    result = calculate(source_metrics=normalize_metric_evidence(evidence),benchmarks=BenchmarkRegistry((make_metric_benchmark(),)))
    assert result.estimated_metrics.estimated_impressions.value is None
    assert result.estimated_metrics.estimated_reach.value is None
    assert result.estimated_metrics.estimated_total_spend.value is None
    assert next(item for item in result.source_metrics if item.metric_name == "eu_total_reach").metric_scope.geographic_scope == "region:EU"


def test_expired_evidence_and_future_period_fail_closed_even_with_benchmarks():
    registry = BenchmarkRegistry((make_metric_benchmark(kind="cpc"),))
    expired = calculate(benchmarks=registry,retention_expires_at=ESTIMATION_NOW)
    assert all(metric.value is None and metric.reason_codes == ("evidence_retention_expired",) for metric in expired.metric_values())
    future = calculate(context=make_metric_context(metric_scope=make_metric_scope(period_end=date(2026,12,3))))
    assert all(metric.value is None for metric in future.metric_values())
    result = calculate(retention_expires_at=ESTIMATION_NOW + timedelta(hours=1))
    projection = project_budget(result,target=BudgetTarget(metric="conversations",amount=100),evaluated_at=ESTIMATION_NOW + timedelta(hours=2))
    assert projection.projected_budget.value is None


@pytest.mark.parametrize("changes", [{"kind":"ctr","currency":None,"upper_bound":Decimal("1.1")},
    {"kind":"conversation_rate","currency":None,"rate_unit":"percent","upper_bound":101},
    {"base_value":100},{"kind":"frequency","rate_unit":"percent"}])
def test_invalid_benchmark_rates_and_scenarios_rejected(changes):
    with pytest.raises(ValidationError):
        make_metric_benchmark(**changes)


def test_source_percent_rates_normalize_once_and_legacy_scope_keys_remain_stable():
    evidence = make_metric_evidence(ctr_min=Decimal(2),ctr_max=Decimal(4),rate_unit="percent")
    metric = next(item for item in normalize_metric_evidence(evidence) if item.metric_name == "ctr")
    assert metric.lower_bound == Decimal("0.02") and metric.upper_bound == Decimal("0.04") and metric.unit == "fraction"
    scope = make_metric_scope()
    old_payload = scope.model_dump(mode="json",exclude={"industry","ad_objective"})
    assert scope.key == metric_fingerprint(old_payload)
    assert make_metric_scope(industry="retail").key != scope.key
    with pytest.raises(ValidationError):
        make_metric_evidence(ctr_min=Decimal(2))


def test_every_search_ad_has_complete_unavailable_contract_without_provider_calls():
    ad = SearchAd(provider="offline",library_id="00123")
    assert isinstance(ad.analytics,AdAnalytics)
    assert len(ad.analytics.metric_values()) == 14
    assert all(metric.value is None and metric.reason_codes for metric in ad.analytics.metric_values())
    assert ad.analytics.burst_index.value is None and ad.analytics.duplicate_statistics.duplicate_count is None
    with pytest.raises(ValidationError):
        AnalyticsMetric(value=0)
    with pytest.raises(ValidationError):
        BudgetTarget(metric="reach",amount=0)
    with pytest.raises(ValidationError):
        BudgetTarget(metric="conversations",amount=Decimal("1.5"))


@pytest.mark.asyncio
async def test_gateway_extra_analytics_cannot_claim_toolnet_calculations():
    def handler(request):
        return gateway_response([{"provider":"toolzerhub","library_id":"00001","title":"Dép nam",
            "analytics":{"estimated_total_spend":999999,"data_quality":"AVAILABLE"}}])
    service,calls = make_service(handler)
    response = await service.search(SearchQuery(keyword="dép"))
    assert len(calls) == 1
    assert response.data.items[0].analytics.estimated_metrics.estimated_total_spend.value is None
    assert response.data.items[0].analytics.data_quality == "INSUFFICIENT_DATA"


@pytest.mark.parametrize(("basis", "expected"), [("clicks", 6), ("reach", 150), (None, None)])
def test_source_spend_drives_estimation_without_impressions_and_respects_cvr_denominator(basis, expected):
    def entry(kind, value, **kwargs):
        return make_metric_benchmark(kind=kind, lower_bound=value, base_value=value, upper_bound=value, **kwargs)

    registry = BenchmarkRegistry((
        entry("daily_budget", 100, budget_basis="per_ad_day", data_source_type="OBSERVED",
              sample_size=8, observation_period_start=date(2026, 10, 1), observation_period_end=date(2026, 10, 31)),
        entry("cpm", 50), entry("frequency", 2, currency=None),
        entry("ctr", 2, currency=None, rate_unit="percent"),
        entry("conversation_rate", 5, currency=None, rate_unit="percent", conversion_basis=basis),
    ))
    spend = next(m for m in source_metrics(spend_min=300, spend_max=300) if m.metric_name == "spend")
    result = calculate(source_metrics=(spend,), benchmarks=registry, active_days=3)
    assert result.estimated_metrics.estimated_total_spend.value == 300
    assert result.estimated_metrics.estimated_daily_spend.value == 10  # 30-day measurement period
    assert result.estimated_metrics.estimated_impressions.value == 6000
    assert result.estimated_metrics.estimated_reach.value == 3000
    assert result.performance_metrics.estimated_clicks.value == 120
    assert result.performance_metrics.estimated_conversations.value == expected
    assert result.performance_metrics.estimated_conversation_rate.conversion_basis == basis
    without_delivery = calculate(source_metrics=(), benchmarks=registry, active_days=3)
    assert without_delivery.estimated_metrics.estimated_total_spend.value is None
    assert without_delivery.estimated_metrics.estimated_daily_spend.value is None


def test_v3_explicit_budget_all_fifteen_metrics_with_and_without_creative_siblings():
    from backend.app.services.analytics.estimation.simulator import (
        AdSimulationRequest,
        simulate_ad_analytics,
    )

    request = AdSimulationRequest(currency="VND", daily_budget=100000, running_days=3, cpm=50000,
                                  frequency=2, ctr_percent=2, cvr_percent=5)
    for size in (1, 3):
        result = simulate_ad_analytics(simulation=request.model_copy(update={"observed_ads_in_group": size}),
                                       context=make_metric_context(), benchmarks=BenchmarkRegistry(), calculated_at=ESTIMATION_NOW)
        assert result.calculation_mode == "SIMULATED"
        assert result.budget_projection.projected_budget.value * size == 300000
        assert len(result.metric_values()) == 14
        assert all(metric.calculation_mode == "SIMULATED" for metric in result.metric_values())
        assert result.performance_metrics.estimated_conversations.value * size == 6
        assert result.cost_metrics.estimated_cost_per_conversation.value == 50000

@pytest.mark.parametrize(("basis", "count"), [("clicks", 10), ("reach", 250), (None, None)])
def test_reported_cvr_carries_its_own_denominator(basis, count):
    evidence = source_metrics(conversations_min=None, conversations_max=None, conversation_rate_min=5,
                              conversation_rate_max=5, rate_unit="percent", conversion_basis=basis)
    result = calculate(source_metrics=evidence).performance_metrics
    assert result.estimated_conversation_rate.calculation_mode == "SOURCE"
    assert result.estimated_conversation_rate.conversion_basis == basis
    assert result.estimated_conversations.value == count

def test_old_snapshot_is_recomputed_from_authorized_source_evidence_without_writes():
    from backend.app.services.analytics.estimation.presentation import (
        current_cached_analytics,
    )

    legacy = calculate().model_copy(update={"contract_version": "ads-intelligence-v1.0"})
    current = current_cached_analytics(legacy, BenchmarkRegistry(), running_days=3)
    assert current.contract_version == "ads-intelligence-v3.0"
    assert current.estimated_metrics.estimated_total_spend.calculation_mode == "SOURCE"
    assert current.performance_metrics.estimated_conversation_rate.conversion_basis == "reach"
    assert current.cost_metrics.estimated_cpc.value == Decimal("0.5")
    assert legacy.contract_version == "ads-intelligence-v1.0"


@pytest.mark.parametrize("basis, source_type", [("shared_campaign_day", "OBSERVED"), ("per_ad_day", "ESTIMATED")])
def test_automatic_assumption_stays_out_of_ad_metrics(basis, source_type):
    budget = make_metric_benchmark(kind="daily_budget", budget_basis=basis, data_source_type=source_type,
                                   lower_bound=90, base_value=100, upper_bound=110)
    registry = BenchmarkRegistry((*make_benchmarks_for_scenario(), budget))
    result = calculate(benchmarks=registry, source_metrics=(), active_days=3)
    assert result.estimated_metrics.estimated_total_spend.value is None
    assert result.estimated_metrics.estimated_reach.value is None
    assert result.estimated_metrics.estimated_daily_spend.value is None
    assert "budget_scenario" not in result.model_dump()
    assert all(metric.calculation_mode != "SIMULATED" for metric in result.metric_values())


def make_benchmarks_for_scenario():
    return (make_metric_benchmark(kind="cpm", lower_bound=20, base_value=50, upper_bound=100),
            make_metric_benchmark(kind="frequency", currency=None, lower_bound=2, base_value=2, upper_bound=2))


def test_source_delivery_precedes_even_an_observed_per_ad_budget():
    budget = make_metric_benchmark(kind="daily_budget", lower_bound=100, base_value=100, upper_bound=100,
                                   budget_basis="per_ad_day", data_source_type="OBSERVED", sample_size=20,
                                   observation_period_start=date(2026, 10, 1), observation_period_end=date(2026, 10, 31))
    registry = BenchmarkRegistry((*make_benchmarks_for_scenario(), budget))
    result = calculate(benchmarks=registry, source_metrics=source_metrics(spend_min=None, spend_max=None), active_days=3)
    assert result.estimated_metrics.estimated_total_spend.value == 500
    assert "budget_scenario" not in result.model_dump()


def test_broad_food_signals_do_not_select_one_specialty_when_a_general_scope_exists():
    from backend.app.services.analytics.estimation.context import (
        infer_industry_from_benchmarks,
    )

    registry = BenchmarkRegistry(tuple(make_metric_benchmark(industry=category) for category in ("F&B", "Thịt đặc sản / F&B")))
    industry, inferred = infer_industry_from_benchmarks(explicit_industry=None, text_signals=("Bánh ngũ cốc nguyên hạt",),
        geographic_scope="country:VN", platform="meta", benchmarks=registry, evaluated_at=ESTIMATION_NOW)
    assert (industry, inferred) == ("F&B", True)

def test_historical_ad_snapshot_discards_foreign_budget_but_preserves_observed_rates():
    from backend.app.services.analytics.estimation.presentation import (
        current_cached_analytics,
    )

    historic = calculate(source_metrics=(), benchmarks=BenchmarkRegistry(make_benchmarks_for_scenario()))
    data = historic.model_dump()
    data["budget_scenario"] = {"spend": {"value": 9000}}
    data["benchmark_configuration"] = [{"kind": "daily_budget"}]
    data["estimated_metrics"]["estimated_total_spend"] = calculate().estimated_metrics.estimated_total_spend.model_dump()
    cached = AdAnalytics.model_validate(data)
    result = current_cached_analytics(cached, BenchmarkRegistry(make_benchmarks_for_scenario()), running_days=3)
    assert "budget_scenario" not in result.model_dump()
    assert result.estimated_metrics.estimated_total_spend.value is None
    assert result.cost_metrics.estimated_cpm.value == 50


def test_admin_assumption_without_observation_cannot_price_competitor_impressions():
    registry = BenchmarkRegistry((make_metric_benchmark(data_source_type="ADMIN_CONFIGURED",
        sample_size=None, observation_period_start=None, observation_period_end=None),))
    result = calculate(source_metrics=normalize_metric_evidence(make_metric_evidence()), benchmarks=registry)
    assert result.estimated_metrics.estimated_total_spend.value is None
    assert "missing_verified_cpm_benchmark" in result.estimated_metrics.estimated_total_spend.reason_codes
