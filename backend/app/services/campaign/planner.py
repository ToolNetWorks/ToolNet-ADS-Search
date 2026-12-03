"""Budget Planner reusing TASK 11.1 Decimal arithmetic, analytics, and benchmarks."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, cast

from backend.app.schemas.analytics import (
    AdAnalytics,
    AnalyticsMetric,
    BudgetProjection,
    BudgetTarget,
    CostMetrics,
    EstimatedMetrics,
    PerformanceMetrics,
)
from backend.app.schemas.metrics import (
    REACH_FORMULA_VERSION,
    SPEND_FORMULA_VERSION,
    MetricComparisonContext,
    SourceMetric,
)
from backend.app.services.analytics.estimation import (
    BenchmarkRegistry,
    MetricBenchmark,
    estimate_intelligence,
    project_budget,
)
from backend.app.services.analytics.estimation.arithmetic import (
    available,
    combine,
    unavailable,
)
from backend.app.services.campaign.engine_v2 import (
    ParamName,
    compute_v2_budget_outputs,
)
from backend.app.services.campaign.exceptions import CampaignBudgetError
from backend.app.services.campaign.schemas import (
    CAMPAIGN_PLAN_FORMULA_VERSION,
    AssumptionSourceKind,
    BenchmarkIntelligenceClassification,
    BenchmarkSnapshotParameter,
    BudgetPlanRequest,
    BudgetPlanResult,
    ConfidenceLevel,
    ParameterProvenance,
)

_PARAM_UNITS: dict[ParamName, tuple[str, bool]] = {
    "cpm": ("currency_per_1000_impressions", True),
    "frequency": ("ratio", False),
    "ctr": ("fraction", False),
    "conversation_rate": ("fraction", False),
    "cost_per_reach": ("currency_per_person", True),
    "cpc": ("currency_per_click", True),
    "cost_per_conversation": ("currency_per_conversation", True),
}


def calculate_budget_plan(
    request: BudgetPlanRequest,
    *,
    benchmarks: BenchmarkRegistry,
    evaluated_at: datetime,
    reference_analytics: AdAnalytics | None = None,
    reference_evidence: Sequence[SourceMetric] = (),
    retention_expires_at: datetime | None = None,
) -> BudgetPlanResult:
    """Compute Mode A (Results->Budget) or Mode B (Budget->Results) Low/Base/High plans."""

    if evaluated_at.tzinfo is None or evaluated_at.utcoffset() is None:
        raise CampaignBudgetError()
    now = evaluated_at.astimezone(UTC)

    limitations: list[str] = [
        "Low/Base/High are model planning scenarios, not calibrated confidence intervals or performance guarantees.",
        "Average daily budget is total planned budget divided by inclusive campaign days; Meta daily spend fluctuates.",
        "Simulated budgets and expected results never represent a competitor's real Campaign, Ad Set, or private budget.",
    ]
    assumptions: list[str] = []

    retention_expired = retention_expires_at is not None and retention_expires_at <= now
    if retention_expired:
        limitations.append(
            "Referenced advertisement retention has expired; source ad metrics were excluded."
        )

    eu_scope_mismatch = _detect_eu_scope_mismatch(
        context=request.measurement_context,
        reference_analytics=reference_analytics,
        reference_evidence=reference_evidence,
    )
    if eu_scope_mismatch:
        limitations.append(
            "EU reach (region:EU) cannot be combined with non-EU benchmarks or used to infer non-EU budgets."
        )

    compatible_analytics: AdAnalytics | None = None
    if not retention_expired:
        compatible_analytics = _resolve_compatible_analytics(
            request=request,
            benchmarks=benchmarks,
            now=now,
            reference_analytics=reference_analytics,
            reference_evidence=reference_evidence,
            retention_expires_at=retention_expires_at,
            limitations=limitations,
        )

    benchmark_only_analytics = estimate_intelligence(
        source_metrics=(),
        context=request.measurement_context,
        benchmarks=benchmarks,
        calculated_at=now,
    )
    base_analytics = compatible_analytics or benchmark_only_analytics

    provenance_map: dict[ParamName, ParameterProvenance] = {}
    resolved_params: dict[ParamName, AnalyticsMetric] = {}
    resolved_benchmarks: list[MetricBenchmark] = []
    snapshot_items: list[BenchmarkSnapshotParameter] = []

    if request.benchmark_snapshot:
        by_name = {item.parameter_name: item for item in request.benchmark_snapshot}
        for param_name in _PARAM_UNITS:
            snap = by_name.get(param_name)
            prov, metric = _provenance_from_snapshot(param_name, snap, request=request)
            provenance_map[param_name] = prov
            resolved_params[param_name] = metric
            if snap is not None:
                snapshot_items.append(snap)
            if prov.source_kind == "USER_ASSUMPTION":
                assumptions.append(
                    f"{param_name} uses caller-supplied USER_ASSUMPTION (replayed from snapshot)."
                )
    else:
        for param_name in _PARAM_UNITS:
            prov, metric, bm = _resolve_parameter(
                param_name=param_name,
                request=request,
                base_analytics=base_analytics,
                benchmarks=benchmarks,
                now=now,
            )
            provenance_map[param_name] = prov
            resolved_params[param_name] = metric
            if bm is not None and prov.source_kind == "VERIFIED_BENCHMARK":
                resolved_benchmarks.append(bm)
            snapshot_items.append(
                _build_snapshot_param(
                    param_name=param_name,
                    prov=prov,
                    metric=metric,
                    bm=bm,
                    request=request,
                    updated_at=now,
                )
            )
            if prov.source_kind == "USER_ASSUMPTION":
                assumptions.append(
                    f"{param_name} uses caller-supplied USER_ASSUMPTION (not saved as a verified benchmark)."
                )

    if request.manual_assumptions is not None and request.manual_assumptions.note:
        assumptions.append(f"User simulation note: {request.manual_assumptions.note}")

    cpm_in = resolved_params["cpm"]
    freq_in = resolved_params["frequency"]
    ctr_in = resolved_params["ctr"]
    conv_in = resolved_params["conversation_rate"]
    cpr_in = resolved_params["cost_per_reach"]
    cpc_in = resolved_params["cpc"]
    cpconv_in = resolved_params["cost_per_conversation"]

    duration_days = request.resolved_duration_days
    days_decimal = Decimal(duration_days)
    days_metric = available(
        days_decimal,
        days_decimal,
        days_decimal,
        unit="days",
        references=("campaign_duration_days",),
        methodology="Inclusive planned campaign duration days.",
    )

    scenario_breakdown = None
    missing_fields: tuple[str, ...] = ()
    plan_status: Literal["AVAILABLE", "PARTIAL", "INSUFFICIENT_DATA"] = "INSUFFICIENT_DATA"

    if request.formula_version == "campaign-planner-v1.0":
        legacy_total = request.resolved_total_budget_input
        legacy_req = (
            request.model_copy(update={"total_budget": legacy_total, "daily_budget": None})
            if request.mode == "budget_to_results" and legacy_total is not None
            else request
        )
        if legacy_req.mode == "results_to_budget":
            spend, impressions, reach, clicks, conversations, expected_results = _plan_results_to_budget(
                request=legacy_req,
                now=now,
                compatible_analytics=compatible_analytics,
                provenance_map=provenance_map,
                cpm_in=cpm_in,
                freq_in=freq_in,
                ctr_in=ctr_in,
                conv_in=conv_in,
                cpr_in=cpr_in,
                cpc_in=cpc_in,
                cpconv_in=cpconv_in,
            )
        else:
            spend, impressions, reach, clicks, conversations, expected_results = _plan_budget_to_results(
                request=legacy_req,
                provenance_map=provenance_map,
                cpm_in=cpm_in,
                freq_in=freq_in,
                ctr_in=ctr_in,
                conv_in=conv_in,
                cpr_in=cpr_in,
                cpc_in=cpc_in,
                cpconv_in=cpconv_in,
            )

        if spend.status == "AVAILABLE":
            spend = spend.model_copy(update={"classification": "SIMULATED_BUDGET"})

        if eu_scope_mismatch:
            spend = _append_reason_if_unavailable(spend, "eu_reach_scope_mismatch")
            reach = _append_reason_if_unavailable(reach, "eu_reach_scope_mismatch")
            expected_results = _append_reason_if_unavailable(
                expected_results, "eu_reach_scope_mismatch"
            )

        daily_spend = combine(
            spend,
            days_metric,
            operation="divide",
            unit="currency_per_day",
            currency=request.currency,
            methodology="Average Daily Budget = Total Planned Budget / Campaign Duration Days; Meta daily spend fluctuates.",
        )
        if daily_spend.status == "AVAILABLE":
            daily_spend = daily_spend.model_copy(
                update={"classification": "SIMULATED_BUDGET"}
            )

        out_cpm = _choose(
            cpm_in,
            combine(
                spend,
                impressions,
                operation="divide",
                scale=Decimal(1000),
                unit="currency_per_1000_impressions",
                currency=request.currency,
                methodology="CPM = Spend / Impressions × 1000.",
            ),
        )
        out_freq = _choose(
            freq_in,
            combine(
                impressions,
                reach,
                operation="divide",
                unit="ratio",
                methodology="Frequency = Impressions / Reach.",
            ),
        )
        out_ctr = _choose(
            ctr_in,
            combine(
                clicks,
                impressions,
                operation="divide",
                unit="fraction",
                methodology="CTR = Clicks / Impressions.",
            ),
        )
        out_conv = _choose(
            conv_in,
            combine(
                conversations,
                reach,
                operation="divide",
                unit="fraction",
                methodology="Conversation Conversion Rate = Conversations / Reach.",
            ),
        )
        out_cpr = _choose(
            combine(
                spend,
                reach,
                operation="divide",
                unit="currency_per_person",
                currency=request.currency,
                methodology="Cost Per Reach = Spend / Reach.",
            ),
            cpr_in,
        )
        thousand = available(
            Decimal(1000),
            Decimal(1000),
            Decimal(1000),
            unit="scale",
            references=("constant_1000",),
            methodology="Scale factor 1,000 reached people.",
        )
        out_cp1k_reach = _choose(
            combine(
                spend,
                reach,
                operation="divide",
                scale=Decimal(1000),
                unit="currency_per_1000_people",
                currency=request.currency,
                methodology="Cost Per 1,000 Reach = Spend / Reach × 1000.",
            ),
            combine(
                out_cpr,
                thousand,
                operation="multiply",
                unit="currency_per_1000_people",
                currency=request.currency,
                methodology="Cost Per 1,000 Reach = Cost Per Reach × 1000.",
            ),
        )
        out_cpc = _choose(
            combine(
                spend,
                clicks,
                operation="divide",
                unit="currency_per_click",
                currency=request.currency,
                methodology="CPC = Spend / Clicks.",
            ),
            cpc_in,
        )
        out_cpconv = _choose(
            combine(
                spend,
                conversations,
                operation="divide",
                unit="currency_per_conversation",
                currency=request.currency,
                methodology="Cost Per Conversation = Spend / Conversations.",
            ),
            cpconv_in,
        )
        core_labels: tuple[tuple[ParamName, str], ...] = (
            ("cpm", "cpm"),
            ("frequency", "frequency"),
            ("ctr", "ctr"),
            ("conversation_rate", "cvr"),
        )
        if spend.status == "AVAILABLE" and expected_results.status == "AVAILABLE":
            plan_status = "AVAILABLE" if all(resolved_params[pkey].status == "AVAILABLE" for pkey, _ in core_labels) else "PARTIAL"
        missing_fields = tuple(
            label
            for pkey, label in core_labels
            if resolved_params[pkey].status != "AVAILABLE"
        )
    else:
        direct_projected: AnalyticsMetric | None = None
        if (
            request.mode == "results_to_budget"
            and request.target_metric in {"reach", "clicks", "conversations"}
            and request.target_results is not None
            and compatible_analytics is not None
            and not _user_overrode_cost_path(request, provenance_map)
        ):
            proj = project_budget(
                compatible_analytics,
                target=BudgetTarget(
                    metric=cast(Literal["reach", "clicks", "conversations"], request.target_metric),
                    amount=Decimal(request.target_results),
                ),
                evaluated_at=now,
            )
            if proj.projected_budget.status == "AVAILABLE":
                direct_projected = proj.projected_budget

        v2 = compute_v2_budget_outputs(
            request=request,
            resolved_params=resolved_params,
            provenance_map=provenance_map,
            direct_projected=direct_projected,
        )
        spend = v2.spend
        daily_spend = v2.daily_spend
        impressions = v2.impressions
        reach = v2.reach
        out_freq = v2.frequency
        out_ctr = v2.ctr
        clicks = v2.clicks
        out_conv = v2.cvr
        conversations = v2.conversations
        out_cpm = v2.cpm
        out_cpc = v2.cpc
        out_cpr = v2.cost_per_reach
        out_cp1k_reach = v2.cost_per_1000_reach
        out_cpconv = v2.cost_per_conversation
        expected_results = v2.expected_results
        scenario_breakdown = v2.scenario_breakdown
        plan_status = v2.plan_status
        missing_fields = v2.missing_fields

        if eu_scope_mismatch:
            spend = _append_reason_if_unavailable(spend, "eu_reach_scope_mismatch")
            reach = _append_reason_if_unavailable(reach, "eu_reach_scope_mismatch")
            expected_results = _append_reason_if_unavailable(
                expected_results, "eu_reach_scope_mismatch"
            )

    budget_target: BudgetTarget | None = None
    if (
        request.mode == "results_to_budget"
        and request.target_metric in {"reach", "clicks", "conversations"}
        and request.target_results is not None
    ):
        budget_target = BudgetTarget(
            metric=cast(
                Literal["reach", "clicks", "conversations"], request.target_metric
            ),
            amount=Decimal(request.target_results),
        )

    assembled = AdAnalytics(
        comparison_context=request.measurement_context,
        source_metrics=compatible_analytics.source_metrics
        if compatible_analytics is not None
        else (),
        estimated_metrics=EstimatedMetrics(
            estimated_total_spend=spend,
            estimated_daily_spend=daily_spend,
            estimated_impressions=impressions,
            estimated_reach=reach,
            estimated_frequency=out_freq,
        ),
        cost_metrics=CostMetrics(
            estimated_cpm=out_cpm,
            estimated_cost_per_reach=out_cpr,
            estimated_cost_per_1000_reach=out_cp1k_reach,
            estimated_cpc=out_cpc,
            estimated_cost_per_conversation=out_cpconv,
        ),
        performance_metrics=PerformanceMetrics(
            estimated_ctr=out_ctr,
            estimated_clicks=clicks,
            estimated_conversations=conversations,
            estimated_conversation_rate=out_conv,
        ),
        budget_projection=BudgetProjection(
            target=budget_target,
            projected_budget=spend,
        ),
        updated_at=now,
        benchmark_fingerprint=benchmarks.fingerprint,
        benchmark_configuration=tuple(
            bm.model_dump(mode="json") for bm in resolved_benchmarks
        ),
    )
    all_metrics = assembled.metric_values()
    available_metrics = [m for m in all_metrics if m.status == "AVAILABLE"]
    expiries = [m.expires_at for m in available_metrics if m.expires_at is not None]
    methods = sorted(
        {m.methodology for m in available_metrics if m.methodology}
        | {SPEND_FORMULA_VERSION, REACH_FORMULA_VERSION, CAMPAIGN_PLAN_FORMULA_VERSION}
    )
    evidences = sorted(
        {ref for m in available_metrics for ref in m.evidence_references}
    )
    data_quality: Literal["AVAILABLE", "PARTIAL", "INSUFFICIENT_DATA"] = (
        "AVAILABLE"
        if len(available_metrics) == len(all_metrics)
        else "PARTIAL" if available_metrics else "INSUFFICIENT_DATA"
    )
    assembled = assembled.model_copy(
        update={
            "data_quality": data_quality,
            "evidence": tuple(evidences),
            "calculation_methodology": tuple(methods),
            "expires_at": min(expiries) if expiries else None,
        }
    )

    provenances = tuple(provenance_map[name] for name in _PARAM_UNITS)
    snapshot_tuple = tuple(snapshot_items)
    benchmark_versions = tuple(
        sorted(
            {
                f"{item.parameter_name}:{item.version}/{item.configuration_version}"
                for item in snapshot_tuple
                if item.version and item.configuration_version
            }
        )
    )
    overall_confidence = _resolve_overall_confidence(plan_status=plan_status, snapshots=snapshot_tuple)
    return BudgetPlanResult(
        mode=request.mode,
        objective=request.objective,
        target_metric=request.target_metric,
        currency=request.currency,
        campaign_duration_days=duration_days,
        measurement_context=request.measurement_context,
        estimated_total_budget=spend,
        estimated_daily_budget=daily_spend,
        expected_results=expected_results,
        analytics=assembled,
        parameter_provenance=provenances,
        has_user_assumptions=any(
            p.source_kind == "USER_ASSUMPTION" for p in provenances
        ),
        has_verified_benchmarks=any(
            p.source_kind == "VERIFIED_BENCHMARK" for p in provenances
        ),
        has_verified_evidence=any(
            p.source_kind == "VERIFIED_EVIDENCE" for p in provenances
        ),
        formula_version=request.formula_version,
        plan_status=plan_status,
        missing_fields=missing_fields,
        budget_input_type=request.resolved_budget_input_type,
        input_daily_budget=request.daily_budget,
        scenario_breakdown=scenario_breakdown,
        benchmark_snapshot=snapshot_tuple,
        confidence_level=overall_confidence,
        benchmark_fingerprint=benchmarks.fingerprint,
        benchmark_versions=benchmark_versions,
        assumptions=tuple(dict.fromkeys(assumptions)),
        data_limitations=tuple(dict.fromkeys(limitations)),
    )


def _confidence_rank(level: ConfidenceLevel) -> int:
    return {"unavailable": 0, "low": 1, "medium": 2, "high": 3}[level]


def _resolve_overall_confidence(
    *,
    plan_status: Literal["AVAILABLE", "PARTIAL", "INSUFFICIENT_DATA"],
    snapshots: tuple[BenchmarkSnapshotParameter, ...],
) -> ConfidenceLevel:
    if plan_status == "INSUFFICIENT_DATA":
        return "unavailable"
    active = [s.confidence_level for s in snapshots if s.classification != "UNAVAILABLE"]
    if not active:
        return "unavailable"
    return min(active, key=_confidence_rank)


def _build_snapshot_param(
    *,
    param_name: ParamName,
    prov: ParameterProvenance,
    metric: AnalyticsMetric,
    bm: MetricBenchmark | None,
    request: BudgetPlanRequest,
    updated_at: datetime,
) -> BenchmarkSnapshotParameter:
    unit, is_money = _PARAM_UNITS[param_name]
    currency = request.currency if is_money else None
    scope = request.measurement_context.metric_scope
    country = (
        "EU"
        if scope.geographic_scope == "region:EU"
        else (scope.geographic_scope.removeprefix("country:") if scope.geographic_scope.startswith("country:") else scope.geographic_scope)
    )
    if metric.status != "AVAILABLE" or metric.scenarios is None:
        return BenchmarkSnapshotParameter(
            parameter_name=param_name,
            classification="UNAVAILABLE",
            unit=unit,
            currency=currency,
            country=country,
            industry=scope.industry,
            publisher_platform=request.publisher_platform or scope.platform,
            campaign_objective=scope.ad_objective or request.objective,
            confidence_level="unavailable",
            note=prov.note,
        )

    is_rate = param_name in {"ctr", "conversation_rate"}
    cons_val = metric.scenarios.low if is_rate else metric.scenarios.high
    opt_val = metric.scenarios.high if is_rate else metric.scenarios.low

    data_source: str | None
    if prov.source_kind == "USER_ASSUMPTION":
        classification: BenchmarkIntelligenceClassification = "USER_PROVIDED"
        conf: ConfidenceLevel = "low"
        data_source = prov.reference or "user_manual_input"
    elif prov.source_kind == "VERIFIED_BENCHMARK" and bm is not None:
        classification = bm.data_source_type
        conf = bm.confidence_level or ("medium" if bm.verified else "low")
        data_source = bm.source_reference
    elif metric.classification == "SOURCE_REPORTED":
        classification = "OBSERVED"
        conf = "high"
        data_source = prov.reference
    else:
        classification = "ESTIMATED"
        conf = "medium"
        data_source = prov.reference

    return BenchmarkSnapshotParameter(
        parameter_name=param_name,
        classification=classification,
        conversion_basis=prov.conversion_basis,
        unit=unit,
        currency=currency,
        conservative_value=cons_val,
        base_value=metric.scenarios.base,
        optimistic_value=opt_val,
        country=country,
        industry=(bm.industry if bm is not None and bm.industry is not None else scope.industry),
        publisher_platform=(bm.publisher_platform if bm is not None and bm.publisher_platform is not None else (request.publisher_platform or scope.platform)),
        campaign_objective=(bm.ad_objective if bm is not None and bm.ad_objective is not None else (scope.ad_objective or request.objective)),
        sample_size=bm.sample_size if bm is not None else None,
        data_source=data_source,
        confidence_level=conf,
        observation_period_start=bm.observation_period_start if bm is not None else scope.period_start,
        observation_period_end=bm.observation_period_end if bm is not None else scope.period_end,
        last_updated=(bm.last_updated if bm is not None and bm.last_updated is not None else updated_at),
        version=prov.benchmark_version or (bm.benchmark_version if bm is not None else None),
        configuration_version=prov.configuration_version or (bm.configuration_version if bm is not None else None),
        note=prov.note,
    )


def _provenance_from_snapshot(
    param_name: ParamName,
    snap: BenchmarkSnapshotParameter | None,
    *,
    request: BudgetPlanRequest,
) -> tuple[ParameterProvenance, AnalyticsMetric]:
    unit, is_money = _PARAM_UNITS[param_name]
    currency = request.currency if is_money else None
    if (
        snap is None
        or snap.classification == "UNAVAILABLE"
        or snap.conservative_value is None
        or snap.base_value is None
        or snap.optimistic_value is None
    ):
        metric = unavailable((snap.note if snap and snap.note else f"missing_snapshot_{param_name}"), unit=unit, currency=currency)
        return (
            ParameterProvenance(
                parameter_name=param_name,
                source_kind="UNAVAILABLE",
                metric=metric,
                is_user_assumption=False,
                note=snap.note if snap else "snapshot_missing",
            ),
            metric,
        )

    low = min(snap.conservative_value, snap.base_value, snap.optimistic_value)
    high = max(snap.conservative_value, snap.base_value, snap.optimistic_value)
    mid = min(high, max(low, snap.base_value))
    if snap.classification == "USER_PROVIDED":
        kind: AssumptionSourceKind = "USER_ASSUMPTION"
        cls_name: Literal["SOURCE_REPORTED", "SOURCE_ESTIMATED", "TOOLNET_ESTIMATED"] = "TOOLNET_ESTIMATED"
    elif snap.classification == "OBSERVED" and snap.version is None:
        kind = "VERIFIED_EVIDENCE"
        cls_name = "SOURCE_REPORTED"
    elif snap.classification == "ESTIMATED" and snap.version is None:
        kind = "VERIFIED_EVIDENCE"
        cls_name = "SOURCE_ESTIMATED"
    else:
        kind = "VERIFIED_BENCHMARK"
        cls_name = "TOOLNET_ESTIMATED"

    metric = available(
        low,
        mid,
        high,
        unit=unit,
        currency=currency,
        classification=cls_name,
        references=(snap.data_source or f"snapshot:{param_name}",),
        methodology=f"Replayed from stored {snap.classification} benchmark snapshot ({snap.version or 'snapshot'}).",
    )
    return (
        ParameterProvenance(
            parameter_name=param_name,
            source_kind=kind,
            conversion_basis=snap.conversion_basis or ("reach" if param_name == "conversation_rate" and kind == "USER_ASSUMPTION" else None),
            metric=metric,
            is_user_assumption=(kind == "USER_ASSUMPTION"),
            reference=snap.data_source,
            benchmark_version=snap.version,
            configuration_version=snap.configuration_version,
            note=snap.note,
        ),
        metric,
    )


def _detect_eu_scope_mismatch(
    *,
    context: MetricComparisonContext,
    reference_analytics: AdAnalytics | None,
    reference_evidence: Sequence[SourceMetric],
) -> bool:
    target_scope = context.metric_scope.geographic_scope
    if any(
        item.metric_name == "eu_total_reach" and target_scope != "region:EU"
        for item in reference_evidence
    ):
        return True
    if reference_analytics is not None:
        if any(
            item.metric_name == "eu_total_reach" and target_scope != "region:EU"
            for item in reference_analytics.source_metrics
        ):
            return True
        ref_ctx = reference_analytics.comparison_context
        if ref_ctx is not None:
            ref_scope = ref_ctx.metric_scope.geographic_scope
            if (ref_scope == "region:EU") != (target_scope == "region:EU"):
                return True
    return False


def _resolve_compatible_analytics(
    *,
    request: BudgetPlanRequest,
    benchmarks: BenchmarkRegistry,
    now: datetime,
    reference_analytics: AdAnalytics | None,
    reference_evidence: Sequence[SourceMetric],
    retention_expires_at: datetime | None,
    limitations: list[str],
) -> AdAnalytics | None:
    ctx = request.measurement_context
    if reference_evidence:
        filtered = tuple(
            item
            for item in reference_evidence
            if not (
                item.metric_name == "eu_total_reach"
                and ctx.metric_scope.geographic_scope != "region:EU"
            )
        )
        if filtered:
            return estimate_intelligence(
                source_metrics=filtered,
                context=ctx,
                benchmarks=benchmarks,
                calculated_at=now,
                retention_expires_at=retention_expires_at,
            )

    if reference_analytics is None:
        return None
    if (
        reference_analytics.expires_at is not None
        and reference_analytics.expires_at <= now
    ):
        limitations.append("Cached reference analytics have expired and were ignored.")
        return None
    ref_ctx = reference_analytics.comparison_context
    if ref_ctx is None:
        return None
    if ref_ctx.currency != ctx.currency:
        limitations.append(
            f"Reference analytics currency ({ref_ctx.currency}) differs from plan currency ({ctx.currency}); reference metrics excluded."
        )
        return None
    if ref_ctx.metric_scope != ctx.metric_scope or ref_ctx.source_provider != ctx.source_provider:
        limitations.append(
            "Reference analytics measurement scope or provider differs from plan context; reference metrics excluded."
        )
        return None
    return reference_analytics


def _resolve_parameter(
    *,
    param_name: ParamName,
    request: BudgetPlanRequest,
    base_analytics: AdAnalytics,
    benchmarks: BenchmarkRegistry,
    now: datetime,
) -> tuple[ParameterProvenance, AnalyticsMetric, MetricBenchmark | None]:
    unit, is_money = _PARAM_UNITS[param_name]
    currency = request.currency if is_money else None
    verified_metric = _extract_analytics_param(base_analytics, param_name)

    bm_kind = cast(
        Literal["cpm", "frequency", "ctr", "conversation_rate", "cpc", "cost_per_conversation"],
        param_name,
    )
    resolved_bm: MetricBenchmark | None = None
    if param_name != "cost_per_reach":
        resolved_bm, _ = benchmarks.resolve_for_planner(
            kind=bm_kind,
            context=request.measurement_context,
            evaluated_at=now,
            publisher_platform=request.publisher_platform,
        )

    verified_kind = _classify_verified_metric(
        verified_metric=verified_metric,
        resolved_benchmark=resolved_bm,
    )

    # Forward-looking campaign schedules outside observed source history can still
    # use valid BenchmarkRegistry configurations covering the planned campaign window.
    if (
        verified_metric.status != "AVAILABLE"
        and resolved_bm is not None
        and not base_analytics.source_metrics
    ):
        divisor = Decimal(100) if resolved_bm.rate_unit == "percent" else Decimal(1)
        expiry = resolved_bm.valid_until
        verified_metric = available(
            resolved_bm.lower_bound / divisor,
            resolved_bm.scenario_base / divisor,
            resolved_bm.upper_bound / divisor,
            unit=unit,
            currency=currency,
            references=(resolved_bm.source_reference,),
            methodology=(
                f"Evidenced {resolved_bm.kind} benchmark {resolved_bm.benchmark_version}/{resolved_bm.configuration_version}; "
                + (
                    "Base supplied."
                    if resolved_bm.base_value is not None
                    else "Base is range midpoint assumption."
                )
            ),
            expires_at=expiry,
        )
        verified_kind = "VERIFIED_BENCHMARK"
    elif (
        verified_metric.status != "AVAILABLE"
        and resolved_bm is None
        and bm_kind != "cost_per_reach"
        and verified_metric.reason_codes == ("incomplete_measurement_period",)
        and not base_analytics.source_metrics
    ):
        _, bm_reason = benchmarks.resolve_for_planner(
            kind=bm_kind,
            context=request.measurement_context,
            evaluated_at=now,
            publisher_platform=request.publisher_platform,
        )
        verified_metric = unavailable(bm_reason, unit=unit, currency=currency)

    manual_metric = _build_manual_param_metric(
        param_name=param_name,
        request=request,
        unit=unit,
        currency=currency,
    )

    use_manual = manual_metric is not None and (
        request.assumption_strategy == "override"
        or verified_metric.status != "AVAILABLE"
    )
    if use_manual and manual_metric is not None:
        return (
            ParameterProvenance(
                parameter_name=param_name,
                source_kind="USER_ASSUMPTION",
                conversion_basis="reach" if param_name == "conversation_rate" else None,
                metric=manual_metric,
                is_user_assumption=True,
                reference=f"user_assumption:{param_name}",
                note="Caller-supplied manual simulation assumption (not a verified benchmark).",
            ),
            manual_metric,
            None,
        )

    if verified_metric.status == "AVAILABLE":
        bm_version = (
            resolved_bm.benchmark_version
            if verified_kind == "VERIFIED_BENCHMARK" and resolved_bm is not None
            else None
        )
        cfg_version = (
            resolved_bm.configuration_version
            if verified_kind == "VERIFIED_BENCHMARK" and resolved_bm is not None
            else None
        )
        ref = (
            verified_metric.evidence_references[0]
            if verified_metric.evidence_references
            else None
        )
        return (
            ParameterProvenance(
                parameter_name=param_name,
                source_kind=verified_kind,
                conversion_basis=(resolved_bm.conversion_basis if verified_kind == "VERIFIED_BENCHMARK" and resolved_bm else verified_metric.conversion_basis) if param_name == "conversation_rate" else None,
                metric=verified_metric,
                is_user_assumption=False,
                reference=ref,
                benchmark_version=bm_version,
                configuration_version=cfg_version,
            ),
            verified_metric,
            resolved_bm if verified_kind == "VERIFIED_BENCHMARK" else None,
        )

    return (
        ParameterProvenance(
            parameter_name=param_name,
            source_kind="UNAVAILABLE",
            metric=verified_metric,
            is_user_assumption=False,
            note=",".join(verified_metric.reason_codes) or "unavailable",
        ),
        verified_metric,
        None,
    )


def _extract_analytics_param(
    analytics: AdAnalytics, param_name: ParamName
) -> AnalyticsMetric:
    if param_name == "frequency":
        return analytics.estimated_metrics.estimated_frequency
    if param_name in {"ctr", "conversation_rate"}:
        return getattr(analytics.performance_metrics, f"estimated_{param_name}")
    return getattr(analytics.cost_metrics, f"estimated_{param_name}")


def _classify_verified_metric(
    *,
    verified_metric: AnalyticsMetric,
    resolved_benchmark: MetricBenchmark | None,
) -> AssumptionSourceKind:
    if verified_metric.status != "AVAILABLE":
        return "UNAVAILABLE"
    if verified_metric.classification in {"SOURCE_REPORTED", "SOURCE_ESTIMATED"}:
        return "VERIFIED_EVIDENCE"
    if verified_metric.classification == "BENCHMARK" or verified_metric.is_benchmark:
        return "VERIFIED_BENCHMARK"
    if (
        resolved_benchmark is not None
        and resolved_benchmark.source_reference in verified_metric.evidence_references
        and len(verified_metric.evidence_references) == 1
        and (verified_metric.methodology or "").startswith("Evidenced ")
    ):
        return "VERIFIED_BENCHMARK"
    return "VERIFIED_EVIDENCE"


def _build_manual_param_metric(
    *,
    param_name: ParamName,
    request: BudgetPlanRequest,
    unit: str,
    currency: str | None,
) -> AnalyticsMetric | None:
    manual = request.manual_assumptions
    if manual is None:
        return None
    if param_name in {"ctr", "conversation_rate"}:
        scenario = manual.normalized_rate(
            cast(Literal["ctr", "conversation_rate"], param_name)
        )
    else:
        scenario = getattr(manual, param_name)
    if scenario is None:
        return None
    return available(
        scenario.low,
        scenario.base,
        scenario.high,
        unit=unit,
        currency=currency,
        classification="TOOLNET_ESTIMATED",
        references=(f"user_assumption:{param_name}",),
        methodology=f"User-supplied manual simulation assumption (USER_ASSUMPTION) for {param_name}; not a verified benchmark.",
    )


def _plan_results_to_budget(
    *,
    request: BudgetPlanRequest,
    now: datetime,
    compatible_analytics: AdAnalytics | None,
    provenance_map: dict[ParamName, ParameterProvenance],
    cpm_in: AnalyticsMetric,
    freq_in: AnalyticsMetric,
    ctr_in: AnalyticsMetric,
    conv_in: AnalyticsMetric,
    cpr_in: AnalyticsMetric,
    cpc_in: AnalyticsMetric,
    cpconv_in: AnalyticsMetric,
) -> tuple[
    AnalyticsMetric,
    AnalyticsMetric,
    AnalyticsMetric,
    AnalyticsMetric,
    AnalyticsMetric,
    AnalyticsMetric,
]:
    assert request.target_results is not None
    target_val = Decimal(request.target_results)
    target_unit = {
        "reach": "people",
        "impressions": "impressions",
        "clicks": "clicks",
        "conversations": "conversations",
    }[request.target_metric]
    target_metric = available(
        target_val,
        target_val,
        target_val,
        unit=target_unit,
        references=("caller_supplied_target_results",),
        methodology=f"Caller-supplied target {request.target_metric}.",
    )

    direct_projected: AnalyticsMetric | None = None
    if (
        request.target_metric in {"reach", "clicks", "conversations"}
        and compatible_analytics is not None
        and not _user_overrode_cost_path(request, provenance_map)
    ):
        proj = project_budget(
            compatible_analytics,
            target=BudgetTarget(
                metric=cast(
                    Literal["reach", "clicks", "conversations"], request.target_metric
                ),
                amount=target_val,
            ),
            evaluated_at=now,
        )
        if proj.projected_budget.status == "AVAILABLE":
            direct_projected = proj.projected_budget

    manual = request.manual_assumptions
    manual_has_cpm = manual is not None and manual.cpm is not None

    if request.target_metric == "impressions":
        impressions = target_metric
        reach = combine(
            impressions,
            freq_in,
            operation="divide",
            unit="people",
            methodology="Reach = Target Impressions / Frequency.",
        )
        clicks = combine(
            impressions,
            ctr_in,
            operation="multiply",
            unit="clicks",
            methodology="Clicks = Target Impressions × CTR.",
        )
        conversations = combine(
            reach,
            conv_in,
            operation="multiply",
            unit="conversations",
            methodology="Conversations = Reach × Conversation Conversion Rate.",
        )
        spend = combine(
            impressions,
            cpm_in,
            operation="multiply",
            scale=Decimal("0.001"),
            unit="currency",
            currency=request.currency,
            methodology="Projected Budget = Target Impressions × CPM / 1000.",
        )
        return spend, impressions, reach, clicks, conversations, target_metric

    if request.target_metric == "reach":
        reach = target_metric
        impressions = combine(
            reach,
            freq_in,
            operation="multiply",
            unit="impressions",
            methodology="Impressions = Target Reach × Frequency.",
        )
        clicks = combine(
            impressions,
            ctr_in,
            operation="multiply",
            unit="clicks",
            methodology="Clicks = Impressions × CTR.",
        )
        conversations = combine(
            reach,
            conv_in,
            operation="multiply",
            unit="conversations",
            methodology="Conversations = Target Reach × Conversation Conversion Rate.",
        )
        spend_direct = combine(
            reach,
            cpr_in,
            operation="multiply",
            unit="currency",
            currency=request.currency,
            methodology="Projected Budget = Target Reach × Cost Per Reach.",
        )
        spend_funnel = combine(
            impressions,
            cpm_in,
            operation="multiply",
            scale=Decimal("0.001"),
            unit="currency",
            currency=request.currency,
            methodology="Projected Budget = (Target Reach × Frequency) × CPM / 1000.",
        )
        if direct_projected is not None:
            spend = direct_projected
        elif (
            provenance_map["cost_per_reach"].source_kind == "USER_ASSUMPTION"
            and not manual_has_cpm
        ):
            spend = spend_direct
        else:
            spend = _choose(spend_funnel, spend_direct)
        return spend, impressions, reach, clicks, conversations, target_metric

    if request.target_metric == "clicks":
        clicks = target_metric
        impressions = combine(
            clicks,
            ctr_in,
            operation="divide",
            unit="impressions",
            methodology="Impressions = Target Clicks / CTR.",
        )
        reach = combine(
            impressions,
            freq_in,
            operation="divide",
            unit="people",
            methodology="Reach = Impressions / Frequency.",
        )
        conversations = combine(
            reach,
            conv_in,
            operation="multiply",
            unit="conversations",
            methodology="Conversations = Reach × Conversation Conversion Rate.",
        )
        spend_direct = combine(
            clicks,
            cpc_in,
            operation="multiply",
            unit="currency",
            currency=request.currency,
            methodology="Projected Budget = Target Clicks × CPC.",
        )
        spend_funnel = combine(
            impressions,
            cpm_in,
            operation="multiply",
            scale=Decimal("0.001"),
            unit="currency",
            currency=request.currency,
            methodology="Projected Budget = (Target Clicks / CTR) × CPM / 1000.",
        )
        if direct_projected is not None:
            spend = direct_projected
        elif (
            provenance_map["cpc"].source_kind == "USER_ASSUMPTION"
            and not manual_has_cpm
        ):
            spend = spend_direct
        else:
            spend = _choose(spend_funnel, spend_direct)
        return spend, impressions, reach, clicks, conversations, target_metric

    # target_metric == "conversations"
    conversations = target_metric
    reach = combine(
        conversations,
        conv_in,
        operation="divide",
        unit="people",
        methodology="Reach = Target Conversations / Conversation Conversion Rate.",
    )
    impressions = combine(
        reach,
        freq_in,
        operation="multiply",
        unit="impressions",
        methodology="Impressions = Reach × Frequency.",
    )
    clicks = combine(
        impressions,
        ctr_in,
        operation="multiply",
        unit="clicks",
        methodology="Clicks = Impressions × CTR.",
    )
    spend_direct = combine(
        conversations,
        cpconv_in,
        operation="multiply",
        unit="currency",
        currency=request.currency,
        methodology="Projected Budget = Target Conversations × Cost Per Conversation.",
    )
    spend_funnel = combine(
        impressions,
        cpm_in,
        operation="multiply",
        scale=Decimal("0.001"),
        unit="currency",
        currency=request.currency,
        methodology="Projected Budget = ((Target Conversations / Conversation Rate) × Frequency) × CPM / 1000.",
    )
    if direct_projected is not None:
        spend = direct_projected
    elif (
        provenance_map["cost_per_conversation"].source_kind == "USER_ASSUMPTION"
        and not manual_has_cpm
    ):
        spend = spend_direct
    else:
        spend = _choose(spend_funnel, spend_direct)
    return spend, impressions, reach, clicks, conversations, target_metric


def _plan_budget_to_results(
    *,
    request: BudgetPlanRequest,
    provenance_map: dict[ParamName, ParameterProvenance],
    cpm_in: AnalyticsMetric,
    freq_in: AnalyticsMetric,
    ctr_in: AnalyticsMetric,
    conv_in: AnalyticsMetric,
    cpr_in: AnalyticsMetric,
    cpc_in: AnalyticsMetric,
    cpconv_in: AnalyticsMetric,
) -> tuple[
    AnalyticsMetric,
    AnalyticsMetric,
    AnalyticsMetric,
    AnalyticsMetric,
    AnalyticsMetric,
    AnalyticsMetric,
]:
    assert request.total_budget is not None
    budget_val = request.total_budget
    spend = available(
        budget_val,
        budget_val,
        budget_val,
        unit="currency",
        currency=request.currency,
        classification="SIMULATED_BUDGET",
        references=("caller_supplied_total_budget",),
        methodology="Caller-supplied planned total budget.",
    )
    manual = request.manual_assumptions
    manual_has_cpm = manual is not None and manual.cpm is not None

    impressions = combine(
        spend,
        cpm_in,
        operation="divide",
        scale=Decimal(1000),
        unit="impressions",
        methodology="Expected Impressions = Planned Budget / CPM × 1000.",
    )

    reach_via_freq = combine(
        impressions,
        freq_in,
        operation="divide",
        unit="people",
        methodology="Expected Reach = Expected Impressions / Frequency.",
    )
    reach_via_cpr = combine(
        spend,
        cpr_in,
        operation="divide",
        unit="people",
        methodology="Expected Reach = Planned Budget / Cost Per Reach.",
    )
    if (
        provenance_map["cost_per_reach"].source_kind == "USER_ASSUMPTION"
        and not manual_has_cpm
    ):
        reach = reach_via_cpr
    else:
        reach = _choose(reach_via_freq, reach_via_cpr)

    clicks_via_ctr = combine(
        impressions,
        ctr_in,
        operation="multiply",
        unit="clicks",
        methodology="Expected Clicks = Expected Impressions × CTR.",
    )
    clicks_via_cpc = combine(
        spend,
        cpc_in,
        operation="divide",
        unit="clicks",
        methodology="Expected Clicks = Planned Budget / CPC.",
    )
    if (
        provenance_map["cpc"].source_kind == "USER_ASSUMPTION"
        and not manual_has_cpm
    ):
        clicks = clicks_via_cpc
    else:
        clicks = _choose(clicks_via_ctr, clicks_via_cpc)

    conv_via_rate = combine(
        reach,
        conv_in,
        operation="multiply",
        unit="conversations",
        methodology="Expected Conversations = Expected Reach × Conversation Conversion Rate.",
    )
    conv_via_cost = combine(
        spend,
        cpconv_in,
        operation="divide",
        unit="conversations",
        methodology="Expected Conversations = Planned Budget / Cost Per Conversation.",
    )
    if (
        provenance_map["cost_per_conversation"].source_kind == "USER_ASSUMPTION"
        and not manual_has_cpm
    ):
        conversations = conv_via_cost
    else:
        conversations = _choose(conv_via_rate, conv_via_cost)

    expected = {
        "impressions": impressions,
        "reach": reach,
        "clicks": clicks,
        "conversations": conversations,
    }[request.target_metric]
    return spend, impressions, reach, clicks, conversations, expected


def _user_overrode_cost_path(
    request: BudgetPlanRequest,
    provenance_map: dict[ParamName, ParameterProvenance],
) -> bool:
    if request.manual_assumptions is not None:
        return (
            request.assumption_strategy == "override"
            and any(prov.source_kind == "USER_ASSUMPTION" for prov in provenance_map.values())
        )
    return False


def _choose(primary: AnalyticsMetric, fallback: AnalyticsMetric) -> AnalyticsMetric:
    if primary.status == "AVAILABLE":
        return primary
    if fallback.status == "AVAILABLE":
        return fallback
    return fallback.model_copy(
        update={
            "reason_codes": tuple(
                sorted(set(primary.reason_codes + fallback.reason_codes))
            )
        }
    )


def _append_reason_if_unavailable(
    metric: AnalyticsMetric, reason: str
) -> AnalyticsMetric:
    if metric.status == "AVAILABLE":
        return metric
    return metric.model_copy(
        update={"reason_codes": tuple(sorted(set(metric.reason_codes + (reason,))))}
    )
