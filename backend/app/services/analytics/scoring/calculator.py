"""Deterministic, versioned Burst Index & Scaling Score formulas."""

from __future__ import annotations

import math

from backend.app.services.analytics.scoring.eligibility import (
    EligibilityDecision,
    evaluate_future_tab_eligibility,
    evaluate_scoring_eligibility,
)
from backend.app.services.analytics.scoring.schemas import (
    DEFAULT_SCORING_LIMITATIONS,
    AdScoringResult,
    ScoreComponent,
    ScoringAlgorithmConfig,
    ScoringCandidateInputs,
)


def _clamp_score(value: float) -> float:
    return round(min(100.0, max(0.0, value)), 4)


def _log_saturate_ratio(value: float, *, cap: float) -> tuple[float, bool]:
    """Map non-negative rate/count onto [0, 100] with smooth outlier capping."""

    if value <= 0.0:
        return 0.0, False
    outlier_capped = value > cap
    bounded = min(value, cap)
    normalized = (math.log1p(bounded) / math.log1p(cap)) * 100.0
    return _clamp_score(normalized), outlier_capped


def _build_burst_components(
    inputs: ScoringCandidateInputs,
    decision: EligibilityDecision,
    config: ScoringAlgorithmConfig,
) -> tuple[float | None, list[ScoreComponent]]:
    w = config.burst_weights
    eligible = decision.eligible
    cov = decision.data_coverage

    if not eligible:
        return None, [
            ScoreComponent(
                metric="burst_index",
                name="active_ads_growth",
                weight=w.active_ads_growth,
                raw_input=None,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="ratio",
                note="Withheld: eligibility checks did not pass; never substituted with 0.",
            ),
            ScoreComponent(
                metric="burst_index",
                name="newly_launched_ads",
                weight=w.newly_launched_ads,
                raw_input=None,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="verified_launches_7d",
                note="Withheld: eligibility checks did not pass; never substituted with 0.",
            ),
            ScoreComponent(
                metric="burst_index",
                name="creative_group_expansion",
                weight=w.creative_group_expansion,
                raw_input=None,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="ratio",
                note="Withheld: eligibility checks did not pass; never substituted with 0.",
            ),
            ScoreComponent(
                metric="burst_index",
                name="launch_velocity",
                weight=w.launch_velocity,
                raw_input=None,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="ads_per_observed_day",
                note="Withheld: eligibility checks did not pass; never substituted with 0.",
            ),
            ScoreComponent(
                metric="burst_index",
                name="history_completeness",
                weight=w.history_completeness,
                raw_input=cov.total_coverage_ratio,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="coverage_ratio",
                note="Withheld while overall scoring eligibility fails.",
            ),
        ]

    # 1. Active ads growth rate vs positive baseline
    growth_rate = (
        inputs.current_active_ads - inputs.baseline_active_ads
    ) / inputs.baseline_active_ads
    active_norm, active_capped = _log_saturate_ratio(
        max(0.0, growth_rate), cap=config.active_growth_rate_cap
    )

    # 2. Newly launched ads strictly from verified start_date inside current 7d
    launched = max(0, inputs.current_newly_launched_ads_7d)
    launch_share = min(1.0, launched / max(1, inputs.current_ads_with_start_date_count))
    launch_vol_norm, launch_capped = _log_saturate_ratio(
        float(launched), cap=float(config.newly_launched_count_cap)
    )
    launch_norm = _clamp_score(0.5 * (launch_share * 100.0) + 0.5 * launch_vol_norm)

    # 3. Point-in-time creative cluster expansion across baseline -> current
    assert inputs.baseline_cluster_ads is not None and inputs.current_cluster_ads is not None
    base_cluster = max(1, inputs.baseline_cluster_ads)
    cluster_growth_rate = (inputs.current_cluster_ads - base_cluster) / base_cluster
    cluster_norm, cluster_capped = _log_saturate_ratio(
        max(0.0, cluster_growth_rate), cap=config.cluster_expansion_rate_cap
    )

    # 4. New ad launch velocity (distinct verified-start launches per distinct observed day)
    velocity = launched / max(1, cov.current_coverage.observed_days)
    velocity_capped = velocity > config.launch_velocity_daily_cap
    velocity_norm = _clamp_score(
        min(1.0, velocity / config.launch_velocity_daily_cap) * 100.0
    )

    # 5. History completeness across 14d (7d baseline + 7d current)
    completeness_norm = _clamp_score(cov.total_coverage_ratio * 100.0)

    components = [
        ScoreComponent(
            metric="burst_index",
            name="active_ads_growth",
            weight=w.active_ads_growth,
            raw_input=round(growth_rate, 4),
            normalized_value=active_norm,
            contribution=round(w.active_ads_growth * active_norm, 4),
            available=True,
            outlier_capped=active_capped,
            unit="ratio",
            note=(
                f"Active ads delta {inputs.baseline_active_ads} -> {inputs.current_active_ads} "
                f"within {inputs.context_scope_kind} scope (capped at +{config.active_growth_rate_cap:.1f}x)."
            ),
        ),
        ScoreComponent(
            metric="burst_index",
            name="newly_launched_ads",
            weight=w.newly_launched_ads,
            raw_input=launched,
            normalized_value=launch_norm,
            contribution=round(w.newly_launched_ads * launch_norm, 4),
            available=True,
            outlier_capped=launch_capped,
            unit="verified_launches_7d",
            note=(
                f"{launched} ads with verified start_date in current 7d out of "
                f"{inputs.current_ads_with_start_date_count} ads with start_date."
            ),
        ),
        ScoreComponent(
            metric="burst_index",
            name="creative_group_expansion",
            weight=w.creative_group_expansion,
            raw_input=round(cluster_growth_rate, 4),
            normalized_value=cluster_norm,
            contribution=round(w.creative_group_expansion * cluster_norm, 4),
            available=True,
            outlier_capped=cluster_capped,
            unit="ratio",
            note=(
                f"Point-in-time cluster identity count {base_cluster} -> {inputs.current_cluster_ads} "
                "(deduplicated across providers; excludes revoked siblings)."
            ),
        ),
        ScoreComponent(
            metric="burst_index",
            name="launch_velocity",
            weight=w.launch_velocity,
            raw_input=round(velocity, 4),
            normalized_value=velocity_norm,
            contribution=round(w.launch_velocity * velocity_norm, 4),
            available=True,
            outlier_capped=velocity_capped,
            unit="ads_per_observed_day",
            note=(
                f"Distinct new launches per observed calendar day ({launched}/"
                f"{cov.current_coverage.observed_days}); invariant to scrape frequency."
            ),
        ),
        ScoreComponent(
            metric="burst_index",
            name="history_completeness",
            weight=w.history_completeness,
            raw_input=cov.total_coverage_ratio,
            normalized_value=completeness_norm,
            contribution=round(w.history_completeness * completeness_norm, 4),
            available=True,
            outlier_capped=False,
            unit="coverage_ratio",
            note=(
                f"{cov.total_observed_days}/{cov.total_requested_days} observed calendar days "
                "(no missing-day interpolation)."
            ),
        ),
    ]
    total = _clamp_score(sum(c.contribution or 0.0 for c in components))
    return total, components


def _build_scaling_components(
    inputs: ScoringCandidateInputs,
    decision: EligibilityDecision,
    config: ScoringAlgorithmConfig,
) -> tuple[float | None, list[ScoreComponent]]:
    w = config.scaling_weights
    eligible = decision.eligible
    cov = decision.data_coverage

    if not eligible:
        return None, [
            ScoreComponent(
                metric="scaling_score",
                name="verified_running_duration",
                weight=w.verified_running_duration,
                raw_input=decision.effective_duration_days,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="days",
                note="Withheld: eligibility checks did not pass.",
            ),
            ScoreComponent(
                metric="scaling_score",
                name="confirmed_active_status",
                weight=w.confirmed_active_status,
                raw_input=inputs.current_status,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="ratio",
                note="Withheld: eligibility checks did not pass.",
            ),
            ScoreComponent(
                metric="scaling_score",
                name="observed_creative_cluster",
                weight=w.observed_creative_cluster,
                raw_input=inputs.current_cluster_ads,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="cluster_ads",
                note="Withheld: eligibility checks did not pass.",
            ),
            ScoreComponent(
                metric="scaling_score",
                name="creative_group_evolution",
                weight=w.creative_group_evolution,
                raw_input=None,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="ratio",
                note="Withheld: eligibility checks did not pass.",
            ),
            ScoreComponent(
                metric="scaling_score",
                name="active_ads_growth",
                weight=w.active_ads_growth,
                raw_input=None,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="ratio",
                note="Withheld: eligibility checks did not pass.",
            ),
            ScoreComponent(
                metric="scaling_score",
                name="snapshot_consistency",
                weight=w.snapshot_consistency,
                raw_input=None,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="ratio",
                note="Withheld: eligibility checks did not pass.",
            ),
            ScoreComponent(
                metric="scaling_score",
                name="data_coverage",
                weight=w.data_coverage,
                raw_input=cov.total_coverage_ratio,
                normalized_value=None,
                contribution=None,
                available=False,
                unit="coverage_ratio",
                note="Withheld: eligibility checks did not pass.",
            ),
        ]

    # 1. Verified running duration (strictly bounded log saturation, weight 10% so longevity alone cannot score high)
    assert decision.effective_duration_days is not None
    dur_days = max(1, decision.effective_duration_days)
    dur_norm, dur_capped = _log_saturate_ratio(
        float(dur_days), cap=float(config.running_days_saturation_cap)
    )

    # 2. Confirmed active delivery status
    curr_active_dates = len(
        {
            d
            for d in inputs.ad_current_active_dates
            if inputs.current_start <= d <= inputs.current_end
        }
    )
    if inputs.current_status == "active":
        active_day_ratio = min(
            1.0, curr_active_dates / max(1, cov.ad_current_observed_days)
        )
        active_status_norm = _clamp_score(active_day_ratio * 100.0)
    else:
        # Stopped or paused ads drop active delivery score cleanly.
        active_day_ratio = 0.0
        active_status_norm = 0.0

    # 3. Deduplicated observed creative cluster footprint (NEVER claims Ad Set / Campaign count)
    assert inputs.baseline_cluster_ads is not None and inputs.current_cluster_ads is not None
    cluster_size = max(1, inputs.current_cluster_ads)
    cluster_size_norm, cluster_size_capped = _log_saturate_ratio(
        float(cluster_size - 1), cap=float(config.cluster_size_saturation_cap - 1)
    )

    # 4. Creative group evolution baseline -> current
    base_cluster = max(1, inputs.baseline_cluster_ads)
    cluster_growth_rate = (cluster_size - base_cluster) / base_cluster
    cluster_evo_norm, cluster_evo_capped = _log_saturate_ratio(
        max(0.0, cluster_growth_rate), cap=config.cluster_expansion_rate_cap
    )

    # 5. Active ads growth across compatible scope
    growth_rate = (
        inputs.current_active_ads - inputs.baseline_active_ads
    ) / inputs.baseline_active_ads
    growth_norm, growth_capped = _log_saturate_ratio(
        max(0.0, growth_rate), cap=config.active_growth_rate_cap
    )

    # 6. Snapshot consistency (distinct confirmed active calendar days / current observed window)
    if inputs.current_status == "active":
        consistency_ratio = min(
            1.0,
            max(curr_active_dates, 0) / max(1, cov.current_coverage.observed_days),
        )
    else:
        consistency_ratio = round(
            curr_active_dates / max(1, cov.current_coverage.observed_days), 4
        ) * 0.25
    consistency_norm = _clamp_score(consistency_ratio * 100.0)

    # 7. Data coverage completeness
    coverage_norm = _clamp_score(cov.total_coverage_ratio * 100.0)

    components = [
        ScoreComponent(
            metric="scaling_score",
            name="verified_running_duration",
            weight=w.verified_running_duration,
            raw_input=dur_days,
            normalized_value=dur_norm,
            contribution=round(w.verified_running_duration * dur_norm, 4),
            available=True,
            outlier_capped=dur_capped,
            unit="days",
            note=(
                f"{dur_days}d from verified duration ({decision.duration.data_quality}); "
                "longevity is capped at 10% weight so long runtime alone cannot score high."
            ),
        ),
        ScoreComponent(
            metric="scaling_score",
            name="confirmed_active_status",
            weight=w.confirmed_active_status,
            raw_input=round(active_day_ratio, 4),
            normalized_value=active_status_norm,
            contribution=round(w.confirmed_active_status * active_status_norm, 4),
            available=True,
            outlier_capped=False,
            unit="ratio",
            note=f"Current status={inputs.current_status}; {curr_active_dates} confirmed active days in 7d window.",
        ),
        ScoreComponent(
            metric="scaling_score",
            name="observed_creative_cluster",
            weight=w.observed_creative_cluster,
            raw_input=cluster_size,
            normalized_value=cluster_size_norm,
            contribution=round(w.observed_creative_cluster * cluster_size_norm, 4),
            available=True,
            outlier_capped=cluster_size_capped,
            unit="cluster_ads",
            note=(
                f"{cluster_size} authorized deduplicated ads sharing exact/near creative; "
                "not a verified Ad Set or Campaign count."
            ),
        ),
        ScoreComponent(
            metric="scaling_score",
            name="creative_group_evolution",
            weight=w.creative_group_evolution,
            raw_input=round(cluster_growth_rate, 4),
            normalized_value=cluster_evo_norm,
            contribution=round(w.creative_group_evolution * cluster_evo_norm, 4),
            available=True,
            outlier_capped=cluster_evo_capped,
            unit="ratio",
            note=f"Point-in-time cluster delta {base_cluster} -> {cluster_size} across windows.",
        ),
        ScoreComponent(
            metric="scaling_score",
            name="active_ads_growth",
            weight=w.active_ads_growth,
            raw_input=round(growth_rate, 4),
            normalized_value=growth_norm,
            contribution=round(w.active_ads_growth * growth_norm, 4),
            available=True,
            outlier_capped=growth_capped,
            unit="ratio",
            note=f"Compatible scope active ads delta {inputs.baseline_active_ads} -> {inputs.current_active_ads}.",
        ),
        ScoreComponent(
            metric="scaling_score",
            name="snapshot_consistency",
            weight=w.snapshot_consistency,
            raw_input=round(consistency_ratio, 4),
            normalized_value=consistency_norm,
            contribution=round(w.snapshot_consistency * consistency_norm, 4),
            available=True,
            outlier_capped=False,
            unit="ratio",
            note="Consistency across distinct observed calendar days (collection count excluded).",
        ),
        ScoreComponent(
            metric="scaling_score",
            name="data_coverage",
            weight=w.data_coverage,
            raw_input=cov.total_coverage_ratio,
            normalized_value=coverage_norm,
            contribution=round(w.data_coverage * coverage_norm, 4),
            available=True,
            outlier_capped=False,
            unit="coverage_ratio",
            note=f"{cov.total_observed_days}/{cov.total_requested_days} observed calendar days.",
        ),
    ]
    total = _clamp_score(sum(c.contribution or 0.0 for c in components))
    return total, components


def calculate_ad_scores(
    inputs: ScoringCandidateInputs,
    *,
    config: ScoringAlgorithmConfig | None = None,
) -> AdScoringResult:
    """Compute deterministic Burst Index & Scaling Score with full explainability."""

    cfg = config or ScoringAlgorithmConfig()
    decision = evaluate_scoring_eligibility(inputs, cfg)
    burst_score, burst_components = _build_burst_components(inputs, decision, cfg)
    scaling_score, scaling_components = _build_scaling_components(inputs, decision, cfg)
    tab_eligibility = evaluate_future_tab_eligibility(
        inputs=inputs,
        decision=decision,
        config=cfg,
        burst_index=burst_score,
        scaling_score=scaling_score,
    )

    limitations = list(DEFAULT_SCORING_LIMITATIONS)
    if decision.data_coverage.current_coverage.has_gaps or decision.data_coverage.baseline_coverage.has_gaps:
        limitations.append(
            "One or more calendar days lacked verified observations; gap days were excluded rather than interpolated."
        )

    evaluated_providers = sorted(
        {
            p.strip().casefold()
            for p in (
                *inputs.authorized_providers,
                *inputs.contributing_providers,
                *inputs.baseline_providers,
                *inputs.current_providers,
            )
            if p and p.strip()
        }
    )
    return AdScoringResult(
        advertisement_id=inputs.advertisement_id,
        platform=inputs.platform,
        library_id=inputs.library_id,
        burst_index=burst_score,
        scaling_score=scaling_score,
        algorithm_version=cfg.algorithm_version,
        burst_algorithm_version=cfg.burst_algorithm_version,
        scaling_algorithm_version=cfg.scaling_algorithm_version,
        config_version=cfg.config_version,
        calculated_at=inputs.calculated_at,
        report_cutoff=inputs.report_cutoff,
        window_start=inputs.current_start,
        window_end=inputs.current_end,
        baseline_start=inputs.baseline_start,
        baseline_end=inputs.baseline_end,
        context_scope_kind=inputs.context_scope_kind,
        context_scope_key=inputs.context_scope_key,
        score_components=burst_components + scaling_components,
        scoring_status=decision.status,
        eligibility_reasons=list(decision.reasons),
        ready_to_scale_eligible=tab_eligibility.ready_to_scale,
        weekly_breakout_eligible=tab_eligibility.weekly_breakout,
        tab_eligibility=tab_eligibility,
        data_coverage=decision.data_coverage,
        evidence_references=list(inputs.evidence_references),
        data_limitations=limitations,
        evaluated_providers=evaluated_providers,
        score_expires_at=inputs.min_source_retention_expires_at,
        snapshot_references=dict(inputs.snapshot_references),
    )
