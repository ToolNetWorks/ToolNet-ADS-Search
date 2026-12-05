"""Pydantic schemas for Meta Marketing Insights API requests and responses."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


InsightMetric = Literal[
    "spend",
    "impressions",
    "reach",
    "frequency",
    "clicks",
    "ctr",
    "cpc",
    "cpm",
    "conversions",
    "conversion_rate",
    "cost_per_conversion",
    "video_plays",
    "video_p25_watched_actions",
    "video_p50_watched_actions",
    "video_p75_watched_actions",
    "video_p100_watched_actions",
    "video_thruplay_watched_actions",
    "video_avg_time_watched_actions",
    "engagement",
    "post_engagement",
    "page_engagement",
    "link_clicks",
    "outbound_clicks",
    "landing_page_views",
    "purchases",
    "purchase_value",
    "add_to_cart",
    "initiate_checkout",
    "leads",
    "complete_registration",
    "contact",
    "customize_product",
    "donate",
    "find_location",
    "schedule",
    "start_trial",
    "submit_application",
    "subscribe",
]


InsightBreakdown = Literal[
    "age",
    "gender",
    "country",
    "region",
    "impression_device",
    "publisher_platform",
    "platform_position",
    "device_platform",
    "product_id",
]


DatePreset = Literal[
    "today",
    "yesterday",
    "this_month",
    "last_month",
    "this_quarter",
    "last_quarter",
    "this_year",
    "last_year",
    "last_3d",
    "last_7d",
    "last_14d",
    "last_28d",
    "last_30d",
    "last_90d",
    "last_week_mon_sun",
    "last_week_sun_sat",
    "this_week_mon_today",
    "this_week_sun_today",
    "maximum",
]


TimeIncrement = Literal[
    "all_days",
    "1",
    "7",
    "30",
]


class AdAccountInsightsRequest(BaseModel):
    """Request parameters for ad account insights."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    account_id: str = Field(pattern=r"^act_\d+$")
    metrics: tuple[InsightMetric, ...] = Field(min_length=1, max_length=50)
    breakdowns: tuple[InsightBreakdown, ...] = Field(default=(), max_length=10)
    date_preset: DatePreset | None = None
    since: date | None = None
    until: date | None = None
    time_increment: TimeIncrement | None = None
    level: Literal["account", "campaign", "adset", "ad"] = "ad"
    filtering: list[dict[str, Any]] = Field(default_factory=list)
    limit: int = Field(default=1000, ge=1, le=5000)

    @model_validator(mode="after")
    def validate_date_range(self) -> AdAccountInsightsRequest:
        if self.date_preset is None:
            if self.since is None or self.until is None:
                raise ValueError("Either date_preset or both since/until must be provided")
            if self.until < self.since:
                raise ValueError("until date cannot be before since date")
        return self


class InsightDataPoint(BaseModel):
    """Single data point from Marketing API insights."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    date_start: date
    date_stop: date
    campaign_id: str | None = None
    campaign_name: str | None = None
    adset_id: str | None = None
    adset_name: str | None = None
    ad_id: str | None = None
    ad_name: str | None = None
    spend: Decimal = Field(default=Decimal(0), ge=0)
    impressions: int = Field(default=0, ge=0)
    reach: int | None = Field(default=None, ge=0)
    frequency: Decimal | None = Field(default=None, ge=0)
    clicks: int = Field(default=0, ge=0)
    ctr: Decimal | None = Field(default=None, ge=0)
    cpc: Decimal | None = Field(default=None, ge=0)
    cpm: Decimal | None = Field(default=None, ge=0)
    conversions: int = Field(default=0, ge=0)
    conversion_rate: Decimal | None = Field(default=None, ge=0)
    cost_per_conversion: Decimal | None = Field(default=None, ge=0)
    video_plays: int | None = None
    video_p25: int | None = None
    video_p50: int | None = None
    video_p75: int | None = None
    video_p100: int | None = None
    video_thruplay: int | None = None
    video_avg_time: Decimal | None = None
    engagement: int | None = None
    post_engagement: int | None = None
    page_engagement: int | None = None
    link_clicks: int | None = None
    outbound_clicks: int | None = None
    landing_page_views: int | None = None
    purchases: int | None = None
    purchase_value: Decimal | None = None
    add_to_cart: int | None = None
    initiate_checkout: int | None = None
    leads: int | None = None
    complete_registration: int | None = None
    contact: int | None = None
    customize_product: int | None = None
    donate: int | None = None
    find_location: int | None = None
    schedule: int | None = None
    start_trial: int | None = None
    submit_application: int | None = None
    subscribe: int | None = None
    age: str | None = None
    gender: str | None = None
    country: str | None = None
    region: str | None = None
    impression_device: str | None = None
    publisher_platform: str | None = None
    platform_position: str | None = None
    device_platform: str | None = None
    product_id: str | None = None


class AdAccountInsightsResponse(BaseModel):
    """Response from ad account insights query."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    data: tuple[InsightDataPoint, ...] = ()
    paging: dict[str, Any] = Field(default_factory=dict)
    summary: dict[str, Any] = Field(default_factory=dict)
    account_id: str
    requested_metrics: tuple[InsightMetric, ...]
    requested_breakdowns: tuple[InsightBreakdown, ...]
    date_preset: DatePreset | None = None
    since: date | None = None
    until: date | None = None
    time_increment: TimeIncrement | None = None
    level: Literal["account", "campaign", "adset", "ad"]


class ObservedCampaignPerformance(BaseModel):
    """Normalized campaign performance from Marketing API for calibration."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    campaign_id: str = Field(min_length=1, max_length=120)
    campaign_name: str | None = Field(default=None, max_length=200)
    date_start: date
    date_end: date
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    spend: Decimal = Field(ge=0)
    impressions: int = Field(ge=0, le=999_999_999_999_999_999)
    reach: int | None = Field(default=None, ge=0, le=999_999_999_999_999_999)
    clicks: int | None = Field(default=None, ge=0, le=999_999_999_999_999_999)
    conversions: int | None = Field(default=None, ge=0, le=999_999_999_999_999_999)
    ctr: Decimal | None = None
    cpc: Decimal | None = None
    cpm: Decimal | None = None
    frequency: Decimal | None = None
    conversion_rate: Decimal | None = None
    cost_per_conversion: Decimal | None = None
    video_plays: int | None = None
    video_p25: int | None = None
    video_p50: int | None = None
    video_p75: int | None = None
    video_p100: int | None = None
    video_thruplay: int | None = None
    video_avg_time: Decimal | None = None
    engagement: int | None = None
    publisher_platform: str | None = None
    platform_position: str | None = None
    objective: str | None = None
    buying_type: str | None = None
    bid_strategy: str | None = None

    @model_validator(mode="after")
    def validate_derived_metrics(self) -> ObservedCampaignPerformance:
        if self.impressions > 0 and self.spend > 0:
            self.cpm = (self.spend / Decimal(self.impressions)) * Decimal(1000)
        if self.impressions > 0 and self.clicks is not None and self.clicks > 0:
            self.ctr = Decimal(self.clicks) / Decimal(self.impressions)
        if self.clicks is not None and self.clicks > 0 and self.spend > 0:
            self.cpc = self.spend / Decimal(self.clicks)
        if self.reach is not None and self.reach > 0 and self.impressions >= self.reach:
            self.frequency = Decimal(self.impressions) / Decimal(self.reach)
        if self.reach is not None and self.reach > 0 and self.conversions is not None and self.conversions > 0:
            self.conversion_rate = Decimal(self.conversions) / Decimal(self.reach)
        if self.conversions is not None and self.conversions > 0 and self.spend > 0:
            self.cost_per_conversion = self.spend / Decimal(self.conversions)
        return self


class CampaignPerformanceSummary(BaseModel):
    """Aggregated campaign performance for benchmark calibration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: str
    observation_start: date
    observation_end: date
    observation_days: int
    total_campaigns: int
    total_spend: Decimal
    total_impressions: int
    total_reach: int | None = None
    total_clicks: int | None = None
    total_conversions: int | None = None
    weighted_cpm: Decimal | None = None
    weighted_ctr: Decimal | None = None
    weighted_cpc: Decimal | None = None
    weighted_frequency: Decimal | None = None
    weighted_conversion_rate: Decimal | None = None
    weighted_cost_per_conversion: Decimal | None = None
    sample_size: int
    confidence_level: Literal["high", "medium", "low", "unavailable"]
    warnings: tuple[str, ...] = ()
    methodology: tuple[str, ...] = ()


class CalibrationRequest(BaseModel):
    """Request to calibrate benchmarks from Marketing API data."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    account_ids: tuple[str, ...] = Field(min_length=1, max_length=20)
    since: date
    until: date
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    country: str | None = Field(default=None, pattern=r"^(?:[A-Z]{2}|EU)$")
    industry: str | None = Field(default=None, min_length=1, max_length=120)
    objective: str | None = Field(default=None, min_length=1, max_length=120)
    publisher_platform: str | None = Field(default=None, min_length=1, max_length=64)
    media_type: Literal["image", "video", "mixed"] | None = None
    min_campaign_spend: Decimal = Field(default=Decimal(0), ge=0)
    min_campaign_impressions: int = Field(default=0, ge=0)
    require_reported_reach: bool = True


class CalibrationResult(BaseModel):
    """Result of benchmark calibration from Marketing API data."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    calibration_id: UUID
    requested_at: datetime
    completed_at: datetime | None = None
    status: Literal["pending", "completed", "failed"] = "pending"
    account_ids: tuple[str, ...]
    observations_count: int = 0
    benchmarks_created: int = 0
    benchmarks_updated: int = 0
    calibration_summary: CampaignPerformanceSummary | None = None
    error_message: str | None = None