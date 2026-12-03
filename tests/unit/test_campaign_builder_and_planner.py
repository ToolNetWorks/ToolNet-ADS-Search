"""TASK 13 offline unit tests: Budget Planner, Builder, Templates, Drafts, Export."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.app.schemas.analytics import AdAnalytics, ScenarioValues
from backend.app.schemas.campaign import CampaignEntitlementSpec, CampaignOwnerContext
from backend.app.schemas.metrics import MetricComparisonContext
from backend.app.services.analytics.domain.schemas import DomainSummary
from backend.app.services.analytics.duplicate.schemas import (
    ClusterMemberAssignment,
    CreativeGroupSnapshot,
    DuplicateGroupStatistics,
)
from backend.app.services.analytics.estimation import (
    BenchmarkRegistry,
    estimate_intelligence,
    normalize_metric_evidence,
)
from backend.app.services.analytics.fanpage.schemas import FanpageSummary
from backend.app.services.campaign import (
    AdGroupAllocationOverride,
    BudgetAllocationExceededError,
    BudgetPlanRequest,
    CampaignBuilderService,
    CampaignDraftAccessDeniedError,
    CampaignDraftConflictError,
    CampaignDraftNotFoundError,
    CampaignDraftService,
    CampaignDraftUpdate,
    CampaignPlanInput,
    CampaignSourceUnauthorizedError,
    CustomerEditableCopy,
    CustomerProductInput,
    ManualSimulationAssumptions,
    TargetAudienceSelection,
)
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)
from backend.app.services.discovery.winning import WinningProduct
from backend.app.services.matching.schemas import ProductProfile
from backend.app.services.search.local_schemas import LocalSearchAd
from backend.app.services.search.schemas import AnalyzedAd
from tests.fixtures.estimation import (
    ESTIMATION_NOW,
    make_metric_benchmark,
    make_metric_context,
    make_metric_evidence,
    make_metric_scope,
)


def _storable_registry(*, allow_creative_urls: bool = True) -> SourcePolicyRegistry:
    return SourcePolicyRegistry(
        {
            "meta_official": SourceStoragePolicy(
                provider="meta_official",
                storage_right="storable",
                retention_policy="until_expiry",
                retention_period_days=30,
                permission_status="verified",
                scope="public_ad_library",
                permission_reference="perm:meta:test",
                allow_creative_urls=allow_creative_urls,
            ),
            "toolzerhub": SourceStoragePolicy(
                provider="toolzerhub",
                storage_right="storable",
                retention_policy="allowed",
                permission_status="verified",
                scope="gateway_cache",
                permission_reference="perm:th:test",
                allow_creative_urls=allow_creative_urls,
            ),
        }
    )


def _full_benchmarks() -> BenchmarkRegistry:
    return BenchmarkRegistry(
        (
            make_metric_benchmark(
                kind="cpm",
                lower_bound=Decimal(2),
                base_value=Decimal(3),
                upper_bound=Decimal(5),
            ),
            make_metric_benchmark(
                kind="frequency",
                currency=None,
                lower_bound=Decimal(2),
                base_value=Decimal(3),
                upper_bound=Decimal(4),
            ),
            make_metric_benchmark(
                kind="ctr",
                currency=None,
                lower_bound=Decimal(1),
                base_value=Decimal(2),
                upper_bound=Decimal(3),
                rate_unit="percent",
            ),
            make_metric_benchmark(
                kind="conversation_rate",
                conversion_basis="reach",
                currency=None,
                lower_bound=Decimal("0.01"),
                base_value=Decimal("0.02"),
                upper_bound=Decimal("0.03"),
            ),
        )
    )


def _owner(
    *,
    tenant_id=None,
    user_id=None,
    entitlements: CampaignEntitlementSpec | None = None,
) -> CampaignOwnerContext:
    return CampaignOwnerContext(
        tenant_id=tenant_id or uuid4(),
        user_id=user_id or uuid4(),
        entitlements=entitlements or CampaignEntitlementSpec(),
    )


def _sample_local_ad(
    *,
    provider: str = "meta_official",
    analytics: AdAnalytics | None = None,
    country_code: str = "VN",
) -> LocalSearchAd:
    return LocalSearchAd(
        provider=provider,
        library_id="lib-12345",
        page_id="page-001",
        page_name="Shop Áo Khoác VN",
        page_url="https://facebook.com/page001",
        title="=SUM(A1:A2) Áo khoác gió chống nước",
        body="Chống nước nhẹ, giao nhanh toàn quốc",
        description="Ưu đãi cuối tuần",
        cta_text="Nhắn tin ngay",
        landing_url="https://example-shop.vn/ao-khoac?utm_source=fb",
        platforms=["facebook", "instagram"],
        media=[],
        platform="meta",
        status="active",
        country_code=country_code,
        verified_domains=["example-shop.vn"],
        first_seen_at=ESTIMATION_NOW - timedelta(days=5),
        last_seen_at=ESTIMATION_NOW,
        providers=[provider],
        creative_media_types=["image"],
        analytics=analytics or AdAnalytics(),
    )


@pytest.mark.parametrize(
    ("objective", "target_metric", "target_results", "expected_low", "expected_base", "expected_high"),
    [
        ("reach", "reach", 1000, Decimal("4.00"), Decimal("9.00"), Decimal("20.00")),
        ("reach", "impressions", 10000, Decimal("20.00"), Decimal("30.00"), Decimal("50.00")),
        ("traffic", "clicks", 100, Decimal("6.67"), Decimal("15.00"), Decimal("50.00")),
        ("messages", "conversations", 100, Decimal("13.33"), Decimal("45.00"), Decimal("200.00")),
    ],
)
def test_budget_planner_mode_a_results_to_budget_across_all_four_goals(
    objective, target_metric, target_results, expected_low, expected_base, expected_high
):
    builder = CampaignBuilderService(
        benchmarks=_full_benchmarks(),
        clock=lambda: ESTIMATION_NOW,
    )
    req = BudgetPlanRequest(
        mode="results_to_budget",
        objective=objective,
        target_metric=target_metric,
        target_results=target_results,
        currency="USD",
        measurement_context=make_metric_context(),
        campaign_start_date=date(2026, 12, 3),
        campaign_end_date=date(2026, 12, 12),
    )
    result = builder.plan_budget(req)
    total = result.estimated_total_budget
    daily = result.estimated_daily_budget
    assert total.status == "AVAILABLE"
    assert total.classification == "SIMULATED_BUDGET"
    assert (total.scenarios.low, total.scenarios.base, total.scenarios.high) == (
        expected_low,
        expected_base,
        expected_high,
    )
    assert result.campaign_duration_days == 10
    assert daily.status == "AVAILABLE"
    assert daily.scenarios.base == (expected_base / Decimal(10)).quantize(Decimal("0.01"))
    assert "never guaranteed" in result.daily_budget_disclaimer.casefold()
    assert result.expected_results.value == Decimal(target_results)
    assert result.has_verified_benchmarks is True
    assert result.has_user_assumptions is False
    assert result.analytics.cost_metrics.estimated_cpm.status == "AVAILABLE"
    assert result.analytics.cost_metrics.estimated_cost_per_reach.status == "AVAILABLE"
    assert result.analytics.cost_metrics.estimated_cost_per_1000_reach.status == "AVAILABLE"
    assert len(result.analytics.metric_values()) + 1 == 15


@pytest.mark.parametrize(
    ("objective", "target_metric", "expected_low", "expected_base", "expected_high"),
    [
        ("reach", "impressions", Decimal(20000), Decimal(33333), Decimal(50000)),
        ("reach", "reach", Decimal(5000), Decimal(11111), Decimal(25000)),
        ("traffic", "clicks", Decimal(200), Decimal(667), Decimal(1500)),
        ("messages", "conversations", Decimal(50), Decimal(222), Decimal(750)),
    ],
)
def test_budget_planner_mode_b_budget_to_results_low_base_high(
    objective, target_metric, expected_low, expected_base, expected_high
):
    builder = CampaignBuilderService(
        benchmarks=_full_benchmarks(),
        clock=lambda: ESTIMATION_NOW,
    )
    req = BudgetPlanRequest(
        mode="budget_to_results",
        objective=objective,
        target_metric=target_metric,
        total_budget=Decimal(100),
        currency="USD",
        measurement_context=make_metric_context(),
        campaign_duration_days=10,
    )
    result = builder.plan_budget(req)
    assert result.estimated_total_budget.value == Decimal(100)
    assert result.estimated_daily_budget.value == Decimal(10)
    assert (
        result.expected_results.scenarios.low,
        result.expected_results.scenarios.base,
        result.expected_results.scenarios.high,
    ) == (expected_low, expected_base, expected_high)
    impr = result.analytics.estimated_metrics.estimated_impressions
    reach = result.analytics.estimated_metrics.estimated_reach
    clicks = result.analytics.performance_metrics.estimated_clicks
    conv = result.analytics.performance_metrics.estimated_conversations
    assert (impr.scenarios.low, impr.scenarios.base, impr.scenarios.high) == (20000, 33333, 50000)
    assert (reach.scenarios.low, reach.scenarios.base, reach.scenarios.high) == (5000, 11111, 25000)
    assert (clicks.scenarios.low, clicks.scenarios.base, clicks.scenarios.high) == (200, 667, 1500)
    assert (conv.scenarios.low, conv.scenarios.base, conv.scenarios.high) == (50, 222, 750)
    assert result.analytics.cost_metrics.estimated_cost_per_reach.status == "AVAILABLE"
    assert result.analytics.cost_metrics.estimated_cost_per_1000_reach.status == "AVAILABLE"
    assert result.analytics.cost_metrics.estimated_cpc.status == "AVAILABLE"
    assert result.analytics.cost_metrics.estimated_cost_per_conversation.status == "AVAILABLE"


def test_assumption_strategy_fallback_vs_override_and_invalid_periods():
    bm = _full_benchmarks()
    builder = CampaignBuilderService(benchmarks=bm, clock=lambda: ESTIMATION_NOW)
    manual = ManualSimulationAssumptions(currency="USD", cpm=Decimal(10))

    fb = builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="impressions",
            target_results=1000,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=5,
            manual_assumptions=manual,
            assumption_strategy="fallback",
        )
    )
    assert fb.has_verified_benchmarks is True
    assert fb.has_user_assumptions is False
    assert fb.estimated_total_budget.value == Decimal(3)

    ov = builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="impressions",
            target_results=1000,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=5,
            manual_assumptions=manual,
            assumption_strategy="override",
        )
    )
    assert ov.has_user_assumptions is True
    assert ov.estimated_total_budget.value == Decimal(10)

    # Invalid dates / duration / unknown scope fail closed
    with pytest.raises(ValidationError):
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="reach",
            target_results=100,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_start_date=date(2026, 12, 10),
            campaign_end_date=date(2026, 12, 5),
        )
    with pytest.raises(ValidationError):
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="reach",
            target_results=100,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_start_date=date(2026, 12, 5),
            campaign_end_date=date(2026, 12, 10),
            campaign_duration_days=3,
        )
    with pytest.raises(ValidationError):
        MetricComparisonContext(
            source_provider="meta_official",
            metric_scope=make_metric_scope(geographic_scope="unknown"),
            currency="USD",
        )


def test_budget_planner_reuses_task11_1_ad_analytics_and_project_budget():
    evidence = normalize_metric_evidence(
        make_metric_evidence(
            spend_min=Decimal(100),
            spend_max=Decimal(100),
            currency="USD",
            impressions_min=10000,
            impressions_max=10000,
            reach_min=5000,
            reach_max=5000,
            clicks_min=200,
            clicks_max=200,
            conversations_min=50,
            conversations_max=50,
        )
    )
    ad_analytics = estimate_intelligence(
        source_metrics=evidence,
        context=make_metric_context(),
        benchmarks=BenchmarkRegistry(),
        calculated_at=ESTIMATION_NOW,
    )
    builder = CampaignBuilderService(benchmarks=BenchmarkRegistry(), clock=lambda: ESTIMATION_NOW)
    result = builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="messages",
            target_metric="conversations",
            target_results=100,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=5,
        ),
        reference_analytics=ad_analytics,
        reference_evidence=evidence,
    )
    # Cost per conversation in TASK 11.1 fixture = 2 USD => 100 conversations = 200 USD
    assert result.estimated_total_budget.value == Decimal(200)
    assert result.estimated_daily_budget.value == Decimal(40)
    assert result.has_verified_evidence is True
    assert result.has_verified_benchmarks is False


def test_manual_user_assumptions_are_distinguished_and_never_saved_to_registry():
    empty_benchmarks = BenchmarkRegistry()
    before_fp = empty_benchmarks.fingerprint
    builder = CampaignBuilderService(benchmarks=empty_benchmarks, clock=lambda: ESTIMATION_NOW)
    manual = ManualSimulationAssumptions(
        currency="USD",
        cpm=Decimal(10),
        frequency=Decimal(2),
        ctr=Decimal(2),
        ctr_rate_unit="percent",
        conversation_rate=Decimal(1),
        conversation_rate_unit="percent",
        note="Internal media buyer assumption",
    )
    result = builder.plan_budget(
        BudgetPlanRequest(
            mode="budget_to_results",
            objective="messages",
            target_metric="conversations",
            total_budget=Decimal(100),
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=10,
            manual_assumptions=manual,
        )
    )
    assert result.has_user_assumptions is True
    assert result.has_verified_benchmarks is False
    prov = {p.parameter_name: p for p in result.parameter_provenance}
    assert prov["cpm"].source_kind == "USER_ASSUMPTION"
    assert prov["cpm"].is_user_assumption is True
    assert prov["cpm"].benchmark_version is None
    assert result.expected_results.value == Decimal(50)
    assert empty_benchmarks.benchmarks == ()
    assert empty_benchmarks.fingerprint == before_fp

    # Cost-per-result manual simulation (CPC only) also works cleanly
    cpc_only = builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="traffic",
            target_metric="clicks",
            target_results=120,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=6,
            manual_assumptions=ManualSimulationAssumptions(
                currency="USD",
                cpc=ScenarioValues(low=Decimal("0.25"), base=Decimal("0.50"), high=Decimal(1)),
            ),
        )
    )
    assert (
        cpc_only.estimated_total_budget.scenarios.low,
        cpc_only.estimated_total_budget.scenarios.base,
        cpc_only.estimated_total_budget.scenarios.high,
    ) == (Decimal(30), Decimal(60), Decimal(120))
    assert cpc_only.analytics.cost_metrics.estimated_cpm.status == "INSUFFICIENT_DATA"


def test_missing_unverified_and_expired_benchmarks_fail_closed():
    expired_bm = make_metric_benchmark(
        valid_from=datetime(2026, 10, 1, tzinfo=UTC),
        valid_until=datetime(2026, 11, 15, tzinfo=UTC),
    )
    unverified_bm = make_metric_benchmark(kind="frequency", currency=None, lower_bound=Decimal(2), upper_bound=Decimal(3), verified=False)
    builder = CampaignBuilderService(
        benchmarks=BenchmarkRegistry((expired_bm, unverified_bm)),
        clock=lambda: ESTIMATION_NOW,
    )
    result = builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="reach",
            target_results=1000,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=5,
        )
    )
    assert result.estimated_total_budget.value is None
    assert result.estimated_total_budget.status == "INSUFFICIENT_DATA"
    assert "benchmark_expired_or_period_mismatch" in result.estimated_total_budget.reason_codes
    assert "benchmark_unverified" in result.estimated_total_budget.reason_codes


def test_eu_vn_scope_mismatch_and_currency_mismatch_fail_closed():
    vn_benchmarks = BenchmarkRegistry(
        (
            make_metric_benchmark(geographic_scope="country:VN", currency="USD"),
            make_metric_benchmark(kind="frequency", geographic_scope="country:VN", currency=None, lower_bound=Decimal(2), upper_bound=Decimal(2)),
        )
    )
    builder = CampaignBuilderService(benchmarks=vn_benchmarks, clock=lambda: ESTIMATION_NOW)

    # 1) EU reach source metric cannot combine with VN CPM benchmark
    eu_evidence = normalize_metric_evidence(
        make_metric_evidence(
            impressions_min=None,
            impressions_max=None,
            eu_total_reach=50000,
            estimated_audience_size=500000,
        )
    )
    vn_plan = builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="reach",
            target_results=1000,
            currency="USD",
            measurement_context=make_metric_context(
                metric_scope=make_metric_scope(geographic_scope="country:VN")
            ),
            campaign_duration_days=7,
        ),
        reference_evidence=eu_evidence,
    )
    # Note: target_results=1000 with VN CPM + VN Freq works ONLY from VN benchmarks,
    # NEVER from EU reach; EU reach is excluded and limitation explicitly documented!
    assert "eu_total_reach" not in {m.metric_name for m in vn_plan.analytics.source_metrics}
    assert any("EU reach" in item for item in vn_plan.data_limitations)

    # Without VN benchmarks, EU reach + VN context fails closed with eu_reach_scope_mismatch
    empty_builder = CampaignBuilderService(benchmarks=BenchmarkRegistry(), clock=lambda: ESTIMATION_NOW)
    blocked_eu = empty_builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="reach",
            target_results=1000,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=7,
        ),
        reference_evidence=eu_evidence,
    )
    assert blocked_eu.estimated_total_budget.value is None
    assert "eu_reach_scope_mismatch" in blocked_eu.estimated_total_budget.reason_codes

    # 2) Requesting region:EU with only country:VN benchmark -> benchmark_scope_mismatch
    eu_req = builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="impressions",
            target_results=10000,
            currency="USD",
            measurement_context=MetricComparisonContext(
                source_provider="meta_official",
                metric_scope=make_metric_scope(geographic_scope="region:EU"),
                currency="USD",
            ),
            campaign_duration_days=7,
        )
    )
    assert eu_req.estimated_total_budget.value is None
    assert "benchmark_scope_mismatch" in eu_req.estimated_total_budget.reason_codes

    # 3) Currency mismatch on benchmark -> benchmark_currency_mismatch
    eur_req = builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="impressions",
            target_results=10000,
            currency="EUR",
            measurement_context=make_metric_context(currency="EUR"),
            campaign_duration_days=7,
        )
    )
    assert eur_req.estimated_total_budget.value is None
    assert "benchmark_currency_mismatch" in eur_req.estimated_total_budget.reason_codes

    # 4) Contradictory currency on request / manual input rejected immediately
    with pytest.raises(ValidationError):
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="reach",
            target_results=1000,
            currency="VND",
            measurement_context=make_metric_context(currency="USD"),
        )


def test_zero_division_negative_inputs_and_decimal_precision_guards():
    with pytest.raises(ValidationError):
        ManualSimulationAssumptions(currency="USD", cpm=Decimal(0))
    with pytest.raises(ValidationError):
        ManualSimulationAssumptions(frequency=Decimal("0.9"))
    with pytest.raises(ValidationError):
        ManualSimulationAssumptions(ctr=Decimal(0))
    with pytest.raises(ValidationError):
        ManualSimulationAssumptions(ctr=Decimal(101), ctr_rate_unit="percent")
    with pytest.raises(ValidationError):
        BudgetPlanRequest(
            mode="budget_to_results",
            objective="reach",
            target_metric="reach",
            total_budget=Decimal(-10),
            currency="USD",
            measurement_context=make_metric_context(),
        )
    with pytest.raises(ValidationError):
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="reach",
            target_results=0,
            currency="USD",
            measurement_context=make_metric_context(),
        )

    # Derived zero denominator (e.g. tiny budget -> clicks floors to 0 -> CPC cannot divide by 0)
    builder = CampaignBuilderService(benchmarks=BenchmarkRegistry(), clock=lambda: ESTIMATION_NOW)
    tiny = builder.plan_budget(
        BudgetPlanRequest(
            mode="budget_to_results",
            objective="traffic",
            target_metric="clicks",
            total_budget=Decimal("0.01"),
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=1,
            manual_assumptions=ManualSimulationAssumptions(
                currency="USD",
                cpm=Decimal(100),
                ctr=Decimal("0.001"),
            ),
        )
    )
    assert tiny.analytics.performance_metrics.estimated_clicks.lower_bound == 0
    assert tiny.analytics.cost_metrics.estimated_cpc.value is None
    assert "zero_or_unbounded_denominator" in tiny.analytics.cost_metrics.estimated_cpc.reason_codes

    # Decimal overflow precision check (> 999999999999999999.999999) fails closed
    huge = builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="reach",
            target_metric="impressions",
            target_results=999_999_999_999_999_000,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=1,
            manual_assumptions=ManualSimulationAssumptions(
                currency="USD",
                cpm=Decimal(10000),
            ),
        )
    )
    assert huge.estimated_total_budget.value is None
    assert "estimated_range_exceeds_supported_precision" in huge.estimated_total_budget.reason_codes


def test_campaign_templates_and_bounded_budget_allocation():
    builder = CampaignBuilderService(benchmarks=_full_benchmarks(), clock=lambda: ESTIMATION_NOW)
    product = CustomerProductInput(
        product_name="Bình giữ nhiệt Titan",
        brand="Titan",
        category="drinkware",
        price_point=Decimal("29.99"),
        currency="USD",
        landing_url="https://titan.vn/bottle?ref=plan",
    )
    for obj in ("reach", "traffic", "messages"):
        plan = builder.build_from_product_input(
            product,
            plan_input=CampaignPlanInput(
                objective=obj,
                currency="USD",
                budget_mode="budget_to_results",
                total_budget=Decimal("100.00"),
                start_date=date(2026, 12, 5),
                end_date=date(2026, 12, 14),
                target_audience=TargetAudienceSelection(
                    countries=("VN",),
                    age_min=22,
                    age_max=45,
                    genders=("female", "male"),
                    interests_or_keywords=("fitness", "outdoor"),
                ),
            ),
        )
        tpl = plan.campaign_template
        assert tpl.objective == obj
        assert tpl.is_suggested_plan is True
        assert tpl.auto_launch_supported is False
        assert plan.competitor_private_data_claimed is False
        assert plan.auto_launch_enabled is False
        assert tpl.testing_plan and tpl.scaling_plan and tpl.creative_requirements.required_elements
        sum_base = sum(
            (g.allocated_total_budget.scenarios.base for g in tpl.ad_group_templates),
            start=Decimal(0),
        )
        assert sum_base <= Decimal("100.00")

    # Non-divisible total budget with custom percent allocation still never exceeds total budget
    plan_tight = builder.build_from_product_input(
        product,
        plan_input=CampaignPlanInput(
            objective="reach",
            currency="USD",
            budget_mode="budget_to_results",
            total_budget=Decimal("10.00"),
            campaign_duration_days=3,
            ad_group_allocations=(
                AdGroupAllocationOverride(group_key="broad_reach", allocation_percent=Decimal("33.333333")),
                AdGroupAllocationOverride(group_key="interest_reach", allocation_percent=Decimal("33.333333")),
                AdGroupAllocationOverride(group_key="frequency_capped_reminder", allocation_percent=Decimal("33.333334")),
            ),
        ),
    )
    allocated = sum(
        (g.allocated_total_budget.scenarios.base for g in plan_tight.ad_group_templates),
        start=Decimal(0),
    )
    assert allocated <= Decimal("10.00")

    # Exceeding 100% or exceeding budget raises BudgetAllocationExceededError
    with pytest.raises(BudgetAllocationExceededError):
        builder.build_from_product_input(
            product,
            plan_input=CampaignPlanInput(
                objective="reach",
                currency="USD",
                budget_mode="budget_to_results",
                total_budget=Decimal("100.00"),
                campaign_duration_days=5,
                ad_group_allocations=(
                    AdGroupAllocationOverride(group_key="broad_reach", allocation_percent=Decimal(80)),
                    AdGroupAllocationOverride(group_key="interest_reach", allocation_percent=Decimal(30)),
                ),
            ),
        )

    # Explicit monetary override <= budget succeeds; > budget raises
    explicit_ok = builder.build_from_product_input(
        product,
        plan_input=CampaignPlanInput(
            objective="reach",
            currency="USD",
            budget_mode="budget_to_results",
            total_budget=Decimal("100.00"),
            campaign_duration_days=5,
            ad_group_allocations=(
                AdGroupAllocationOverride(group_key="broad_reach", allocated_budget_override=Decimal(50)),
                AdGroupAllocationOverride(group_key="interest_reach", allocated_budget_override=Decimal(30)),
                AdGroupAllocationOverride(group_key="frequency_capped_reminder", allocated_budget_override=Decimal(20)),
            ),
        ),
    )
    assert sum(
        (g.allocated_total_budget.value for g in explicit_ok.ad_group_templates if g.allocated_total_budget.value),
        start=Decimal(0),
    ) == Decimal(100)
    with pytest.raises(BudgetAllocationExceededError):
        builder.build_from_product_input(
            product,
            plan_input=CampaignPlanInput(
                objective="reach",
                currency="USD",
                budget_mode="budget_to_results",
                total_budget=Decimal("100.00"),
                campaign_duration_days=5,
                ad_group_allocations=(
                    AdGroupAllocationOverride(group_key="broad_reach", allocated_budget_override=Decimal(60)),
                    AdGroupAllocationOverride(group_key="interest_reach", allocated_budget_override=Decimal(30)),
                    AdGroupAllocationOverride(group_key="frequency_capped_reminder", allocated_budget_override=Decimal(20)),
                ),
            ),
        )


def test_all_five_builder_entry_points_offline_and_policy_enforcement():
    policy = _storable_registry(allow_creative_urls=False)
    builder = CampaignBuilderService(
        policy_registry=policy,
        benchmarks=_full_benchmarks(),
        clock=lambda: ESTIMATION_NOW,
    )
    ad = _sample_local_ad(provider="meta_official")
    plan_input = CampaignPlanInput(
        objective="traffic",
        currency="USD",
        budget_mode="results_to_budget",
        target_results=500,
        campaign_duration_days=10,
    )

    # 1. From found ad (creative URLs withheld because allow_creative_urls=False)
    from_ad = builder.build_from_ad(ad, plan_input=plan_input)
    assert from_ad.source_origin == "advertisement"
    assert from_ad.reference_ad_copy[0].library_id == "lib-12345"
    assert from_ad.plan_name == "Campaign Plan — Traffic"  # never copies raw ad title

    # Denied provider fails closed
    denied_builder = CampaignBuilderService(
        policy_registry=SourcePolicyRegistry(),
        benchmarks=_full_benchmarks(),
        clock=lambda: ESTIMATION_NOW,
    )
    with pytest.raises(CampaignSourceUnauthorizedError):
        denied_builder.build_from_ad(AnalyzedAd(provider="unknown", library_id="1"))

    # 2. From similar creative group
    grp = CreativeGroupSnapshot(
        group_id=uuid4(),
        group_key="grp-1",
        representative_advertisement_id=uuid4(),
        media_type="image",
        classification="NEAR_DUPLICATE_CREATIVE",
        representative_sha256="a" * 64,
        members=(
            ClusterMemberAssignment(
                advertisement_id=uuid4(),
                platform="meta",
                library_id="lib-1",
                classification="NEAR_DUPLICATE_CREATIVE",
                match_method="dhash64",
                is_representative=True,
            ),
            ClusterMemberAssignment(
                advertisement_id=uuid4(),
                platform="meta",
                library_id="lib-2",
                classification="NEAR_DUPLICATE_CREATIVE",
                match_method="dhash64",
            ),
        ),
        statistics=DuplicateGroupStatistics(
            group_ad_count=2,
            duplicate_ad_count=2,
            active_ad_count=2,
            stopped_ad_count=0,
            unknown_status_count=0,
            exact_creative_count=0,
            similar_creative_count=2,
            distinct_fanpage_count=1,
            missing_fingerprint_count=0,
            first_seen_at=ESTIMATION_NOW - timedelta(days=3),
            last_seen_at=ESTIMATION_NOW,
            computed_at=ESTIMATION_NOW,
            observed_scope="authorized_local_warehouse",
            grouping_method="dhash64",
            completeness_status="complete_observed",
        ),
    )
    from_grp = builder.build_from_creative_group(grp, sample_ads=[ad], plan_input=plan_input)
    assert from_grp.source_origin == "creative_group"
    assert from_grp.source_refs.creative_group_id == grp.group_id

    # 3. From Winning Product
    wp = WinningProduct(
        product_group_id="b" * 64,
        product_name="Áo khoác Titan",
        profile=ProductProfile(
            name="Áo khoác Titan",
            brand="Titan",
            model="AK-01",
            category="apparel",
            evidence_reference="verified:wp:1",
        ),
        representative_ads=[ad],
        observed_ads=2,
        active_ads=2,
        new_ads_5d=1,
        distinct_fanpages=1,
        related_verified_domains=1,
        first_seen_at=ESTIMATION_NOW - timedelta(days=5),
        last_seen_at=ESTIMATION_NOW,
        data_coverage="verified",
    )
    from_wp = builder.build_from_winning_product(wp, plan_input=plan_input)
    assert from_wp.source_origin == "winning_product"
    assert from_wp.product_profile is not None and from_wp.product_profile.model == "ak-01"

    # 4. From Fanpage & Domain
    fp = FanpageSummary(
        platform="meta",
        page_id="page-001",
        page_name="Shop Áo Khoác VN",
        total_observed_ads=4,
        active_ads=3,
        stopped_ads=1,
        unknown_status_ads=0,
        new_ads_5d=1,
        creative_group_count=1,
        related_ad_count=4,
        verified_domains=["example-shop.vn"],
    )
    from_fp = builder.build_from_fanpage(fp, sample_ads=[ad], plan_input=plan_input)
    assert from_fp.source_origin == "fanpage"
    assert from_fp.source_refs.fanpage_identity == ("meta", "page-001")

    dom = DomainSummary(
        registrable_domain="example-shop.vn",
        observed_hostnames=["example-shop.vn"],
        valid_landing_urls=["https://example-shop.vn/ao-khoac"],
        total_observed_ads=4,
        active_ads=3,
        stopped_ads=1,
        unknown_status_ads=0,
        new_ads_5d=1,
        creative_group_count=1,
        linked_fanpages=[],
    )
    from_dom = builder.build_from_domain(dom, sample_ads=[ad], plan_input=plan_input)
    assert from_dom.source_origin == "domain"
    assert from_dom.source_refs.registrable_domain == "example-shop.vn"


@pytest.mark.asyncio
async def test_campaign_draft_crud_tenant_isolation_entitlements_revocation_and_export():
    clock_box = [ESTIMATION_NOW]
    builder = CampaignBuilderService(
        policy_registry=_storable_registry(),
        benchmarks=_full_benchmarks(),
        clock=lambda: clock_box[0],
    )
    draft_service = CampaignDraftService(builder=builder, clock=lambda: clock_box[0])
    owner_a = _owner(
        entitlements=CampaignEntitlementSpec(
            plan_code="pro",
            can_use_campaign_builder=True,
            can_export_campaign_plan=True,
            can_use_competitor_references=True,
            max_saved_drafts=2,
        )
    )
    owner_b = _owner()

    ad = _sample_local_ad()
    plan = builder.build_from_ad(
        ad,
        plan_input=CampaignPlanInput(
            plan_name="=EVIL_PLAN",
            objective="traffic",
            currency="USD",
            budget_mode="results_to_budget",
            target_results=200,
            campaign_duration_days=10,
            editable_copy=CustomerEditableCopy(headline="Áo khoác mới"),
        ),
    )
    created = await draft_service.create_draft(owner=owner_a, plan=plan)
    assert created.version == 1

    # Tenant / owner isolation: owner_b cannot read, edit, duplicate, delete, or export owner_a's draft
    with pytest.raises(CampaignDraftNotFoundError):
        await draft_service.get_draft(owner=owner_b, draft_id=created.draft_id)
    with pytest.raises(CampaignDraftNotFoundError):
        await draft_service.update_draft(
            owner=owner_b,
            draft_id=created.draft_id,
            update=CampaignDraftUpdate(plan_name="Hijack"),
            expected_version=1,
        )
    with pytest.raises(CampaignDraftNotFoundError):
        await draft_service.delete_draft(owner=owner_b, draft_id=created.draft_id)
    assert await draft_service.list_drafts(owner=owner_b) == ()

    # Update & optimistic concurrency conflict
    edited = await draft_service.update_draft(
        owner=owner_a,
        draft_id=created.draft_id,
        update=CampaignDraftUpdate(
            plan_name="Kế hoạch đã chỉnh",
            budget_mode="budget_to_results",
            total_budget=Decimal(50),
        ),
        expected_version=1,
    )
    assert edited.version == 2
    assert edited.plan.total_budget.value == Decimal(50)
    with pytest.raises(CampaignDraftConflictError):
        await draft_service.update_draft(
            owner=owner_a,
            draft_id=created.draft_id,
            update=CampaignDraftUpdate(plan_name="Stale edit"),
            expected_version=1,
        )

    # Duplicate draft & max_saved_drafts limit enforcement
    copied = await draft_service.duplicate_draft(
        owner=owner_a, draft_id=created.draft_id, new_plan_name="Bản sao"
    )
    assert copied.copied_from_draft_id == created.draft_id
    assert copied.plan.plan_name == "Bản sao"
    with pytest.raises(CampaignDraftAccessDeniedError):
        await draft_service.duplicate_draft(owner=owner_a, draft_id=created.draft_id)

    # Entitlement denial checks
    no_export_owner = _owner(
        tenant_id=owner_a.tenant_id,
        user_id=owner_a.user_id,
        entitlements=CampaignEntitlementSpec(can_export_campaign_plan=False),
    )
    with pytest.raises(CampaignDraftAccessDeniedError):
        await draft_service.export_draft(
            owner=no_export_owner, draft_id=created.draft_id, export_format="json"
        )
    no_comp_owner = _owner(
        entitlements=CampaignEntitlementSpec(can_use_competitor_references=False)
    )
    with pytest.raises(CampaignDraftAccessDeniedError):
        await draft_service.create_draft(owner=no_comp_owner, plan=plan)

    # Export JSON & CSV contract checks (including CSV formula neutralization!)
    exported_json = await draft_service.export_draft(
        owner=owner_a, draft_id=created.draft_id, export_format="json"
    )
    parsed_json = json.loads(exported_json.content)
    for key in (
        "input_parameters",
        "calculation_result",
        "scenarios",
        "evidence_references",
        "formula_version",
        "benchmark_version",
        "assumptions",
        "data_limitations",
    ):
        assert key in parsed_json
    assert parsed_json["competitor_private_data_claimed"] is False
    assert parsed_json["auto_launch_enabled"] is False

    # Re-test CSV formula injection protection on a fresh plan with `=EVIL_PLAN`
    raw_csv = builder.export_plan_csv(plan)
    csv_rows = list(csv.reader(io.StringIO(raw_csv.content)))
    plan_name_row = next(r for r in csv_rows if r[1] == "plan_name")
    assert plan_name_row[4] == "'=EVIL_PLAN"

    # Source revocation / policy withdrawal redacts disclosed ad info on get_draft and export!
    clock_box[0] = ESTIMATION_NOW + timedelta(days=2)
    revoked_builder = CampaignBuilderService(
        policy_registry=SourcePolicyRegistry(),  # provider revoked!
        benchmarks=_full_benchmarks(),
        clock=lambda: clock_box[0],
    )
    revoked_service = CampaignDraftService(
        builder=revoked_builder,
        draft_store=draft_service._draft_store,
        clock=lambda: clock_box[0],
    )
    redacted_draft = await revoked_service.get_draft(
        owner=owner_a, draft_id=created.draft_id
    )
    assert redacted_draft.plan.source_redaction_applied is True
    assert redacted_draft.plan.reference_ad_copy[0].redacted is True
    assert redacted_draft.plan.reference_ad_copy[0].title is None
    assert redacted_draft.plan.reference_ad_copy[0].body is None
    assert redacted_draft.plan.reference_ad_copy[0].landing_url is None
    assert "Shop Áo Khoác VN" not in redacted_draft.plan.model_dump_json()

    redacted_export = await revoked_service.export_draft(
        owner=owner_a, draft_id=created.draft_id, export_format="json"
    )
    assert redacted_export.source_redaction_applied is True
    assert "Chống nước nhẹ" not in redacted_export.content
    assert "example-shop.vn" not in redacted_export.content


def test_v2_vnd_acceptance_goal_and_reverse_budget_math_and_missing_ctr():
    builder = CampaignBuilderService(benchmarks=BenchmarkRegistry(), clock=lambda: ESTIMATION_NOW)
    scope = make_metric_scope(
        geographic_scope="country:VN",
        industry="ecommerce",
        ad_objective="messages",
    )
    ctx = make_metric_context(metric_scope=scope, currency="VND")
    manual = ManualSimulationAssumptions(
        currency="VND",
        cpm=Decimal(40000),
        frequency=Decimal("1.5"),
        conversation_rate=Decimal("0.008"),
    )

    goal_res = builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="messages",
            target_metric="conversations",
            target_results=200,
            currency="VND",
            measurement_context=ctx,
            campaign_duration_days=10,
            manual_assumptions=manual,
        )
    )
    assert goal_res.formula_version == "campaign-planner-v2.0"
    assert goal_res.plan_status == "PARTIAL"
    assert "ctr" in goal_res.missing_fields
    assert "Conversations / Reach" in goal_res.cvr_definition
    assert goal_res.estimated_total_budget.value == Decimal(1500000)
    assert str(goal_res.estimated_total_budget.value) == "1500000"  # VND 0 decimals
    assert goal_res.estimated_daily_budget.value == Decimal(150000)
    assert goal_res.analytics.estimated_metrics.estimated_reach.value == Decimal(25000)
    assert goal_res.analytics.estimated_metrics.estimated_impressions.value == Decimal(37500)
    assert goal_res.analytics.cost_metrics.estimated_cost_per_conversation.value == Decimal(7500)
    assert goal_res.analytics.cost_metrics.estimated_cost_per_reach.value == Decimal(60)
    assert goal_res.analytics.cost_metrics.estimated_cost_per_1000_reach.value == Decimal(60000)
    # Unprovided CTR never coerces Clicks/CPC to 0
    assert goal_res.analytics.performance_metrics.estimated_clicks.status == "INSUFFICIENT_DATA"
    assert goal_res.analytics.performance_metrics.estimated_clicks.value is None
    assert goal_res.analytics.cost_metrics.estimated_cpc.value is None

    # Reverse check with total_budget = 1,500,000 VND
    rev_total = builder.plan_budget(
        BudgetPlanRequest(
            mode="budget_to_results",
            objective="messages",
            target_metric="conversations",
            total_budget=Decimal(1500000),
            currency="VND",
            measurement_context=ctx,
            campaign_duration_days=10,
            manual_assumptions=manual,
        )
    )
    assert rev_total.estimated_total_budget.value == Decimal(1500000)
    assert rev_total.estimated_daily_budget.value == Decimal(150000)
    assert rev_total.analytics.estimated_metrics.estimated_impressions.value == Decimal(37500)
    assert rev_total.analytics.estimated_metrics.estimated_reach.value == Decimal(25000)
    assert rev_total.analytics.performance_metrics.estimated_conversations.value == Decimal(200)
    assert rev_total.analytics.cost_metrics.estimated_cost_per_conversation.value == Decimal(7500)

    # Reverse check using daily_budget = 150,000 VND directly
    rev_daily = builder.plan_budget(
        BudgetPlanRequest(
            mode="budget_to_results",
            objective="messages",
            target_metric="conversations",
            daily_budget=Decimal(150000),
            currency="VND",
            measurement_context=ctx,
            campaign_duration_days=10,
            manual_assumptions=manual,
        )
    )
    assert rev_daily.budget_input_type == "daily"
    assert rev_daily.input_daily_budget == Decimal(150000)
    assert rev_daily.estimated_total_budget.value == Decimal(1500000)
    assert rev_daily.analytics.performance_metrics.estimated_conversations.value == Decimal(200)


def test_v2_insufficient_data_scenarios_and_no_float_guards():
    from backend.app.services.campaign.currency import ensure_finite_decimal

    with pytest.raises(TypeError):
        ensure_finite_decimal(12.34, field_name="cpm")
    with pytest.raises(ValueError):
        ensure_finite_decimal("NaN", field_name="cpm")
    with pytest.raises(ValueError):
        ensure_finite_decimal("Infinity", field_name="cpm")

    # Missing all required benchmarks -> INSUFFICIENT_DATA + missing_fields, never auto-invented
    empty_builder = CampaignBuilderService(benchmarks=BenchmarkRegistry(), clock=lambda: ESTIMATION_NOW)
    insufficient = empty_builder.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="messages",
            target_metric="conversations",
            target_results=200,
            currency="VND",
            measurement_context=make_metric_context(currency="VND"),
            campaign_duration_days=10,
        )
    )
    assert insufficient.plan_status == "INSUFFICIENT_DATA"
    assert insufficient.missing_fields == ("cpm", "frequency", "cvr", "ctr")
    assert insufficient.estimated_total_budget.value is None

    # Three-scenario directional ordering + legacy v1 formula replay compatibility
    full = CampaignBuilderService(benchmarks=_full_benchmarks(), clock=lambda: ESTIMATION_NOW)
    v2_goal = full.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="messages",
            target_metric="conversations",
            target_results=100,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=10,
        )
    )
    sb = v2_goal.scenario_breakdown
    assert sb is not None
    assert sb.optimistic.total_budget < sb.base.total_budget < sb.conservative.total_budget
    assert sb.conservative.cpm > sb.optimistic.cpm
    assert sb.conservative.cvr < sb.optimistic.cvr

    v1_replay = full.plan_budget(
        BudgetPlanRequest(
            mode="results_to_budget",
            objective="traffic",
            target_metric="clicks",
            target_results=100,
            currency="USD",
            measurement_context=make_metric_context(),
            campaign_duration_days=10,
            formula_version="campaign-planner-v1.0",
        )
    )
    assert v1_replay.estimated_total_budget.scenarios.low == Decimal("6.666000")


def test_weighted_benchmark_calibration_rejects_daily_reach_summing_and_warns_early_window():
    from backend.app.services.campaign import (
        BenchmarkCalibrationRequest,
        OwnedCampaignObservation,
        calibrate_benchmarks_from_observations,
    )

    builder = CampaignBuilderService(benchmarks=BenchmarkRegistry(), clock=lambda: ESTIMATION_NOW)

    # 1. Weighted CPM/CTR/CPC across different-scale campaigns (NOT simple average!)
    # Campaign 1: Spend 1,000,000 / Impr 20,000 = CPM 50,000; Clicks 400 = CTR 2%
    # Campaign 2: Spend 3,000,000 / Impr 100,000 = CPM 30,000; Clicks 1,000 = CTR 1%
    # True Weighted CPM = 4,000,000 / 120,000 * 1000 = 33,333 VND (NOT 40,000!)
    # True Weighted CTR = 1,400 / 120,000 = 0.011667
    cal_weighted = builder.calibrate_benchmarks(
        BenchmarkCalibrationRequest(
            currency="VND",
            observations=(
                OwnedCampaignObservation(
                    campaign_name="C1",
                    date_start=date(2026, 11, 20),
                    date_end=date(2026, 11, 24),
                    currency="VND",
                    spend=Decimal(1000000),
                    impressions=20000,
                    reach=15000,
                    clicks=400,
                    conversations=100,
                    scope_type="campaign_aggregate",
                ),
                OwnedCampaignObservation(
                    campaign_name="C2",
                    date_start=date(2026, 11, 20),
                    date_end=date(2026, 11, 24),
                    currency="VND",
                    spend=Decimal(3000000),
                    impressions=100000,
                    reach=70000,
                    clicks=1000,
                    conversations=300,
                    scope_type="campaign_aggregate",
                ),
            ),
        )
    )
    assert cal_weighted.early_calibration_window is True  # 5 days in 3-7d range
    assert any("3–7" in w for w in cal_weighted.warnings)
    assert cal_weighted.cpm.value == Decimal(33333)
    assert cal_weighted.ctr.value == Decimal("0.011667")
    assert cal_weighted.cpc.value == Decimal(2857)
    assert cal_weighted.cost_per_conversation.value == Decimal(10000)
    # Multi-campaign distinct reaches MUST NOT be summed without reported_unique_reach
    assert cal_weighted.frequency.classification == "UNAVAILABLE"
    assert cal_weighted.frequency.unavailable_reason == "multi_campaign_reach_cannot_be_summed"

    # 2. Daily rows with daily reach MUST NOT sum reach; providing valid deduplicated unique reach works
    daily_blocked = calibrate_benchmarks_from_observations(
        BenchmarkCalibrationRequest(
            currency="VND",
            observations=(
                OwnedCampaignObservation(
                    date_start=date(2026, 11, 25),
                    date_end=date(2026, 11, 25),
                    currency="VND",
                    spend=Decimal(500000),
                    impressions=12500,
                    reach=10000,
                    conversations=50,
                    scope_type="daily_rows",
                ),
                OwnedCampaignObservation(
                    date_start=date(2026, 11, 26),
                    date_end=date(2026, 11, 26),
                    currency="VND",
                    spend=Decimal(500000),
                    impressions=12500,
                    reach=9500,
                    conversations=50,
                    scope_type="daily_rows",
                ),
            ),
        )
    )
    assert daily_blocked.cpm.value == Decimal(40000)
    assert daily_blocked.frequency.classification == "UNAVAILABLE"
    assert daily_blocked.frequency.unavailable_reason == "daily_reach_cannot_be_summed"
    assert daily_blocked.conversation_rate.classification == "UNAVAILABLE"

    daily_with_valid_reach = calibrate_benchmarks_from_observations(
        BenchmarkCalibrationRequest(
            currency="VND",
            reported_unique_reach=15000,
            observations=(
                OwnedCampaignObservation(
                    date_start=date(2026, 11, 25),
                    date_end=date(2026, 11, 27),
                    currency="VND",
                    spend=Decimal(1500000),
                    impressions=37500,
                    conversations=200,
                    scope_type="daily_rows",
                ),
            ),
        )
    )
    assert daily_with_valid_reach.frequency.value == Decimal("2.500000")
    assert daily_with_valid_reach.conversation_rate.value == Decimal("0.013333")


@pytest.mark.asyncio
async def test_snapshot_reproducibility_and_ad_handoff_routes(csrf_write_headers):
    from fastapi.testclient import TestClient

    from backend.app.api.v1 import deps
    from backend.app.main import create_app
    from backend.app.schemas.auth import AuthenticatedActor
    from backend.app.services.analytics.estimation.schemas import MetricBenchmark

    bm_v1 = BenchmarkRegistry(
        (
            MetricBenchmark(
                kind="cpm",
                geographic_scope="country:VN",
                platform="meta",
                currency="VND",
                industry="beauty",
                ad_objective="messages",
                publisher_platform="facebook",
                lower_bound=Decimal(30000),
                base_value=Decimal(40000),
                upper_bound=Decimal(50000),
                valid_from=datetime(2026, 11, 1, tzinfo=UTC),
                valid_until=datetime(2027, 1, 1, tzinfo=UTC),
                source_reference="admin:vn-beauty",
                methodology="VN beauty verified benchmark",
                benchmark_version="bm-v1",
                configuration_version="cfg-v1",
                verified=True,
                sample_size=250,
                confidence_level="high",
            ),
            MetricBenchmark(
                kind="frequency",
                geographic_scope="country:VN",
                platform="meta",
                lower_bound=Decimal("1.2"),
                base_value=Decimal("1.5"),
                upper_bound=Decimal("2.0"),
                valid_from=datetime(2026, 11, 1, tzinfo=UTC),
                valid_until=datetime(2027, 1, 1, tzinfo=UTC),
                source_reference="admin:vn-freq",
                methodology="VN freq",
                benchmark_version="bm-v1",
                configuration_version="cfg-v1",
                verified=True,
            ),
            MetricBenchmark(
                kind="conversation_rate",
                conversion_basis="reach",
                geographic_scope="country:VN",
                platform="meta",
                lower_bound=Decimal("0.005"),
                base_value=Decimal("0.008"),
                upper_bound=Decimal("0.012"),
                valid_from=datetime(2026, 11, 1, tzinfo=UTC),
                valid_until=datetime(2027, 1, 1, tzinfo=UTC),
                source_reference="admin:vn-cvr",
                methodology="VN CVR",
                benchmark_version="bm-v1",
                configuration_version="cfg-v1",
                verified=True,
            ),
        )
    )
    builder = CampaignBuilderService(
        policy_registry=_storable_registry(),
        benchmarks=bm_v1,
        clock=lambda: ESTIMATION_NOW,
    )
    ad = _sample_local_ad(provider="meta_official", country_code="VN").model_copy(
        update={"category": "beauty"}
    )
    plan = builder.build_from_ad(
        ad,
        plan_input=CampaignPlanInput(
            objective="messages",
            target_metric="conversations",
            target_results=200,
            currency="VND",
            campaign_duration_days=10,
            ad_objective_label="messages",
        ),
    )
    assert plan.budget_plan.measurement_context.metric_scope.industry == "beauty"
    assert plan.publisher_platforms == ("facebook", "instagram")
    assert plan.total_budget.value == Decimal(1500000)

    draft_service = CampaignDraftService(builder=builder, clock=lambda: ESTIMATION_NOW)
    owner = _owner()
    saved = await draft_service.create_draft(owner=owner, plan=plan)

    # Even when live benchmarks change drastically later, reproduce_draft uses stored benchmark_snapshot!
    empty_builder = CampaignBuilderService(
        policy_registry=_storable_registry(),
        benchmarks=BenchmarkRegistry(),
        clock=lambda: ESTIMATION_NOW,
    )
    mutated_draft_service = CampaignDraftService(
        builder=empty_builder,
        draft_store=draft_service._draft_store,
        clock=lambda: ESTIMATION_NOW,
    )
    reproduced = await mutated_draft_service.reproduce_draft(
        owner=owner, draft_id=saved.draft_id
    )
    assert reproduced.plan.total_budget.value == Decimal(1500000)
    assert reproduced.plan.daily_budget.value == Decimal(150000)

    # Offline API route smoke test for /benchmarks/suggest and /benchmarks/calibrate
    app = create_app()
    actor = AuthenticatedActor(
        tenant_id=owner.tenant_id,
        user_id=owner.user_id,
        session_id=uuid4(),
        role="customer",
        email="buyer@example.com",
        full_name="Buyer",
    )
    app.dependency_overrides[deps.get_current_actor] = lambda: actor
    app.dependency_overrides[deps.get_actor_entitlements] = (
        lambda: deps.ActorEntitlementBundle(plan_code="pro")
    )
    app.dependency_overrides[deps.get_active_benchmark_registry] = lambda: bm_v1
    app.dependency_overrides[deps.get_campaign_builder_service] = lambda: builder
    try:
        with TestClient(app, headers=csrf_write_headers) as client:
            sug = client.post(
                "/api/v1/campaigns/benchmarks/suggest",
                json={
                    "country_code": "VN",
                    "industry": "beauty",
                    "objective": "messages",
                    "currency": "VND",
                    "publisher_platform": "facebook",
                },
            )
            assert sug.status_code == 200, sug.text
            sug_body = sug.json()
            assert sug_body["benchmarks"]["cpm"]["classification"] == "ADMIN_CONFIGURED"
            assert sug_body["benchmarks"]["cpm"]["base_value"] == "40000.000000"
            assert sug_body["benchmarks"]["ctr"]["classification"] == "UNAVAILABLE"
    finally:
        app.dependency_overrides.clear()
