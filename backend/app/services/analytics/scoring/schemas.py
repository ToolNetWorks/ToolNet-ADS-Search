"""Typed contracts for Burst Index, Scaling Score, Eligibility, and Explainability."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.models.scoring import (
    SCORING_ALGORITHM_VERSION,
    SCORING_CONFIG_VERSION,
)
from backend.app.services.analytics.history.schemas import DataCoverage

BURST_ALGORITHM_VERSION = "burst-index-v1.0"
SCALING_ALGORITHM_VERSION = "scaling-score-v1.0"

ScoringStatus = Literal[
    "COMPUTED",
    "INSUFFICIENT_DATA",
    "STALE_DATA",
    "INCOMPATIBLE_SCOPE",
    "INVALID_BASELINE",
]
ScoringContextKind = Literal["fanpage", "verified_domain", "advertisement"]
AdDeliveryStatus = Literal["active", "inactive", "paused", "unknown"]

DEFAULT_SCORING_LIMITATIONS: tuple[str, ...] = (
    (
        "Heuristic weights and thresholds are uncalibrated against live production "
        "campaign performance and may be re-weighted under future config versions."
    ),
    (
        "Scores reflect authorized local warehouse observations only and do not imply "
        "actual advertiser budget, spend, revenue, ROAS, profitability, or real Ad Set/Campaign counts."
    ),
    (
        "Ads failing eligibility (insufficient history, stale confirmation, incompatible scope, "
        "or zero baseline) return null rather than synthetic 0 and are excluded from score rankings."
    ),
)

_STANDARD_OBSERVED_SCOPES: frozenset[str] = frozenset(
    {
        "authorized_local_warehouse",
        "local_warehouse",
        "gateway_miss",
        "gateway_refresh",
        "caller_provided",
    }
)


class BurstIndexWeights(BaseModel):
    """Validated heuristic weights for 7-day Burst Index summing strictly to 1.0."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    active_ads_growth: float = Field(default=0.35, ge=0.0, le=1.0)
    newly_launched_ads: float = Field(default=0.25, ge=0.0, le=1.0)
    creative_group_expansion: float = Field(default=0.20, ge=0.0, le=1.0)
    launch_velocity: float = Field(default=0.15, ge=0.0, le=1.0)
    history_completeness: float = Field(default=0.05, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_sum_equals_one(self) -> BurstIndexWeights:
        total = (
            self.active_ads_growth
            + self.newly_launched_ads
            + self.creative_group_expansion
            + self.launch_velocity
            + self.history_completeness
        )
        if not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=1e-6):
            raise ValueError(
                f"BurstIndexWeights must sum to 1.0 (100%), got {total:.6f}."
            )
        return self


class ScalingScoreWeights(BaseModel):
    """Validated heuristic weights for Scaling Score summing strictly to 1.0."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    verified_running_duration: float = Field(default=0.10, ge=0.0, le=1.0)
    confirmed_active_status: float = Field(default=0.10, ge=0.0, le=1.0)
    observed_creative_cluster: float = Field(default=0.25, ge=0.0, le=1.0)
    creative_group_evolution: float = Field(default=0.20, ge=0.0, le=1.0)
    active_ads_growth: float = Field(default=0.20, ge=0.0, le=1.0)
    snapshot_consistency: float = Field(default=0.08, ge=0.0, le=1.0)
    data_coverage: float = Field(default=0.07, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_sum_equals_one(self) -> ScalingScoreWeights:
        total = (
            self.verified_running_duration
            + self.confirmed_active_status
            + self.observed_creative_cluster
            + self.creative_group_evolution
            + self.active_ads_growth
            + self.snapshot_consistency
            + self.data_coverage
        )
        if not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=1e-6):
            raise ValueError(
                f"ScalingScoreWeights must sum to 1.0 (100%), got {total:.6f}."
            )
        return self


class ScoringAlgorithmConfig(BaseModel):
    """Versioned, deterministic configuration for heuristic scoring and eligibility."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    algorithm_version: str = SCORING_ALGORITHM_VERSION
    burst_algorithm_version: str = BURST_ALGORITHM_VERSION
    scaling_algorithm_version: str = SCALING_ALGORITHM_VERSION
    config_version: str = SCORING_CONFIG_VERSION
    weights_are_heuristic_uncalibrated: bool = True

    window_days: int = Field(default=7, ge=7, le=7)
    min_ad_current_observed_days: int = Field(default=1, ge=1, le=7)
    min_baseline_observed_days: int = Field(default=2, ge=1, le=7)
    min_current_observed_days: int = Field(default=3, ge=1, le=7)
    min_total_coverage_ratio: float = Field(default=0.35, gt=0.0, le=1.0)
    max_staleness_hours: int = Field(default=72, ge=1, le=720)
    min_baseline_active_ads: int = Field(default=1, ge=1, le=100)
    min_baseline_observed_ads: int = Field(default=1, ge=1, le=100)

    # Outlier winsorization caps so extreme creative/ad counts saturate cleanly within 0..100.
    active_growth_rate_cap: float = Field(default=3.0, gt=0.1, le=20.0)
    cluster_expansion_rate_cap: float = Field(default=2.0, gt=0.1, le=20.0)
    newly_launched_count_cap: int = Field(default=10, ge=1, le=500)
    launch_velocity_daily_cap: float = Field(default=2.0, gt=0.1, le=50.0)
    running_days_saturation_cap: int = Field(default=30, ge=5, le=365)
    cluster_size_saturation_cap: int = Field(default=8, ge=2, le=200)

    # Discovery tab readiness thresholds (TASK 12 consumes eligibility flags).
    ready_to_scale_min_score: float = Field(default=60.0, ge=0.0, le=100.0)
    weekly_breakout_min_score: float = Field(default=60.0, ge=0.0, le=100.0)

    burst_weights: BurstIndexWeights = Field(default_factory=BurstIndexWeights)
    scaling_weights: ScalingScoreWeights = Field(default_factory=ScalingScoreWeights)


class ScoreComponent(BaseModel):
    """Single explainable sub-score component with raw input, normalized 0..100, and contribution."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    metric: Literal["burst_index", "scaling_score"]
    name: str
    weight: float = Field(ge=0.0, le=1.0)
    raw_input: float | int | str | None = None
    normalized_value: float | None = Field(default=None, ge=0.0, le=100.0)
    contribution: float | None = Field(default=None, ge=0.0, le=100.0)
    available: bool
    outlier_capped: bool = False
    unit: str
    note: str


class EvidenceReference(BaseModel):
    """Pointer to an authorized local warehouse observation, snapshot, or entity scope."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal[
        "advertisement",
        "ad_snapshot",
        "creative_group_snapshot",
        "creative_group",
        "fanpage_scope",
        "verified_domain_scope",
    ]
    reference_id: str
    provider: str | None = None
    snapshot_date: date | None = None
    observed_at: datetime | None = None
    last_confirmed_at: datetime | None = None
    observed_scope: str | None = None
    summary: str | None = None


class ScoringDataCoverage(BaseModel):
    """Combined 7d baseline + 7d current observation coverage without gap interpolation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    baseline_coverage: DataCoverage
    current_coverage: DataCoverage
    total_requested_days: int = Field(ge=1)
    total_observed_days: int = Field(ge=0)
    total_coverage_ratio: float = Field(ge=0.0, le=1.0)
    ad_current_observed_days: int = Field(ge=0)
    ad_baseline_observed_days: int = Field(ge=0)
    latest_confirmed_at: datetime | None = None
    interpolated: bool = False


class TabEligibilityAssessment(BaseModel):
    """Precomputed readiness indicators for future Discovery tabs (`ready_to_scale`, `weekly_breakout`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ready_to_scale: bool = False
    weekly_breakout: bool = False
    ready_to_scale_reasons: list[str] = Field(default_factory=list)
    weekly_breakout_reasons: list[str] = Field(default_factory=list)


class AdScoringResult(BaseModel):
    """Full explainable Burst Index & Scaling Score output for one advertisement."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    advertisement_id: UUID
    platform: str
    library_id: str
    burst_index: float | None = Field(default=None, ge=0.0, le=100.0)
    scaling_score: float | None = Field(default=None, ge=0.0, le=100.0)
    algorithm_version: str
    burst_algorithm_version: str = BURST_ALGORITHM_VERSION
    scaling_algorithm_version: str = SCALING_ALGORITHM_VERSION
    config_version: str = SCORING_CONFIG_VERSION
    calculated_at: datetime
    report_cutoff: date
    window_start: date
    window_end: date
    baseline_start: date
    baseline_end: date
    context_scope_kind: ScoringContextKind
    context_scope_key: str
    score_components: list[ScoreComponent] = Field(default_factory=list)
    scoring_status: ScoringStatus
    eligibility_reasons: list[str] = Field(default_factory=list)
    ready_to_scale_eligible: bool = False
    weekly_breakout_eligible: bool = False
    tab_eligibility: TabEligibilityAssessment = Field(
        default_factory=TabEligibilityAssessment
    )
    data_coverage: ScoringDataCoverage
    evidence_references: list[EvidenceReference] = Field(default_factory=list)
    data_limitations: list[str] = Field(
        default_factory=lambda: list(DEFAULT_SCORING_LIMITATIONS)
    )
    evaluated_providers: list[str] = Field(default_factory=list)
    score_expires_at: datetime | None = None
    snapshot_references: dict[str, Any] = Field(default_factory=dict)


class BatchScoringResult(BaseModel):
    """Bounded batch execution summary for persistence & Search filter materialization."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    calculated_at: datetime
    report_cutoff: date
    algorithm_version: str
    config_version: str
    evaluated_count: int = Field(ge=0)
    computed_count: int = Field(ge=0)
    ineligible_count: int = Field(ge=0)
    persisted_count: int = Field(ge=0)
    results: list[AdScoringResult] = Field(default_factory=list)


class EntityScoringSummary(BaseModel):
    """Authorized entity context (Fanpage / Domain / Creative Group) scoring overview."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entity_type: Literal["fanpage", "verified_domain", "creative_group"]
    entity_key: str
    calculated_at: datetime
    report_cutoff: date
    algorithm_version: str
    config_version: str
    evaluated_ads_count: int = Field(ge=0)
    computed_ads_count: int = Field(ge=0)
    ready_to_scale_count: int = Field(ge=0)
    weekly_breakout_count: int = Field(ge=0)
    max_burst_index: float | None = Field(default=None, ge=0.0, le=100.0)
    max_scaling_score: float | None = Field(default=None, ge=0.0, le=100.0)
    top_scored_ads: list[AdScoringResult] = Field(default_factory=list)
    data_limitations: list[str] = Field(
        default_factory=lambda: list(DEFAULT_SCORING_LIMITATIONS)
    )


@dataclass(frozen=True)
class ScoringCandidateInputs:
    """Immutable snapshot & context inputs passed into pure eligibility & scoring functions."""

    advertisement_id: UUID
    platform: str
    library_id: str
    page_id: str | None
    country_code: str | None
    current_status: AdDeliveryStatus
    start_date: date | None
    end_date: date | None
    first_seen_at: datetime
    last_seen_at: datetime
    duplicate_evidence_status: str | None
    latest_creative_count: int
    current_creative_group_id: UUID | None
    authorized_providers: tuple[str, ...]
    source_permission_valid: bool
    min_source_retention_expires_at: datetime | None

    calculated_at: datetime
    report_cutoff: date
    baseline_start: date
    baseline_end: date
    current_start: date
    current_end: date
    timezone_name: str = "UTC"
    contributing_providers: tuple[str, ...] = ()

    ad_baseline_observed_dates: tuple[date, ...] = ()
    ad_current_observed_dates: tuple[date, ...] = ()
    ad_current_active_dates: tuple[date, ...] = ()
    ad_verified_active_dates: tuple[date, ...] = ()
    ad_latest_confirmed_at: datetime | None = None
    ad_earliest_verified_observed_at: datetime | None = None

    context_scope_kind: ScoringContextKind = "advertisement"
    context_scope_key: str = ""
    context_baseline_observed_dates: tuple[date, ...] = ()
    context_current_observed_dates: tuple[date, ...] = ()
    context_latest_confirmed_at: datetime | None = None
    baseline_observed_ads: int = 0
    baseline_active_ads: int = 0
    current_observed_ads: int = 0
    current_active_ads: int = 0
    current_newly_launched_ads_7d: int = 0
    current_ads_with_start_date_count: int = 0

    baseline_cluster_ads: int | None = None
    current_cluster_ads: int | None = None
    current_active_cluster_ads: int | None = None

    baseline_providers: tuple[str, ...] = ()
    current_providers: tuple[str, ...] = ()
    baseline_observed_scopes: tuple[str, ...] = ()
    current_observed_scopes: tuple[str, ...] = ()
    platform_consistent: bool = True

    evidence_references: tuple[EvidenceReference, ...] = field(default_factory=tuple)
    snapshot_references: dict[str, Any] = field(default_factory=dict)


def normalize_observed_scope_family(scope: str) -> str:
    """Group standard warehouse ingestion scopes while isolating distinct slice scopes."""

    cleaned = scope.strip().casefold()
    if cleaned in _STANDARD_OBSERVED_SCOPES:
        return "warehouse_standard"
    return cleaned
