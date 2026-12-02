"""Service contracts for advertisement tracking, timelines, duration, and growth."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

HistoryWindowPreset = Literal["5d", "7d", "14d", "30d", "custom"]
EntityScopeKind = Literal[
    "advertisement",
    "creative_group",
    "fanpage",
    "domain",
    "warehouse",
]
RunningDurationBasis = Literal[
    "start_to_report_cutoff",
    "start_to_verified_end",
    "paused_noncontinuous",
]
ComparisonStatus = Literal[
    "computed",
    "insufficient_data",
    "incompatible_scope",
]


class RunningDurationAssessment(BaseModel):
    """Explicit separation between calendar ad schedule, cutoff date, and confirmed days."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    running_days: int | None = Field(default=None, ge=1)
    calendar_span_days: int | None = Field(default=None, ge=1)
    confirmed_active_days: int = Field(default=0, ge=0)
    is_continuous_verified: bool = False
    continuous_delivery_claimed: bool = False
    basis: RunningDurationBasis | None = None
    start_date: date | None = None
    end_date: date | None = None
    report_cutoff_date: date
    timezone_name: str = "UTC"
    data_quality: str
    note: str


class DataCoverage(BaseModel):
    """Transparency into which calendar days inside a window actually have snapshots."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    window_start: date
    window_end: date
    requested_days: int = Field(ge=1)
    observed_days: int = Field(ge=0)
    missing_days: int = Field(ge=0)
    coverage_ratio: float = Field(ge=0.0, le=1.0)
    has_gaps: bool
    missing_observation_dates: list[date] = Field(default_factory=list)
    interpolated: bool = False


class HistoryProvenanceMetadata(BaseModel):
    """Source, cutoff, methodology, and honest limitations for every history response."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    observed_scope: str = "authorized_local_warehouse"
    permitted_providers: list[str] = Field(default_factory=list)
    report_cutoff_at_utc: datetime
    report_cutoff_date: date
    timezone_name: str = "UTC"
    latest_observation_at: datetime | None = None
    latest_confirmed_at: datetime | None = None
    methodology: str
    data_limitations: list[str] = Field(default_factory=list)
    disclaimer: str = (
        "History reflects verified local observations within permitted source scopes only. "
        "Missing observation dates are never interpolated, disappearance from a scan does not "
        "imply stopped delivery, and an increase in observed creatives does not prove higher budget or spend."
    )


class GrowthSummaryMetrics(BaseModel):
    """Deduplicated observed entity/warehouse metrics across a single day or bounded window."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    observed_ads: int = Field(ge=0)
    active_ads: int = Field(ge=0)
    stopped_ads: int = Field(ge=0)
    unknown_status_ads: int = Field(ge=0)
    newly_launched_ads: int = Field(ge=0)
    newly_discovered_ads: int = Field(ge=0)
    creative_groups: int = Field(ge=0)
    exact_duplicate_ads: int = Field(ge=0)
    near_duplicate_ads: int = Field(ge=0)
    fanpage_related_ads: int = Field(ge=0)
    domain_related_ads: int = Field(ge=0)
    distinct_fanpages: int = Field(ge=0)
    ads_with_start_date_count: int = Field(default=0, ge=0)


class DailyTimelinePoint(GrowthSummaryMetrics):
    """One observed UTC snapshot date inside a daily timeline (no fabricated gap days)."""

    snapshot_date: date
    min_observed_at: datetime
    latest_confirmed_at: datetime
    snapshot_present: bool = True


class MetricDelta(BaseModel):
    """Absolute and relative change with explicit zero-baseline & scope protection."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    current: int | None = None
    baseline: int | None = None
    absolute_change: int | None = None
    percentage_change: float | None = None
    basis: Literal[
        "relative_to_baseline",
        "zero_or_invalid_baseline",
        "insufficient_data",
        "incompatible_scope",
    ]


class ComparisonScopeSpec(BaseModel):
    """Scope parameters checked before comparing two periods or snapshots."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entity_type: EntityScopeKind
    entity_key: str
    window_days: int = Field(ge=1)
    platform: str | None = None
    country: str | None = None
    permitted_providers: tuple[str, ...] = ()


class PeriodComparison(BaseModel):
    """Comparison between current window/snapshot and a compatible baseline."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    comparison_status: ComparisonStatus
    has_sufficient_data: bool
    is_scope_compatible: bool
    incompatibility_reason: str | None = None
    baseline_start: date | None = None
    baseline_end: date | None = None
    current_start: date | None = None
    current_end: date | None = None
    observed_ads: MetricDelta
    active_ads: MetricDelta
    stopped_ads: MetricDelta
    unknown_status_ads: MetricDelta
    newly_launched_ads: MetricDelta
    newly_discovered_ads: MetricDelta
    creative_groups: MetricDelta
    exact_duplicate_ads: MetricDelta
    near_duplicate_ads: MetricDelta
    fanpage_related_ads: MetricDelta
    domain_related_ads: MetricDelta


class AdSnapshotEvent(BaseModel):
    """One chronological point-in-time observation snapshot of an advertisement."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot_id: UUID
    snapshot_date: date
    observed_at: datetime
    last_confirmed_at: datetime
    confirmation_count: int = Field(ge=1)
    source_updated_at: datetime | None = None
    provider: str
    page_id: str | None = None
    status: Literal["active", "inactive", "paused", "unknown"]
    start_date: date | None = None
    end_date: date | None = None
    impressions_min: int | None = None
    impressions_max: int | None = None
    creative_count: int = Field(ge=0)
    creative_signature: str | None = None
    verified_domains: list[str] = Field(default_factory=list)
    creative_group_id: UUID | None = None
    creative_group_key: str | None = None
    creative_group_classification: str | None = None
    creative_group_member_count: int | None = None
    observed_scope: str
    data_quality: str
    evidence: dict[str, Any] | None = None


class AdvertisementHistory(BaseModel):
    """Full tracking timeline, duration assessment, and coverage for one advertisement."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    advertisement_id: UUID
    platform: str
    library_id: str
    page_id: str | None = None
    page_name: str | None = None
    title: str | None = None
    current_status: Literal["active", "inactive", "paused", "unknown"]
    start_date: date | None = None
    end_date: date | None = None
    first_seen_at: datetime
    last_seen_at: datetime
    earliest_verified_observed_at: datetime | None = None
    latest_observation_at: datetime | None = None
    latest_confirmed_at: datetime | None = None
    providers: list[str] = Field(default_factory=list)
    verified_domains: list[str] = Field(default_factory=list)
    current_creative_count: int = Field(ge=0)
    current_creative_group_id: UUID | None = None
    duration: RunningDurationAssessment
    snapshots: list[AdSnapshotEvent] = Field(default_factory=list)
    returned_snapshot_count: int = Field(ge=0)
    has_more_snapshots: bool = False
    next_snapshot_cursor: str | None = None
    data_coverage: DataCoverage
    missing_observation_dates: list[date] = Field(default_factory=list)
    provenance: HistoryProvenanceMetadata


class CreativeGroupHistory(BaseModel):
    """Immutable historical timeline and growth metrics for a creative group."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    group_id: UUID | None = None
    group_key: str
    classification: str
    media_type: str
    algorithm_version: str
    window_preset: HistoryWindowPreset
    summary: GrowthSummaryMetrics
    daily_timeline: list[DailyTimelinePoint] = Field(default_factory=list)
    period_comparison: PeriodComparison
    snapshot_comparison: PeriodComparison | None = None
    data_coverage: DataCoverage
    missing_observation_dates: list[date] = Field(default_factory=list)
    latest_observation_at: datetime | None = None
    provenance: HistoryProvenanceMetadata


class FanpageMetadataPoint(BaseModel):
    """Provider-scoped point-in-time Fanpage metadata snapshot."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot_date: date
    observed_at: datetime
    last_confirmed_at: datetime
    provider: str
    page_name: str
    followers: int | None = None
    likes: int | None = None


class FanpageHistory(BaseModel):
    """Historical timeline and growth analysis for an authorized `(platform, page_id)`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: str
    page_id: str
    page_name: str
    page_url: str | None = None
    first_seen_at: datetime
    last_seen_at: datetime
    window_preset: HistoryWindowPreset
    summary: GrowthSummaryMetrics
    daily_timeline: list[DailyTimelinePoint] = Field(default_factory=list)
    metadata_snapshots: list[FanpageMetadataPoint] = Field(default_factory=list)
    period_comparison: PeriodComparison
    snapshot_comparison: PeriodComparison | None = None
    data_coverage: DataCoverage
    missing_observation_dates: list[date] = Field(default_factory=list)
    latest_observation_at: datetime | None = None
    provenance: HistoryProvenanceMetadata


class DomainHistory(BaseModel):
    """Historical timeline and growth analysis for a verified product domain."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    registrable_domain: str
    verified_hostnames: list[str] = Field(default_factory=list)
    window_preset: HistoryWindowPreset
    summary: GrowthSummaryMetrics
    daily_timeline: list[DailyTimelinePoint] = Field(default_factory=list)
    period_comparison: PeriodComparison
    snapshot_comparison: PeriodComparison | None = None
    data_coverage: DataCoverage
    missing_observation_dates: list[date] = Field(default_factory=list)
    latest_observation_at: datetime | None = None
    provenance: HistoryProvenanceMetadata


class GrowthOverview(BaseModel):
    """Authorized local warehouse growth timeline (bounded window, no raw full scans)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: str | None = None
    country: str | None = None
    window_preset: HistoryWindowPreset
    summary: GrowthSummaryMetrics
    daily_timeline: list[DailyTimelinePoint] = Field(default_factory=list)
    period_comparison: PeriodComparison
    snapshot_comparison: PeriodComparison | None = None
    data_coverage: DataCoverage
    missing_observation_dates: list[date] = Field(default_factory=list)
    latest_observation_at: datetime | None = None
    provenance: HistoryProvenanceMetadata
