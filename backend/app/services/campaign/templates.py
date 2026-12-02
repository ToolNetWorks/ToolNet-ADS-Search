"""Deterministic, zero-AI Campaign Templates and bounded budget allocation."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_FLOOR, Decimal, localcontext

from backend.app.schemas.analytics import AnalyticsMetric, ScenarioValues
from backend.app.schemas.metrics import Currency
from backend.app.services.analytics.estimation.arithmetic import (
    available,
    combine,
    unavailable,
)
from backend.app.services.campaign.exceptions import (
    BudgetAllocationExceededError,
    InvalidCampaignPlanError,
)
from backend.app.services.campaign.schemas import (
    AdGroupAllocationOverride,
    AdGroupTemplate,
    CampaignObjective,
    CampaignStructureSpec,
    CampaignTemplatePlan,
    CreativeFormat,
    CreativeRequirement,
    ScalingPlanRule,
    TargetAudienceSelection,
    TestingPlanStep,
)

_DEFAULT_GROUPS: dict[CampaignObjective, tuple[tuple[str, str, str, str, Decimal, int], ...]] = {
    "reach": (
        ("broad_reach", "Broad Reach Core", "Broad audience awareness", "REACH", Decimal(50), 3),
        ("interest_reach", "Interest & Category Expansion", "Customer-selected interest segment", "REACH", Decimal(30), 3),
        ("frequency_capped_reminder", "Frequency-Capped Reminder", "Retain recall with controlled frequency", "IMPRESSIONS", Decimal(20), 2),
    ),
    "traffic": (
        ("broad_traffic_prospecting", "Broad Prospecting Traffic", "Discover initial click intent", "LANDING_PAGE_VIEWS", Decimal(45), 3),
        ("intent_interest_traffic", "High-Intent Interest Segment", "Focused customer-selected interests", "LINK_CLICKS", Decimal(35), 3),
        ("warm_reengagement_traffic", "Warm Engagement Traffic", "Re-engage website/social engagers", "LANDING_PAGE_VIEWS", Decimal(20), 2),
    ),
    "messages": (
        ("broad_conversation_starter", "Broad Messaging Discovery", "Open initial customer conversations", "CONVERSATIONS", Decimal(50), 3),
        ("problem_solution_messages", "Problem & Offer Messaging", "Direct consultation CTA creatives", "CONVERSATIONS", Decimal(30), 3),
        ("retargeting_messages", "Engaged Audience Follow-up", "Follow up warm viewers into chat", "CONVERSATIONS", Decimal(20), 2),
    ),
}

_OBJECTIVE_STRUCTURE: dict[CampaignObjective, tuple[str, str]] = {
    "reach": (
        "Optimize for Reach or Impressions with manual frequency caps once live campaign data is observed.",
        "Monitor daily reach delivery; Meta distributes daily spend dynamically across the schedule.",
    ),
    "traffic": (
        "Optimize for Landing Page Views (or Link Clicks for rapid early signal) using clean landing URLs with UTM tags.",
        "Avoid editing budgets mid-learning unless CPA/CPC diverges materially from your planned thresholds.",
    ),
    "messages": (
        "Optimize for Messaging Conversations with pre-set FAQ quick replies and clear human/bot handoff.",
        "Match ad pacing to customer support staffing hours rather than assuming uniform daily spend.",
    ),
}

_ASPECT_RATIOS: dict[CreativeFormat, tuple[str, ...]] = {
    "image": ("1:1 (1080x1080)", "4:5 (1080x1350)"),
    "video": ("9:16 (1080x1920)", "4:5 (1080x1350)"),
    "carousel": ("1:1 (1080x1080)",),
    "mixed": ("1:1 (1080x1080)", "4:5 (1080x1350)", "9:16 (1080x1920)"),
}


def build_campaign_template(
    *,
    objective: CampaignObjective,
    publisher_platforms: tuple[str, ...],
    creative_format: CreativeFormat,
    target_audience: TargetAudienceSelection,
    total_budget: AnalyticsMetric,
    campaign_duration_days: int,
    currency: Currency,
    allocation_overrides: Sequence[AdGroupAllocationOverride] = (),
) -> CampaignTemplatePlan:
    """Build a deterministic suggested campaign blueprint with bounded budget allocation."""

    if campaign_duration_days < 1:
        raise InvalidCampaignPlanError()

    defaults = _DEFAULT_GROUPS[objective]
    overrides_by_key = {item.group_key: item for item in allocation_overrides}
    if len(overrides_by_key) != len(allocation_overrides):
        raise InvalidCampaignPlanError()
    unknown_keys = set(overrides_by_key) - {spec[0] for spec in defaults}
    if unknown_keys:
        raise InvalidCampaignPlanError()

    has_explicit_budget = any(
        item.allocated_budget_override is not None for item in allocation_overrides
    )
    has_explicit_pct = any(
        item.allocation_percent is not None for item in allocation_overrides
    )
    if has_explicit_budget and has_explicit_pct:
        raise InvalidCampaignPlanError()

    days_decimal = Decimal(campaign_duration_days)
    days_metric = available(
        days_decimal,
        days_decimal,
        days_decimal,
        unit="days",
        references=("campaign_duration_days",),
        methodology="Inclusive planned campaign duration days.",
    )

    ad_groups: list[AdGroupTemplate] = []
    if has_explicit_budget:
        if len(overrides_by_key) != len(defaults) or any(
            item.allocated_budget_override is None for item in overrides_by_key.values()
        ):
            raise InvalidCampaignPlanError()
        if total_budget.status != "AVAILABLE" or total_budget.scenarios is None:
            raise BudgetAllocationExceededError()
        allocated_sum = sum(
            (
                item.allocated_budget_override
                for item in overrides_by_key.values()
                if item.allocated_budget_override is not None
            ),
            start=Decimal(0),
        )
        if allocated_sum > total_budget.scenarios.low:
            raise BudgetAllocationExceededError()
        total_pct = Decimal(0)
        for group_key, default_name, role, opt_goal, _, slots in defaults:
            override = overrides_by_key[group_key]
            assert override.allocated_budget_override is not None
            amount = override.allocated_budget_override
            pct = (
                (amount / total_budget.scenarios.base * Decimal(100)).quantize(
                    Decimal("0.000001"), rounding=ROUND_FLOOR
                )
                if total_budget.scenarios.base > 0
                else Decimal("0.000001")
            )
            pct = max(Decimal("0.000001"), min(Decimal(100), pct))
            total_pct += pct
            grp_total = available(
                amount,
                amount,
                amount,
                unit="currency",
                currency=currency,
                classification="SIMULATED_BUDGET",
                references=(f"ad_group_allocation:{group_key}",),
                methodology="Explicit user-allocated ad group budget; bounded by total campaign budget.",
            )
            grp_daily = combine(
                grp_total,
                days_metric,
                operation="divide",
                unit="currency_per_day",
                currency=currency,
                methodology="Average daily ad group budget = allocated total / campaign days.",
            )
            if grp_daily.status == "AVAILABLE":
                grp_daily = grp_daily.model_copy(
                    update={"classification": "SIMULATED_BUDGET"}
                )
            ad_groups.append(
                AdGroupTemplate(
                    group_key=group_key,
                    name=override.name or default_name,
                    role=role,
                    objective=objective,
                    optimization_goal=opt_goal,
                    allocation_percent=pct,
                    allocated_total_budget=grp_total,
                    allocated_daily_budget=grp_daily,
                    recommended_placements=publisher_platforms,
                    audience_slot=target_audience,
                    creative_slots_count=slots,
                    notes=(
                        "Suggested ToolNet ad group allocation; never a competitor's real Ad Set.",
                    ),
                )
            )
        if total_pct > Decimal(100):
            raise BudgetAllocationExceededError()
    else:
        resolved_specs: list[tuple[str, str, str, str, Decimal, int]] = []
        for group_key, default_name, role, opt_goal, default_pct, slots in defaults:
            pct_override = overrides_by_key.get(group_key)
            pct = (
                pct_override.allocation_percent
                if pct_override is not None and pct_override.allocation_percent is not None
                else default_pct
            )
            name = (
                pct_override.name
                if pct_override is not None and pct_override.name is not None
                else default_name
            )
            resolved_specs.append((group_key, name, role, opt_goal, pct, slots))
        total_pct = sum((spec[4] for spec in resolved_specs), start=Decimal(0))
        if total_pct <= 0 or total_pct > Decimal(100):
            raise BudgetAllocationExceededError()

        for group_key, name, role, opt_goal, pct, slots in resolved_specs:
            if total_budget.status == "AVAILABLE" and total_budget.scenarios is not None:
                sc = total_budget.scenarios
                with localcontext() as ctx:
                    ctx.prec = 60
                    low = (sc.low * pct / Decimal(100)).quantize(
                        Decimal("0.000001"), rounding=ROUND_FLOOR
                    )
                    base = (sc.base * pct / Decimal(100)).quantize(
                        Decimal("0.000001"), rounding=ROUND_FLOOR
                    )
                    high = (sc.high * pct / Decimal(100)).quantize(
                        Decimal("0.000001"), rounding=ROUND_FLOOR
                    )
                grp_total = available(
                    low,
                    base,
                    high,
                    unit="currency",
                    currency=currency,
                    classification="SIMULATED_BUDGET",
                    references=(f"ad_group_allocation:{group_key}",),
                    methodology=f"Allocated {pct}% of simulated budget (ROUND_FLOOR ensures sum <= total budget).",
                )
                grp_daily = combine(
                    grp_total,
                    days_metric,
                    operation="divide",
                    unit="currency_per_day",
                    currency=currency,
                    methodology="Average daily ad group budget = allocated total / campaign days.",
                )
                if grp_daily.status == "AVAILABLE":
                    grp_daily = grp_daily.model_copy(
                        update={"classification": "SIMULATED_BUDGET"}
                    )
            else:
                reason = (
                    total_budget.reason_codes[0]
                    if total_budget.reason_codes
                    else "missing_budget_projection"
                )
                grp_total = unavailable(reason, unit="currency", currency=currency)
                grp_daily = unavailable(
                    reason, unit="currency_per_day", currency=currency
                )
            ad_groups.append(
                AdGroupTemplate(
                    group_key=group_key,
                    name=name,
                    role=role,
                    objective=objective,
                    optimization_goal=opt_goal,
                    allocation_percent=pct,
                    allocated_total_budget=grp_total,
                    allocated_daily_budget=grp_daily,
                    recommended_placements=publisher_platforms,
                    audience_slot=target_audience,
                    creative_slots_count=slots,
                    notes=(
                        "Suggested ToolNet ad group allocation; never a competitor's real Ad Set.",
                    ),
                )
            )

    reserve: ScenarioValues | None = None
    if total_budget.status == "AVAILABLE" and total_budget.scenarios is not None:
        sc = total_budget.scenarios
        sum_low = sum(
            (g.allocated_total_budget.scenarios.low for g in ad_groups if g.allocated_total_budget.scenarios),
            start=Decimal(0),
        )
        sum_base = sum(
            (g.allocated_total_budget.scenarios.base for g in ad_groups if g.allocated_total_budget.scenarios),
            start=Decimal(0),
        )
        sum_high = sum(
            (g.allocated_total_budget.scenarios.high for g in ad_groups if g.allocated_total_budget.scenarios),
            start=Decimal(0),
        )
        if sum_low > sc.low or sum_base > sc.base or sum_high > sc.high:
            raise BudgetAllocationExceededError()
        rem_low = sc.low - sum_low
        rem_base = sc.base - sum_base
        rem_high = sc.high - sum_high
        # Keep reserve ordered safely when rounding differences vary across scenarios.
        ordered = sorted((rem_low, rem_base, rem_high))
        reserve = ScenarioValues(low=ordered[0], base=ordered[1], high=ordered[2])

    bidding_guidance, pacing_note = _OBJECTIVE_STRUCTURE[objective]
    structure = CampaignStructureSpec(
        objective=objective,
        bidding_guidance=bidding_guidance,
        pacing_note=pacing_note,
    )
    creative_req = CreativeRequirement(
        creative_format=creative_format,
        recommended_aspect_ratios=_ASPECT_RATIOS[creative_format],
        required_elements=(
            "Original brand/product visual owned or licensed by the advertiser",
            "Clear primary hook within first 2 seconds (video) or top 125 chars (text)",
            "Explicit value proposition and matching destination/message CTA",
        ),
        recommended_variations=3,
        compliance_notes=(
            "Do not copy competitor copyrighted media, trademarks, or unverified claims.",
            "Template only; no AI copy or assets are auto-generated in TASK 13.",
        ),
    )
    testing_plan = _build_testing_plan(objective, campaign_duration_days)
    scaling_plan = _build_scaling_plan(objective)
    return CampaignTemplatePlan(
        template_id=f"toolnet-{objective}-template-v1",
        objective=objective,
        campaign_structure=structure,
        ad_group_templates=tuple(ad_groups),
        total_allocation_percent=total_pct,
        unallocated_budget_reserve=reserve,
        creative_requirements=creative_req,
        testing_plan=testing_plan,
        scaling_plan=scaling_plan,
    )


def _build_testing_plan(
    objective: CampaignObjective, duration_days: int
) -> tuple[TestingPlanStep, ...]:
    phase1_days = max(1, min(3, duration_days))
    phase2_days = max(1, min(7, duration_days))
    if objective == "reach":
        return (
            TestingPlanStep(
                phase="Phase 1 — Hook & Format Validation",
                duration_days_hint=phase1_days,
                hypothesis="Compare 2-3 original visual hooks to identify lowest CPM and stable frequency.",
                variables_to_test=("Creative hook/thumbnail", "Aspect ratio placement fit"),
                evaluation_metrics=("CPM", "Frequency", "Cost per 1,000 Reach"),
                decision_guideline="Keep creatives meeting target CPM without rapid frequency saturation.",
            ),
            TestingPlanStep(
                phase="Phase 2 — Audience Segment Comparison",
                duration_days_hint=phase2_days,
                hypothesis="Compare broad vs customer-selected interest clusters for incremental reach.",
                variables_to_test=("Broad vs interest audience slot",),
                evaluation_metrics=("Reach", "Cost per Reach", "Frequency"),
                decision_guideline="Shift allocation toward segments delivering lower Cost per Reach.",
            ),
        )
    if objective == "traffic":
        return (
            TestingPlanStep(
                phase="Phase 1 — Angle & CTR Validation",
                duration_days_hint=phase1_days,
                hypothesis="Test distinct value-proposition headlines and CTAs to validate CTR and CPC.",
                variables_to_test=("Headline angle", "Opening visual", "CTA wording"),
                evaluation_metrics=("CTR", "CPC", "Landing page load/view rate"),
                decision_guideline="Pause low-CTR variants after minimum statistical impressions threshold.",
            ),
            TestingPlanStep(
                phase="Phase 2 — Landing Page & Audience Qualification",
                duration_days_hint=phase2_days,
                hypothesis="Verify traffic quality across customer-selected audience segments.",
                variables_to_test=("Broad vs intent segment", "Landing page hero alignment"),
                evaluation_metrics=("CPC", "Clicks", "On-site bounce/engagement"),
                decision_guideline="Prioritize segments with lower CPC and verified landing engagement.",
            ),
        )
    return (
        TestingPlanStep(
            phase="Phase 1 — Offer & Conversation Hook Test",
            duration_days_hint=phase1_days,
            hypothesis="Test problem-solution vs direct consultation creatives for conversation efficiency.",
            variables_to_test=("Primary offer framing", "Greeting prompt / quick replies"),
            evaluation_metrics=("Conversation Rate", "Cost per Conversation", "CTR"),
            decision_guideline="Retain creatives generating qualified conversations within target cost.",
        ),
        TestingPlanStep(
            phase="Phase 2 — Audience & Lead Quality Calibration",
            duration_days_hint=phase2_days,
            hypothesis="Evaluate broad discovery vs pain-point segments using real chat qualification.",
            variables_to_test=("Audience slot", "Qualifying message script"),
            evaluation_metrics=("Conversations", "Cost per Conversation", "Real close rate"),
            decision_guideline="Only scale segments verified against real sales/lead quality.",
        ),
    )


def _build_scaling_plan(objective: CampaignObjective) -> tuple[ScalingPlanRule, ...]:
    metric_label = {
        "reach": "Cost per 1,000 Reach and Frequency",
        "traffic": "CPC and landing engagement",
        "messages": "Cost per Conversation and qualified lead rate",
    }[objective]
    return (
        ScalingPlanRule(
            trigger_condition=f"Live {metric_label} meets target consistently over >= 3 consecutive days.",
            recommended_action="Increase budget gradually (e.g., 15%-20% increments) or duplicate winning creative into a new audience slot.",
            guardrail="Confirm real business conversion/ROAS in Meta Ads Manager before scaling; never scale from modeled estimates alone.",
        ),
        ScalingPlanRule(
            trigger_condition="Observed Frequency rises sharply alongside rising unit cost.",
            recommended_action="Rotate fresh original creative variations instead of increasing spend on fatigued assets.",
            guardrail="Do not exceed user-defined maximum planned budget without explicit plan approval.",
        ),
    )
