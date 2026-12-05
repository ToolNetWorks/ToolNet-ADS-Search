"""Strict fail-closed data eligibility rules for Burst Index & Scaling Score."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from backend.app.services.analytics.history.duration import compute_running_duration
from backend.app.services.analytics.history.growth import evaluate_data_coverage
from backend.app.services.analytics.history.schemas import RunningDurationAssessment
from backend.app.services.analytics.scoring.schemas import (
    ScoringAlgorithmConfig,
    ScoringCandidateInputs,
    ScoringDataCoverage,
    ScoringStatus,
    TabEligibilityAssessment,
    normalize_observed_scope_family,
)


@dataclass(frozen=True)
class EligibilityDecision:
    """Deterministic eligibility gate outcome distinguishing null causes clearly."""

    status: ScoringStatus
    eligible: bool
    reasons: tuple[str, ...]
    data_coverage: ScoringDataCoverage
    duration: RunningDurationAssessment
    effective_duration_days: int | None


def are_observation_scopes_compatible(
    inputs: ScoringCandidateInputs,
) -> tuple[bool, tuple[str, ...]]:
    """Verify baseline and current windows share compatible platform, provider & scope."""

    reasons: list[str] = []
    if not inputs.platform_consistent:
        reasons.append("snapshot_platform_mismatch")

    base_providers = {p.strip().casefold() for p in inputs.baseline_providers if p.strip()}
    curr_providers = {p.strip().casefold() for p in inputs.current_providers if p.strip()}
    if base_providers and curr_providers and not (base_providers & curr_providers):
        reasons.append("disjoint_providers_between_baseline_and_current")

    base_families = {
        normalize_observed_scope_family(s)
        for s in inputs.baseline_observed_scopes
        if s.strip()
    }
    curr_families = {
        normalize_observed_scope_family(s)
        for s in inputs.current_observed_scopes
        if s.strip()
    }
    if base_families and curr_families and base_families != curr_families:
        reasons.append(
            "incompatible_observed_scope:"
            f"{','.join(sorted(base_families))}!={','.join(sorted(curr_families))}"
        )

    return not reasons, tuple(reasons)


def evaluate_scoring_eligibility(
    inputs: ScoringCandidateInputs,
    config: ScoringAlgorithmConfig,
) -> EligibilityDecision:
    """Evaluate all 7 eligibility pillars fail-closed without silent 0 substitution."""

    baseline_cov = evaluate_data_coverage(
        window_start=inputs.baseline_start,
        window_end=inputs.baseline_end,
        observed_dates=inputs.context_baseline_observed_dates,
    )
    current_cov = evaluate_data_coverage(
        window_start=inputs.current_start,
        window_end=inputs.current_end,
        observed_dates=inputs.context_current_observed_dates,
    )
    total_requested = baseline_cov.requested_days + current_cov.requested_days
    total_observed = baseline_cov.observed_days + current_cov.observed_days
    total_ratio = round(total_observed / max(1, total_requested), 4)
    latest_confirmed = inputs.ad_latest_confirmed_at or inputs.context_latest_confirmed_at

    coverage_summary = ScoringDataCoverage(
        baseline_coverage=baseline_cov,
        current_coverage=current_cov,
        total_requested_days=total_requested,
        total_observed_days=total_observed,
        total_coverage_ratio=total_ratio,
        ad_current_observed_days=len(
            {
                d
                for d in inputs.ad_current_observed_dates
                if inputs.current_start <= d <= inputs.current_end
            }
        ),
        ad_baseline_observed_days=len(
            {
                d
                for d in inputs.ad_baseline_observed_dates
                if inputs.baseline_start <= d <= inputs.baseline_end
            }
        ),
        latest_confirmed_at=latest_confirmed,
        interpolated=False,
    )

    duration = compute_running_duration(
        status=inputs.current_status,
        start_date=inputs.start_date,
        end_date=inputs.end_date,
        as_of=inputs.calculated_at,
        status_observed_at=inputs.ad_latest_confirmed_at or inputs.context_latest_confirmed_at,
        status_freshness_seconds=config.max_staleness_hours * 3600,
        verified_active_dates=inputs.ad_verified_active_dates,
    )

    # 1. Source permission gate (fail-closed)
    if not inputs.source_permission_valid or not inputs.authorized_providers:
        return EligibilityDecision(
            status="INSUFFICIENT_DATA",
            eligible=False,
            reasons=("unauthorized_or_revoked_source",),
            data_coverage=coverage_summary,
            duration=duration,
            effective_duration_days=None,
        )

    # 2. Must have at least one verified observation on the target advertisement
    if inputs.ad_latest_confirmed_at is None:
        return EligibilityDecision(
            status="INSUFFICIENT_DATA",
            eligible=False,
            reasons=("no_verified_ad_observations",),
            data_coverage=coverage_summary,
            duration=duration,
            effective_duration_days=None,
        )

    # 3. Scope compatibility across available baseline & current observations
    scope_ok, scope_reasons = are_observation_scopes_compatible(inputs)
    if not scope_ok:
        return EligibilityDecision(
            status="INCOMPATIBLE_SCOPE",
            eligible=False,
            reasons=scope_reasons,
            data_coverage=coverage_summary,
            duration=duration,
            effective_duration_days=None,
        )

    # 4. Staleness gate on latest confirmed observation timestamp
    staleness_limit = timedelta(hours=config.max_staleness_hours)
    confirmed_age = inputs.calculated_at - inputs.ad_latest_confirmed_at
    if confirmed_age > staleness_limit:
        return EligibilityDecision(
            status="STALE_DATA",
            eligible=False,
            reasons=("latest_confirmed_at_exceeds_staleness_threshold",),
            data_coverage=coverage_summary,
            duration=duration,
            effective_duration_days=None,
        )

    # 5. Window & coverage minimums (no interpolation for missing days)
    insufficient_reasons: list[str] = []
    if coverage_summary.ad_current_observed_days < config.min_ad_current_observed_days:
        insufficient_reasons.append("insufficient_ad_current_observations")
    if current_cov.observed_days < config.min_current_observed_days:
        insufficient_reasons.append("insufficient_current_window_coverage")
    if baseline_cov.observed_days < config.min_baseline_observed_days:
        insufficient_reasons.append("insufficient_baseline_window_coverage")
    if total_ratio < config.min_total_coverage_ratio:
        insufficient_reasons.append("total_coverage_below_threshold")

    # 6. Verified delivery status, running duration ground truth, and creative evidence
    effective_duration_days: int | None = None
    if duration.running_days is not None:
        effective_duration_days = duration.running_days
    elif (
        inputs.current_status == "paused"
        and inputs.start_date is not None
        and inputs.start_date <= inputs.report_cutoff
        and duration.confirmed_active_days >= 1
    ):
        effective_duration_days = duration.confirmed_active_days

    if inputs.start_date is None:
        insufficient_reasons.append("missing_verified_start_date")
    elif duration.data_quality in {"invalid_future_start_date", "invalid_date_order"}:
        insufficient_reasons.append(duration.data_quality)
    elif inputs.current_status == "unknown":
        insufficient_reasons.append("unverified_ad_status_unknown")
    elif effective_duration_days is None:
        insufficient_reasons.append("insufficient_verified_duration_basis")

    if inputs.current_ads_with_start_date_count < 1:
        insufficient_reasons.append("missing_scope_start_date_evidence")

    has_creative_evidence = (
        inputs.duplicate_evidence_status in {"clustered", "evaluated_unique"}
        or inputs.latest_creative_count >= 1
    )
    if (
        not has_creative_evidence
        or inputs.baseline_cluster_ads is None
        or inputs.current_cluster_ads is None
    ):
        insufficient_reasons.append("insufficient_creative_evidence")

    if insufficient_reasons:
        return EligibilityDecision(
            status="INSUFFICIENT_DATA",
            eligible=False,
            reasons=tuple(insufficient_reasons),
            data_coverage=coverage_summary,
            duration=duration,
            effective_duration_days=effective_duration_days,
        )

    # 7. Baseline denominator validation (zero baseline -> INVALID_BASELINE)
    invalid_baseline_reasons: list[str] = []
    if inputs.baseline_observed_ads < config.min_baseline_observed_ads:
        invalid_baseline_reasons.append("baseline_observed_ads_zero_or_below_minimum")
    if inputs.baseline_active_ads < config.min_baseline_active_ads:
        invalid_baseline_reasons.append("baseline_active_ads_zero_or_below_minimum")

    if invalid_baseline_reasons:
        return EligibilityDecision(
            status="INVALID_BASELINE",
            eligible=False,
            reasons=tuple(invalid_baseline_reasons),
            data_coverage=coverage_summary,
            duration=duration,
            effective_duration_days=effective_duration_days,
        )

    return EligibilityDecision(
        status="COMPUTED",
        eligible=True,
        reasons=("all_eligibility_checks_passed",),
        data_coverage=coverage_summary,
        duration=duration,
        effective_duration_days=effective_duration_days,
    )


def evaluate_future_tab_eligibility(
    *,
    inputs: ScoringCandidateInputs,
    decision: EligibilityDecision,
    config: ScoringAlgorithmConfig,
    burst_index: float | None,
    scaling_score: float | None,
) -> TabEligibilityAssessment:
    """Evaluate TASK 12 future Discovery tab eligibility (`ready_to_scale`, `weekly_breakout`)."""

    if not decision.eligible or burst_index is None or scaling_score is None:
        reason = decision.reasons[0] if decision.reasons else "ineligible_scoring_status"
        return TabEligibilityAssessment(
            ready_to_scale=False,
            weekly_breakout=False,
            ready_to_scale_reasons=[reason],
            weekly_breakout_reasons=[reason],
        )

    rts_reasons: list[str] = []
    if inputs.current_status != "active":
        rts_reasons.append("ad_not_currently_active")
    if scaling_score < config.ready_to_scale_min_score:
        rts_reasons.append(
            f"scaling_score_below_threshold:{scaling_score:.2f}<{config.ready_to_scale_min_score:.2f}"
        )
    has_scale_signal = (
        (inputs.current_cluster_ads or 1) >= 2
        or inputs.current_active_ads > inputs.baseline_active_ads
    )
    if not has_scale_signal:
        rts_reasons.append("no_multi_creative_or_active_expansion_signal")

    wb_reasons: list[str] = []
    if inputs.current_status != "active":
        wb_reasons.append("ad_not_currently_active")
    if burst_index < config.weekly_breakout_min_score:
        wb_reasons.append(
            f"burst_index_below_threshold:{burst_index:.2f}<{config.weekly_breakout_min_score:.2f}"
        )
    has_breakout_signal = (
        inputs.current_newly_launched_ads_7d >= 1
        or inputs.current_active_ads > inputs.baseline_active_ads
    )
    if not has_breakout_signal:
        wb_reasons.append("no_recent_launch_or_7d_active_expansion")

    return TabEligibilityAssessment(
        ready_to_scale=not rts_reasons,
        weekly_breakout=not wb_reasons,
        ready_to_scale_reasons=rts_reasons or ["meets_ready_to_scale_heuristic_criteria"],
        weekly_breakout_reasons=wb_reasons or ["meets_weekly_breakout_heuristic_criteria"],
    )
