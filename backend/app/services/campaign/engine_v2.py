"""Pure Decimal V2 calculation engine (no float arithmetic, currency rounding at output only)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Literal, cast

from backend.app.schemas.analytics import (
    AnalyticsMetric,
    ScenarioValues,
)
from backend.app.services.analytics.estimation.arithmetic import unavailable
from backend.app.services.campaign.currency import (
    MAX_SUPPORTED_AMOUNT,
    round_count,
    round_currency,
    round_rate,
)
from backend.app.services.campaign.schemas import (
    BudgetPlanRequest,
    BudgetPlanStatus,
    CampaignScenarioBreakdown,
    ParameterProvenance,
    ScenarioName,
    ScenarioPlanMetrics,
)

ParamName = Literal[
    "cpm",
    "frequency",
    "ctr",
    "conversation_rate",
    "cost_per_reach",
    "cpc",
    "cost_per_conversation",
]


@dataclass(frozen=True)
class RawScenarioCalc:
    """Intermediate unrounded Decimal values plus final rounded outputs for one scenario."""

    scenario: ScenarioName
    status: BudgetPlanStatus
    missing_fields: tuple[str, ...]
    cpm_in: Decimal | None
    freq_in: Decimal | None
    ctr_in: Decimal | None
    cvr_in: Decimal | None
    total_budget: Decimal | None
    daily_budget: Decimal | None
    impressions: Decimal | None
    reach: Decimal | None
    clicks: Decimal | None
    conversations: Decimal | None
    cpm: Decimal | None
    frequency: Decimal | None
    ctr: Decimal | None
    cvr: Decimal | None
    cpc: Decimal | None
    cost_per_conversation: Decimal | None
    cost_per_reach: Decimal | None
    cost_per_1000_reach: Decimal | None
    reason_overrides: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class EngineV2Outputs:
    """All V2 outputs needed to build AdAnalytics, ScenarioBreakdown, and BudgetPlanResult."""

    spend: AnalyticsMetric
    daily_spend: AnalyticsMetric
    impressions: AnalyticsMetric
    reach: AnalyticsMetric
    frequency: AnalyticsMetric
    ctr: AnalyticsMetric
    clicks: AnalyticsMetric
    cvr: AnalyticsMetric
    conversations: AnalyticsMetric
    cpm: AnalyticsMetric
    cpc: AnalyticsMetric
    cost_per_reach: AnalyticsMetric
    cost_per_1000_reach: AnalyticsMetric
    cost_per_conversation: AnalyticsMetric
    expected_results: AnalyticsMetric
    scenario_breakdown: CampaignScenarioBreakdown
    plan_status: BudgetPlanStatus
    missing_fields: tuple[str, ...]


def _scenario_bound(metric: AnalyticsMetric, scenario: ScenarioName, *, rate: bool = False) -> Decimal | None:
    if metric.status != "AVAILABLE" or metric.scenarios is None:
        return None
    if scenario == "base":
        return metric.scenarios.base
    if rate:
        # Conservative = low CTR/CVR, Optimistic = high CTR/CVR
        return metric.scenarios.low if scenario == "conservative" else metric.scenarios.high
    # Conservative = high CPM/Freq/CPC, Optimistic = low CPM/Freq/CPC
    return metric.scenarios.high if scenario == "conservative" else metric.scenarios.low


def _validate_positive(value: Decimal | None, *, min_val: Decimal = Decimal(0), inclusive: bool = False, max_val: Decimal | None = None) -> tuple[Decimal | None, str | None]:
    if value is None:
        return None, None
    if not value.is_finite():
        return None, "non_finite_numeric_value"
    if inclusive:
        if value < min_val:
            return None, "parameter_below_domain_minimum"
    elif value <= min_val:
        return None, "parameter_must_be_positive"
    if max_val is not None and value > max_val:
        return None, "parameter_exceeds_domain_maximum"
    return value, None


def _compute_single_scenario(
    *,
    scenario: ScenarioName,
    request: BudgetPlanRequest,
    resolved_params: dict[ParamName, AnalyticsMetric],
    provenance_map: dict[ParamName, ParameterProvenance],
    direct_projected: AnalyticsMetric | None,
) -> RawScenarioCalc:
    days = Decimal(request.resolved_duration_days)
    reason_overrides: dict[str, tuple[str, ...]] = {}

    cpm_s, cpm_err = _validate_positive(_scenario_bound(resolved_params["cpm"], scenario))
    freq_s, freq_err = _validate_positive(
        _scenario_bound(resolved_params["frequency"], scenario),
        min_val=Decimal(1),
        inclusive=True,
    )
    ctr_s, ctr_err = _validate_positive(
        _scenario_bound(resolved_params["ctr"], scenario, rate=True),
        max_val=Decimal(1),
    )
    cvr_s, cvr_err = _validate_positive(
        _scenario_bound(resolved_params["conversation_rate"], scenario, rate=True),
        max_val=Decimal(1),
    )
    cpr_s, _ = _validate_positive(_scenario_bound(resolved_params["cost_per_reach"], scenario))
    cpc_s, _ = _validate_positive(_scenario_bound(resolved_params["cpc"], scenario))
    cpconv_s, _ = _validate_positive(_scenario_bound(resolved_params["cost_per_conversation"], scenario))

    basis = provenance_map["conversation_rate"].conversion_basis

    def conversations_for(clicks: Decimal | None, reach: Decimal | None) -> Decimal | None:
        volume = clicks if basis == "clicks" else reach if basis == "reach" else None
        if volume is None or cvr_s is None:
            return None
        return volume * cvr_s

    if cpm_err:
        reason_overrides["cpm"] = (cpm_err,)
    if freq_err:
        reason_overrides["frequency"] = ("incompatible_frequency_evidence",)
    if ctr_err:
        reason_overrides["ctr"] = ("incompatible_rate_evidence",)
    if cvr_err:
        reason_overrides["cvr"] = ("incompatible_rate_evidence",)

    manual = request.manual_assumptions
    manual_has_cpm = manual is not None and manual.cpm is not None

    with localcontext() as ctx:
        ctx.prec = 60
        b_raw: Decimal | None = None
        daily_raw: Decimal | None = None
        i_raw: Decimal | None = None
        r_raw: Decimal | None = None
        c_raw: Decimal | None = None
        n_raw: Decimal | None = None

        if request.mode == "results_to_budget":
            assert request.target_results is not None
            target = Decimal(request.target_results)
            if request.target_metric == "impressions":
                i_raw = target
                r_raw = (i_raw / freq_s) if freq_s is not None else None
                c_raw = (i_raw * ctr_s) if ctr_s is not None else None
                n_raw = conversations_for(c_raw, r_raw)
                b_raw = (i_raw * cpm_s / Decimal(1000)) if cpm_s is not None else None
            elif request.target_metric == "reach":
                r_raw = target
                i_raw = (r_raw * freq_s) if freq_s is not None else None
                c_raw = (i_raw * ctr_s) if (i_raw is not None and ctr_s is not None) else None
                n_raw = conversations_for(c_raw, r_raw)
                direct_val = _scenario_bound(direct_projected, scenario) if direct_projected is not None else None
                if direct_val is not None:
                    b_raw = direct_val
                elif provenance_map["cost_per_reach"].source_kind == "USER_ASSUMPTION" and not manual_has_cpm and cpr_s is not None:
                    b_raw = r_raw * cpr_s
                elif i_raw is not None and cpm_s is not None:
                    b_raw = i_raw * cpm_s / Decimal(1000)
                elif cpr_s is not None:
                    b_raw = r_raw * cpr_s
            elif request.target_metric == "clicks":
                c_raw = target
                i_raw = (c_raw / ctr_s) if ctr_s is not None else None
                r_raw = (i_raw / freq_s) if (i_raw is not None and freq_s is not None) else None
                n_raw = conversations_for(c_raw, r_raw)
                direct_val = _scenario_bound(direct_projected, scenario) if direct_projected is not None else None
                if direct_val is not None:
                    b_raw = direct_val
                elif provenance_map["cpc"].source_kind == "USER_ASSUMPTION" and not manual_has_cpm and cpc_s is not None:
                    b_raw = c_raw * cpc_s
                elif i_raw is not None and cpm_s is not None:
                    b_raw = i_raw * cpm_s / Decimal(1000)
                elif cpc_s is not None:
                    b_raw = c_raw * cpc_s
            else:  # conversations
                n_raw = target
                if cvr_s is not None and basis == "clicks":
                    c_raw = n_raw / cvr_s
                    i_raw = c_raw / ctr_s if ctr_s is not None else None
                    r_raw = i_raw / freq_s if i_raw is not None and freq_s is not None else None
                elif cvr_s is not None and basis == "reach":
                    r_raw = n_raw / cvr_s
                    i_raw = r_raw * freq_s if freq_s is not None else None
                    c_raw = i_raw * ctr_s if i_raw is not None and ctr_s is not None else None
                direct_val = _scenario_bound(direct_projected, scenario) if direct_projected is not None else None
                if direct_val is not None:
                    b_raw = direct_val
                elif provenance_map["cost_per_conversation"].source_kind == "USER_ASSUMPTION" and not manual_has_cpm and cpconv_s is not None:
                    b_raw = n_raw * cpconv_s
                elif i_raw is not None and cpm_s is not None:
                    b_raw = i_raw * cpm_s / Decimal(1000)
                elif cpconv_s is not None:
                    b_raw = n_raw * cpconv_s
            if b_raw is not None:
                daily_raw = b_raw / days
        else:
            b_raw = request.resolved_total_budget_input
            assert b_raw is not None
            daily_raw = request.daily_budget if request.daily_budget is not None else (b_raw / days)
            i_raw = (b_raw / cpm_s * Decimal(1000)) if cpm_s is not None else None

            if provenance_map["cost_per_reach"].source_kind == "USER_ASSUMPTION" and not manual_has_cpm and cpr_s is not None:
                r_raw = b_raw / cpr_s
            elif i_raw is not None and freq_s is not None:
                r_raw = i_raw / freq_s
            elif cpr_s is not None:
                r_raw = b_raw / cpr_s

            if provenance_map["cpc"].source_kind == "USER_ASSUMPTION" and not manual_has_cpm and cpc_s is not None:
                c_raw = b_raw / cpc_s
            elif i_raw is not None and ctr_s is not None:
                c_raw = i_raw * ctr_s
            elif cpc_s is not None:
                c_raw = b_raw / cpc_s

            if provenance_map["cost_per_conversation"].source_kind == "USER_ASSUMPTION" and not manual_has_cpm and cpconv_s is not None:
                n_raw = b_raw / cpconv_s
            else:
                n_raw = conversations_for(c_raw, r_raw)
            if n_raw is None and cpconv_s is not None:
                n_raw = b_raw / cpconv_s

        # Final output rounding ONLY (no intermediate rounding anywhere above)
        def _safe_money(raw_val: Decimal | None, key: str) -> Decimal | None:
            if raw_val is None:
                return None
            if not raw_val.is_finite() or raw_val > MAX_SUPPORTED_AMOUNT:
                reason_overrides[key] = ("estimated_range_exceeds_supported_precision",)
                return None
            return round_currency(raw_val, request.currency)

        def _safe_count(raw_val: Decimal | None, key: str) -> Decimal | None:
            if raw_val is None:
                return None
            if not raw_val.is_finite() or raw_val > MAX_SUPPORTED_AMOUNT:
                reason_overrides[key] = ("estimated_range_exceeds_supported_precision",)
                return None
            return round_count(raw_val)

        total_out = _safe_money(b_raw, "total_budget")
        daily_out = _safe_money(daily_raw, "daily_budget")
        impr_out = _safe_count(i_raw, "impressions")
        reach_out = _safe_count(r_raw, "reach")
        clicks_out = _safe_count(c_raw, "clicks")
        conv_out = _safe_count(n_raw, "conversations")

        out_cpm_raw = cpm_s if cpm_s is not None else (
            (b_raw / i_raw * Decimal(1000)) if (b_raw is not None and i_raw is not None and i_raw > 0) else None
        )
        out_freq_raw = freq_s if freq_s is not None else (
            (i_raw / r_raw) if (i_raw is not None and r_raw is not None and r_raw > 0) else None
        )
        out_ctr_raw = ctr_s if ctr_s is not None else (
            (c_raw / i_raw) if (c_raw is not None and i_raw is not None and i_raw > 0) else None
        )
        denominator = c_raw if basis == "clicks" else r_raw if basis == "reach" else None
        out_cvr_raw = cvr_s if cvr_s is not None else (
            (n_raw / denominator) if n_raw is not None and denominator is not None and denominator > 0 else None
        )

        # Unit costs guard against zero denominator after count rounding (e.g. tiny budget -> 0 clicks)
        if b_raw is not None and r_raw is not None and r_raw > 0 and (reach_out or 0) > 0:
            cpr_raw: Decimal | None = b_raw / r_raw
            cp1k_raw: Decimal | None = (b_raw / r_raw) * Decimal(1000)
        else:
            cpr_raw = cpr_s
            cp1k_raw = (cpr_s * Decimal(1000)) if cpr_s is not None else None
            if b_raw is not None and r_raw is not None and (reach_out or 0) <= 0:
                reason_overrides["cost_per_reach"] = ("zero_or_unbounded_denominator",)
                reason_overrides["cost_per_1000_reach"] = ("zero_or_unbounded_denominator",)

        if b_raw is not None and c_raw is not None and c_raw > 0 and (clicks_out or 0) > 0:
            cpc_raw: Decimal | None = b_raw / c_raw
        else:
            cpc_raw = cpc_s
            if b_raw is not None and c_raw is not None and (clicks_out or 0) <= 0:
                reason_overrides["cpc"] = ("zero_or_unbounded_denominator",)

        if b_raw is not None and n_raw is not None and n_raw > 0 and (conv_out or 0) > 0:
            cpconv_raw: Decimal | None = b_raw / n_raw
        else:
            cpconv_raw = cpconv_s
            if b_raw is not None and n_raw is not None and (conv_out or 0) <= 0:
                reason_overrides["cost_per_conversation"] = ("zero_or_unbounded_denominator",)

        cpm_out = _safe_money(out_cpm_raw, "cpm")
        cpc_out = _safe_money(cpc_raw, "cpc")
        cpconv_out = _safe_money(cpconv_raw, "cost_per_conversation")
        cpr_out = _safe_money(cpr_raw, "cost_per_reach")
        cp1k_out = _safe_money(cp1k_raw, "cost_per_1000_reach")
        freq_out = round_rate(out_freq_raw) if out_freq_raw is not None and out_freq_raw.is_finite() else None
        ctr_out = round_rate(out_ctr_raw) if out_ctr_raw is not None and out_ctr_raw.is_finite() else None
        cvr_out = round_rate(out_cvr_raw) if out_cvr_raw is not None and out_cvr_raw.is_finite() else None

    missing = _collect_missing_fields(
        request=request,
        cpm_ok=cpm_s is not None,
        freq_ok=freq_s is not None,
        ctr_ok=ctr_s is not None,
        cvr_ok=cvr_s is not None,
        cpr_ok=cpr_s is not None,
        cpc_ok=cpc_s is not None,
        cpconv_ok=cpconv_s is not None,
        total_ok=total_out is not None,
        expected_ok={
            "impressions": impr_out is not None,
            "reach": reach_out is not None,
            "clicks": clicks_out is not None,
            "conversations": conv_out is not None,
        }[request.target_metric],
    )
    primary_ok = total_out is not None and {
        "impressions": impr_out is not None,
        "reach": reach_out is not None,
        "clicks": clicks_out is not None,
        "conversations": conv_out is not None,
    }[request.target_metric]
    if not primary_ok:
        status: BudgetPlanStatus = "INSUFFICIENT_DATA"
    elif missing:
        status = "PARTIAL"
    else:
        status = "AVAILABLE"

    return RawScenarioCalc(
        scenario=scenario,
        status=status,
        missing_fields=missing,
        cpm_in=round_currency(cpm_s, request.currency) if cpm_s is not None else None,
        freq_in=round_rate(freq_s) if freq_s is not None else None,
        ctr_in=round_rate(ctr_s) if ctr_s is not None else None,
        cvr_in=round_rate(cvr_s) if cvr_s is not None else None,
        total_budget=total_out,
        daily_budget=daily_out,
        impressions=impr_out,
        reach=reach_out,
        clicks=clicks_out,
        conversations=conv_out,
        cpm=cpm_out,
        frequency=freq_out,
        ctr=ctr_out,
        cvr=cvr_out,
        cpc=cpc_out,
        cost_per_conversation=cpconv_out,
        cost_per_reach=cpr_out,
        cost_per_1000_reach=cp1k_out,
        reason_overrides=reason_overrides,
    )


def _collect_missing_fields(
    *,
    request: BudgetPlanRequest,
    cpm_ok: bool,
    freq_ok: bool,
    ctr_ok: bool,
    cvr_ok: bool,
    cpr_ok: bool,
    cpc_ok: bool,
    cpconv_ok: bool,
    total_ok: bool,
    expected_ok: bool,
) -> tuple[str, ...]:
    required_by_target: dict[str, tuple[str, ...]] = {
        "impressions": ("cpm",),
        "reach": () if (total_ok and expected_ok and cpr_ok) else ("cpm", "frequency"),
        "clicks": () if (total_ok and expected_ok and cpc_ok) else ("cpm", "ctr"),
        "conversations": () if (total_ok and expected_ok and cpconv_ok) else ("cpm", "frequency", "cvr"),
    }
    ordered: list[str] = []
    present = {"cpm": cpm_ok, "frequency": freq_ok, "ctr": ctr_ok, "cvr": cvr_ok}
    for name in required_by_target[request.target_metric]:
        if not present[name]:
            ordered.append(name)
    for name in ("cpm", "frequency", "ctr", "cvr"):
        if not present[name] and name not in ordered:
            ordered.append(name)
    return tuple(ordered)


def _to_scenario_plan_metrics(raw: RawScenarioCalc) -> ScenarioPlanMetrics:
    return ScenarioPlanMetrics(
        scenario=raw.scenario,
        status=raw.status,
        missing_fields=raw.missing_fields,
        cpm=raw.cpm,
        frequency=raw.frequency,
        ctr=raw.ctr,
        cvr=raw.cvr,
        total_budget=raw.total_budget,
        daily_budget=raw.daily_budget,
        impressions=int(raw.impressions) if raw.impressions is not None else None,
        reach=int(raw.reach) if raw.reach is not None else None,
        clicks=int(raw.clicks) if raw.clicks is not None else None,
        conversations=int(raw.conversations) if raw.conversations is not None else None,
        cpc=raw.cpc,
        cost_per_conversation=raw.cost_per_conversation,
        cost_per_reach=raw.cost_per_reach,
        cost_per_1000_reach=raw.cost_per_1000_reach,
    )


def _build_analytics_metric(
    *,
    field: str,
    opt: RawScenarioCalc,
    base: RawScenarioCalc,
    cons: RawScenarioCalc,
    unit: str,
    currency: str | None,
    classification: Literal["SOURCE_REPORTED", "SOURCE_ESTIMATED", "TOOLNET_ESTIMATED", "SIMULATED_BUDGET"],
    references: tuple[str, ...],
    methodology: str,
    fallback_reasons: tuple[str, ...],
    expires_at=None,
) -> AnalyticsMetric:
    vals = (getattr(opt, field), getattr(base, field), getattr(cons, field))
    if any(v is None for v in vals):
        reasons: list[str] = []
        for item in (opt, base, cons):
            reasons.extend(item.reason_overrides.get(field, ()))
        reasons.extend(fallback_reasons)
        deduped = tuple(sorted(set(reasons))) or ("insufficient_benchmark_or_source_data",)
        return unavailable(deduped[0], unit=unit, currency=currency).model_copy(
            update={"reason_codes": deduped}
        )
    v_opt, v_base, v_cons = cast(tuple[Decimal, Decimal, Decimal], vals)
    low = min(v_opt, v_base, v_cons)
    high = max(v_opt, v_base, v_cons)
    mid = min(high, max(low, v_base))
    return AnalyticsMetric(
        value=mid,
        lower_bound=low,
        upper_bound=high,
        scenarios=ScenarioValues(low=low, base=mid, high=high),
        status="AVAILABLE",
        classification=classification,
        reason_codes=(),
        unit=unit,
        currency=currency,
        evidence_references=references or ("campaign_planner_v2_decimal",),
        methodology=methodology,
        expires_at=expires_at,
    )


def _merge_reasons(*metrics: AnalyticsMetric) -> tuple[str, ...]:
    reasons = [code for m in metrics if m.status != "AVAILABLE" for code in m.reason_codes]
    return tuple(sorted(set(reasons))) or ("insufficient_benchmark_or_source_data",)


def compute_v2_budget_outputs(
    *,
    request: BudgetPlanRequest,
    resolved_params: dict[ParamName, AnalyticsMetric],
    provenance_map: dict[ParamName, ParameterProvenance],
    direct_projected: AnalyticsMetric | None,
) -> EngineV2Outputs:
    """Compute Conservative/Base/Optimistic V2 metrics with zero intermediate rounding."""

    opt = _compute_single_scenario(
        scenario="optimistic",
        request=request,
        resolved_params=resolved_params,
        provenance_map=provenance_map,
        direct_projected=direct_projected,
    )
    base = _compute_single_scenario(
        scenario="base",
        request=request,
        resolved_params=resolved_params,
        provenance_map=provenance_map,
        direct_projected=direct_projected,
    )
    cons = _compute_single_scenario(
        scenario="conservative",
        request=request,
        resolved_params=resolved_params,
        provenance_map=provenance_map,
        direct_projected=direct_projected,
    )

    cpm_in = resolved_params["cpm"]
    freq_in = resolved_params["frequency"]
    ctr_in = resolved_params["ctr"]
    conv_in = resolved_params["conversation_rate"]
    basis = provenance_map["conversation_rate"].conversion_basis
    denominator_label = {"clicks": "Clicks", "reach": "Reach"}.get(basis or "", "unavailable denominator")
    cpr_in = resolved_params["cost_per_reach"]
    cpc_in = resolved_params["cpc"]
    cpconv_in = resolved_params["cost_per_conversation"]

    cpm_refs = tuple(dict.fromkeys(cpm_in.evidence_references + freq_in.evidence_references))
    all_refs = tuple(
        dict.fromkeys(
            cpm_in.evidence_references
            + freq_in.evidence_references
            + ctr_in.evidence_references
            + conv_in.evidence_references
            + cpr_in.evidence_references
            + cpc_in.evidence_references
            + cpconv_in.evidence_references
            + (("caller_supplied_target_results",) if request.mode == "results_to_budget" else ("caller_supplied_total_budget",))
        )
    )
    expiries = [
        m.expires_at
        for m in resolved_params.values()
        if m.status == "AVAILABLE" and m.expires_at is not None
    ]
    min_exp = min(expiries) if expiries else None

    spend = _build_analytics_metric(
        field="total_budget",
        opt=opt,
        base=base,
        cons=cons,
        unit="currency",
        currency=request.currency,
        classification="SIMULATED_BUDGET",
        references=all_refs,
        methodology="Decimal V2 budget formula (no intermediate rounding; rounded only at final output by currency).",
        fallback_reasons=_merge_reasons(cpm_in, freq_in, ctr_in, conv_in),
        expires_at=min_exp,
    )
    daily_spend = _build_analytics_metric(
        field="daily_budget",
        opt=opt,
        base=base,
        cons=cons,
        unit="currency_per_day",
        currency=request.currency,
        classification="SIMULATED_BUDGET",
        references=all_refs + ("campaign_duration_days",),
        methodology="Daily Budget = Planned Total Budget / Campaign Days (rounded at final output by currency).",
        fallback_reasons=spend.reason_codes,
        expires_at=min_exp,
    )
    impressions = _build_analytics_metric(
        field="impressions",
        opt=opt,
        base=base,
        cons=cons,
        unit="impressions",
        currency=None,
        classification="TOOLNET_ESTIMATED",
        references=cpm_refs or all_refs,
        methodology="Deterministic Decimal Impressions formula.",
        fallback_reasons=_merge_reasons(cpm_in, freq_in, ctr_in, conv_in),
        expires_at=min_exp,
    )
    reach = _build_analytics_metric(
        field="reach",
        opt=opt,
        base=base,
        cons=cons,
        unit="people",
        currency=None,
        classification="TOOLNET_ESTIMATED",
        references=cpm_refs or all_refs,
        methodology="Reach = Impressions / Frequency (or Target / CVR in conversations mode).",
        fallback_reasons=_merge_reasons(cpm_in, freq_in, conv_in, cpr_in),
        expires_at=min_exp,
    )
    clicks = _build_analytics_metric(
        field="clicks",
        opt=opt,
        base=base,
        cons=cons,
        unit="clicks",
        currency=None,
        classification="TOOLNET_ESTIMATED",
        references=tuple(dict.fromkeys(ctr_in.evidence_references + cpc_in.evidence_references)) or all_refs,
        methodology="Clicks = Impressions × CTR.",
        fallback_reasons=_merge_reasons(cpm_in, ctr_in, cpc_in),
        expires_at=min_exp,
    )
    conversations = _build_analytics_metric(
        field="conversations",
        opt=opt,
        base=base,
        cons=cons,
        unit="conversations",
        currency=None,
        classification="TOOLNET_ESTIMATED",
        references=tuple(dict.fromkeys(conv_in.evidence_references + cpconv_in.evidence_references)) or all_refs,
        methodology=f"Conversations = {denominator_label} × CVR.",
        fallback_reasons=_merge_reasons(cpm_in, freq_in, conv_in, cpconv_in),
        expires_at=min_exp,
    )
    out_cpm = cpm_in if cpm_in.status == "AVAILABLE" else _build_analytics_metric(
        field="cpm",
        opt=opt,
        base=base,
        cons=cons,
        unit="currency_per_1000_impressions",
        currency=request.currency,
        classification="TOOLNET_ESTIMATED",
        references=all_refs,
        methodology="CPM = Spend / Impressions × 1000.",
        fallback_reasons=_merge_reasons(cpm_in),
        expires_at=min_exp,
    )
    out_freq = freq_in if freq_in.status == "AVAILABLE" else _build_analytics_metric(
        field="frequency",
        opt=opt,
        base=base,
        cons=cons,
        unit="ratio",
        currency=None,
        classification="TOOLNET_ESTIMATED",
        references=all_refs,
        methodology="Frequency = Impressions / Reach.",
        fallback_reasons=_merge_reasons(freq_in),
        expires_at=min_exp,
    )
    out_ctr = ctr_in if ctr_in.status == "AVAILABLE" else _build_analytics_metric(
        field="ctr",
        opt=opt,
        base=base,
        cons=cons,
        unit="fraction",
        currency=None,
        classification="TOOLNET_ESTIMATED",
        references=all_refs,
        methodology="CTR = Clicks / Impressions.",
        fallback_reasons=_merge_reasons(ctr_in),
        expires_at=min_exp,
    )
    out_conv = conv_in if conv_in.status == "AVAILABLE" else _build_analytics_metric(
        field="cvr",
        opt=opt,
        base=base,
        cons=cons,
        unit="fraction",
        currency=None,
        classification="TOOLNET_ESTIMATED",
        references=all_refs,
        methodology=f"CVR = Conversations / {denominator_label}.",
        fallback_reasons=_merge_reasons(conv_in),
        expires_at=min_exp,
    )
    out_cpr = _build_analytics_metric(
        field="cost_per_reach",
        opt=opt,
        base=base,
        cons=cons,
        unit="currency_per_person",
        currency=request.currency,
        classification="TOOLNET_ESTIMATED",
        references=all_refs,
        methodology="Cost Per Reach = Spend / Reach.",
        fallback_reasons=reach.reason_codes if reach.status != "AVAILABLE" else spend.reason_codes,
        expires_at=min_exp,
    )
    out_cp1k = _build_analytics_metric(
        field="cost_per_1000_reach",
        opt=opt,
        base=base,
        cons=cons,
        unit="currency_per_1000_people",
        currency=request.currency,
        classification="TOOLNET_ESTIMATED",
        references=all_refs,
        methodology="Cost Per 1,000 Reach = Spend / Reach × 1000.",
        fallback_reasons=reach.reason_codes if reach.status != "AVAILABLE" else spend.reason_codes,
        expires_at=min_exp,
    )
    out_cpc = _build_analytics_metric(
        field="cpc",
        opt=opt,
        base=base,
        cons=cons,
        unit="currency_per_click",
        currency=request.currency,
        classification="TOOLNET_ESTIMATED",
        references=all_refs,
        methodology="CPC = Spend / Clicks.",
        fallback_reasons=clicks.reason_codes if clicks.status != "AVAILABLE" else spend.reason_codes,
        expires_at=min_exp,
    )
    out_cpconv = _build_analytics_metric(
        field="cost_per_conversation",
        opt=opt,
        base=base,
        cons=cons,
        unit="currency_per_conversation",
        currency=request.currency,
        classification="TOOLNET_ESTIMATED",
        references=all_refs,
        methodology="Cost Per Conversation = Spend / Conversations.",
        fallback_reasons=conversations.reason_codes if conversations.status != "AVAILABLE" else spend.reason_codes,
        expires_at=min_exp,
    )

    if request.mode == "results_to_budget":
        assert request.target_results is not None
        t_val = Decimal(request.target_results)
        t_unit = {
            "reach": "people",
            "impressions": "impressions",
            "clicks": "clicks",
            "conversations": "conversations",
        }[request.target_metric]
        expected_results = AnalyticsMetric(
            value=t_val,
            lower_bound=t_val,
            upper_bound=t_val,
            scenarios=ScenarioValues(low=t_val, base=t_val, high=t_val),
            status="AVAILABLE",
            classification="TOOLNET_ESTIMATED",
            reason_codes=(),
            unit=t_unit,
            evidence_references=("caller_supplied_target_results",),
            methodology=f"Caller-supplied target {request.target_metric}.",
        )
    else:
        expected_results = {
            "impressions": impressions,
            "reach": reach,
            "clicks": clicks,
            "conversations": conversations,
        }[request.target_metric]

    breakdown = CampaignScenarioBreakdown(
        conservative=_to_scenario_plan_metrics(cons),
        base=_to_scenario_plan_metrics(base),
        optimistic=_to_scenario_plan_metrics(opt),
    )

    return EngineV2Outputs(
        spend=spend,
        daily_spend=daily_spend,
        impressions=impressions,
        reach=reach,
        frequency=out_freq,
        ctr=out_ctr,
        clicks=clicks,
        cvr=out_conv,
        conversations=conversations,
        cpm=out_cpm,
        cpc=out_cpc,
        cost_per_reach=out_cpr,
        cost_per_1000_reach=out_cp1k,
        cost_per_conversation=out_cpconv,
        expected_results=expected_results,
        scenario_breakdown=breakdown,
        plan_status=base.status,
        missing_fields=base.missing_fields,
    )
