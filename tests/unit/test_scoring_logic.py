from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.app.services.analytics.scoring import (
    BURST_ALGORITHM_VERSION,
    SCALING_ALGORITHM_VERSION,
    SCORING_ALGORITHM_VERSION,
    SCORING_CONFIG_VERSION,
    BurstIndexWeights,
    ScalingScoreWeights,
    ScoringAlgorithmConfig,
    ScoringCandidateInputs,
    calculate_ad_scores,
)


def _window_dates(start: date, count: int) -> tuple[date, ...]:
    return tuple(start + timedelta(days=i) for i in range(count))


def _base_candidate(
    *,
    as_of: datetime,
    status: str = "active",
    start_date: date | None = date(2026, 11, 20),
    end_date: date | None = None,
    baseline_observed_ads: int = 2,
    baseline_active_ads: int = 2,
    current_observed_ads: int = 6,
    current_active_ads: int = 6,
    current_newly_launched_ads_7d: int = 4,
    current_ads_with_start_date_count: int = 6,
    baseline_cluster_ads: int | None = 1,
    current_cluster_ads: int | None = 5,
    current_active_cluster_ads: int | None = 5,
    ad_current_days: int = 7,
    context_baseline_days: int = 7,
    context_current_days: int = 7,
    confirmed_hours_ago: int = 2,
    duplicate_evidence_status: str | None = "clustered",
    latest_creative_count: int = 2,
    baseline_providers: tuple[str, ...] = ("toolzerhub",),
    current_providers: tuple[str, ...] = ("toolzerhub",),
    baseline_observed_scopes: tuple[str, ...] = ("gateway_miss",),
    current_observed_scopes: tuple[str, ...] = ("gateway_miss",),
    source_permission_valid: bool = True,
) -> ScoringCandidateInputs:
    report_cutoff = as_of.date()
    curr_start = report_cutoff - timedelta(days=6)
    base_end = curr_start - timedelta(days=1)
    base_start = base_end - timedelta(days=6)
    ad_curr = _window_dates(curr_start, ad_current_days)
    ad_base = _window_dates(base_start, 7) if start_date and start_date <= base_end else ()
    ctx_base = _window_dates(base_start, context_baseline_days)
    ctx_curr = _window_dates(curr_start, context_current_days)
    ad_active = (
        tuple(d for d in (ad_base + ad_curr) if d <= report_cutoff)
        if status == "active"
        else ad_base[:3]
    )
    return ScoringCandidateInputs(
        advertisement_id=uuid4(),
        platform="meta",
        library_id="900001",
        page_id="800001",
        country_code="VN",
        current_status=status,  # type: ignore[arg-type]
        start_date=start_date,
        end_date=end_date,
        first_seen_at=datetime(2026, 11, 18, 8, 0, tzinfo=UTC),
        last_seen_at=as_of - timedelta(hours=confirmed_hours_ago),
        duplicate_evidence_status=duplicate_evidence_status,
        latest_creative_count=latest_creative_count,
        current_creative_group_id=uuid4() if duplicate_evidence_status == "clustered" else None,
        authorized_providers=("toolzerhub",) if source_permission_valid else (),
        contributing_providers=("toolzerhub",),
        source_permission_valid=source_permission_valid,
        min_source_retention_expires_at=None,
        calculated_at=as_of,
        report_cutoff=report_cutoff,
        baseline_start=base_start,
        baseline_end=base_end,
        current_start=curr_start,
        current_end=report_cutoff,
        ad_baseline_observed_dates=ad_base,
        ad_current_observed_dates=ad_curr,
        ad_current_active_dates=ad_curr if status == "active" else ad_curr[:1],
        ad_verified_active_dates=ad_active,
        ad_latest_confirmed_at=as_of - timedelta(hours=confirmed_hours_ago),
        ad_earliest_verified_observed_at=datetime(2026, 11, 18, 8, 0, tzinfo=UTC),
        context_scope_kind="fanpage",
        context_scope_key="meta:800001",
        context_baseline_observed_dates=ctx_base,
        context_current_observed_dates=ctx_curr,
        context_latest_confirmed_at=as_of - timedelta(hours=confirmed_hours_ago),
        baseline_observed_ads=baseline_observed_ads,
        baseline_active_ads=baseline_active_ads,
        current_observed_ads=current_observed_ads,
        current_active_ads=current_active_ads,
        current_newly_launched_ads_7d=current_newly_launched_ads_7d,
        current_ads_with_start_date_count=current_ads_with_start_date_count,
        baseline_cluster_ads=baseline_cluster_ads,
        current_cluster_ads=current_cluster_ads,
        current_active_cluster_ads=current_active_cluster_ads,
        baseline_providers=baseline_providers,
        current_providers=current_providers,
        baseline_observed_scopes=baseline_observed_scopes,
        current_observed_scopes=current_observed_scopes,
        platform_consistent=True,
    )


def test_weights_validation_enforces_exact_hundred_percent_sum():
    cfg = ScoringAlgorithmConfig()
    assert cfg.algorithm_version == SCORING_ALGORITHM_VERSION
    assert cfg.burst_algorithm_version == BURST_ALGORITHM_VERSION
    assert cfg.scaling_algorithm_version == SCALING_ALGORITHM_VERSION
    assert cfg.config_version == SCORING_CONFIG_VERSION
    assert cfg.weights_are_heuristic_uncalibrated is True

    with pytest.raises(ValidationError):
        BurstIndexWeights(active_ads_growth=0.50)

    with pytest.raises(ValidationError):
        ScalingScoreWeights(observed_creative_cluster=0.60)


def test_growing_steady_declining_and_longevity_guard():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    growing = calculate_ad_scores(_base_candidate(as_of=now))
    assert growing.scoring_status == "COMPUTED"
    assert growing.burst_index is not None and 60.0 <= growing.burst_index <= 100.0
    assert growing.scaling_score is not None and 65.0 <= growing.scaling_score <= 100.0
    assert growing.ready_to_scale_eligible is True
    assert growing.weekly_breakout_eligible is True

    # Long-running steady unique ad (180 days active, 0 growth, 0 new launches, 1 creative)
    # must NOT score high merely for longevity.
    steady_old = calculate_ad_scores(
        _base_candidate(
            as_of=now,
            start_date=date(2026, 6, 5),
            baseline_observed_ads=3,
            baseline_active_ads=3,
            current_observed_ads=3,
            current_active_ads=3,
            current_newly_launched_ads_7d=0,
            current_ads_with_start_date_count=3,
            baseline_cluster_ads=1,
            current_cluster_ads=1,
            current_active_cluster_ads=1,
            duplicate_evidence_status="evaluated_unique",
            latest_creative_count=1,
        )
    )
    assert steady_old.scoring_status == "COMPUTED"
    assert steady_old.burst_index == pytest.approx(5.0)
    assert steady_old.scaling_score is not None and steady_old.scaling_score < 45.0
    assert steady_old.ready_to_scale_eligible is False
    assert steady_old.weekly_breakout_eligible is False

    # Declining inactive ad (verified end_date, campaign active count fell 8 -> 2).
    declining = calculate_ad_scores(
        _base_candidate(
            as_of=now,
            status="inactive",
            start_date=date(2026, 11, 10),
            end_date=date(2026, 12, 1),
            baseline_observed_ads=8,
            baseline_active_ads=8,
            current_observed_ads=8,
            current_active_ads=2,
            current_newly_launched_ads_7d=0,
            current_ads_with_start_date_count=8,
            baseline_cluster_ads=3,
            current_cluster_ads=2,
            current_active_cluster_ads=1,
        )
    )
    assert declining.scoring_status == "COMPUTED"
    assert declining.burst_index == pytest.approx(5.0)
    assert declining.scaling_score is not None and declining.scaling_score < steady_old.scaling_score  # type: ignore[operator]
    assert declining.ready_to_scale_eligible is False
    assert declining.weekly_breakout_eligible is False


def test_outlier_cap_determinism_and_valid_zero_distinguished_from_null():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    extreme = _base_candidate(
        as_of=now,
        baseline_observed_ads=1,
        baseline_active_ads=1,
        current_observed_ads=200,
        current_active_ads=200,
        current_newly_launched_ads_7d=150,
        current_ads_with_start_date_count=200,
        baseline_cluster_ads=1,
        current_cluster_ads=120,
        current_active_cluster_ads=100,
    )
    r1 = calculate_ad_scores(extreme)
    r2 = calculate_ad_scores(extreme)
    assert r1.model_dump() == r2.model_dump()
    assert r1.burst_index is not None and 0.0 <= r1.burst_index <= 100.0
    assert r1.scaling_score is not None and 0.0 <= r1.scaling_score <= 100.0
    assert any(c.outlier_capped for c in r1.score_components)

    # Zero valid computed Burst Index (custom weight 0 on history_completeness) vs None
    zero_burst_cfg = ScoringAlgorithmConfig(
        burst_weights=BurstIndexWeights(
            active_ads_growth=0.40,
            newly_launched_ads=0.25,
            creative_group_expansion=0.20,
            launch_velocity=0.15,
            history_completeness=0.0,
        )
    )
    steady = calculate_ad_scores(
        _base_candidate(
            as_of=now,
            baseline_observed_ads=2,
            baseline_active_ads=2,
            current_observed_ads=2,
            current_active_ads=2,
            current_newly_launched_ads_7d=0,
            current_ads_with_start_date_count=2,
            baseline_cluster_ads=1,
            current_cluster_ads=1,
            duplicate_evidence_status="evaluated_unique",
        ),
        config=zero_burst_cfg,
    )
    assert steady.scoring_status == "COMPUTED"
    assert steady.burst_index == 0.0

    # Baseline zero MUST yield null (None) + INVALID_BASELINE, never 0.0.
    zero_base = calculate_ad_scores(
        _base_candidate(as_of=now, baseline_observed_ads=4, baseline_active_ads=0)
    )
    assert zero_base.scoring_status == "INVALID_BASELINE"
    assert zero_base.burst_index is None
    assert zero_base.scaling_score is None
    assert "baseline_active_ads_zero_or_below_minimum" in zero_base.eligibility_reasons


def test_eligibility_rejects_stale_incompatible_missing_and_revoked_without_fake_zeros():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    stale = calculate_ad_scores(_base_candidate(as_of=now, confirmed_hours_ago=96))
    assert stale.scoring_status == "STALE_DATA"
    assert stale.burst_index is None
    assert stale.scaling_score is None

    incompat_scope = calculate_ad_scores(
        _base_candidate(
            as_of=now,
            baseline_observed_scopes=("country_us_slice",),
            current_observed_scopes=("country_vn_slice",),
        )
    )
    assert incompat_scope.scoring_status == "INCOMPATIBLE_SCOPE"
    assert incompat_scope.burst_index is None
    assert incompat_scope.scaling_score is None

    incompat_prov = calculate_ad_scores(
        _base_candidate(
            as_of=now,
            baseline_providers=("provider_a",),
            current_providers=("provider_b",),
        )
    )
    assert incompat_prov.scoring_status == "INCOMPATIBLE_SCOPE"
    assert "disjoint_providers_between_baseline_and_current" in incompat_prov.eligibility_reasons

    missing_start = calculate_ad_scores(
        _base_candidate(
            as_of=now,
            start_date=None,
            current_ads_with_start_date_count=0,
        )
    )
    assert missing_start.scoring_status == "INSUFFICIENT_DATA"
    assert missing_start.burst_index is None
    assert missing_start.scaling_score is None
    assert "missing_verified_start_date" in missing_start.eligibility_reasons

    missing_creative = calculate_ad_scores(
        _base_candidate(
            as_of=now,
            duplicate_evidence_status="insufficient_evidence",
            latest_creative_count=0,
            baseline_cluster_ads=None,
            current_cluster_ads=None,
        )
    )
    assert missing_creative.scoring_status == "INSUFFICIENT_DATA"
    assert "insufficient_creative_evidence" in missing_creative.eligibility_reasons

    revoked = calculate_ad_scores(_base_candidate(as_of=now, source_permission_valid=False))
    assert revoked.scoring_status == "INSUFFICIENT_DATA"
    assert revoked.burst_index is None
    assert revoked.scaling_score is None
    assert "unauthorized_or_revoked_source" in revoked.eligibility_reasons

    # Explainability contract checks
    ok = calculate_ad_scores(_base_candidate(as_of=now))
    dumped = ok.model_dump()
    for field_name in (
        "burst_index",
        "scaling_score",
        "algorithm_version",
        "calculated_at",
        "report_cutoff",
        "window_start",
        "window_end",
        "score_components",
        "scoring_status",
        "eligibility_reasons",
        "data_coverage",
        "evidence_references",
        "data_limitations",
    ):
        assert field_name in dumped
    assert dumped["data_coverage"]["interpolated"] is False
    assert "estimated_spend" not in dumped
    assert "estimated_reach" not in dumped
