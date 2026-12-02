"""Contracts for default ADS Library browsing and repository statistics."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from backend.app.schemas.search import Cursor, SearchMode
from backend.app.services.search.local_schemas import (
    CoverageAssessment,
    CoverageStatus,
    FreshnessAssessment,
    FreshnessStatus,
    LocalSearchAd,
    LocalSearchFilters,
    LocalSortDirection,
    LocalSortField,
)

LibraryTab = Literal["all", "new_5d", "ready_to_scale", "weekly_breakout", "active", "stopped"]
DiscoveryLibraryId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


def validate_library_tab_filters(tab: LibraryTab, f: LocalSearchFilters) -> None:
    if tab == "active":
        if f.active_status not in {"all", "active"} or (
            f.statuses is not None and set(f.statuses) != {"active"}
        ):
            raise ValueError(
                "Active tab cannot be combined with non-active status filters."
            )
    elif tab == "stopped" and (
        f.active_status not in {"all", "inactive", "paused"}
        or (f.statuses is not None and not set(f.statuses) <= {"inactive", "paused"})
    ):
        raise ValueError(
            "Stopped tab only accepts inactive or paused status filters."
        )


class LibraryQuery(BaseModel):
    """Read-only local ADS Library query without upstream Gateway or AI calls."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tab: LibraryTab = "all"
    keyword: str | None = Field(default=None, min_length=1, max_length=250)
    mode: SearchMode = "keyword"
    exact_match: bool = False
    provider: str = Field(
        default="toolzerhub",
        pattern=r"^[a-z0-9][a-z0-9_-]{0,99}$",
    )
    filters: LocalSearchFilters = Field(default_factory=LocalSearchFilters)
    sort_by: LocalSortField | None = None
    sort_direction: LocalSortDirection = "desc"
    page_size: int = Field(default=20, ge=1, le=100)
    cursor: Cursor | None = None

    @model_validator(mode="after")
    def validate_tab_filter_compatibility(self) -> LibraryQuery:
        validate_library_tab_filters(self.tab, self.filters)
        return self


class DiscoveryFeedQuery(BaseModel):
    """Session-seeded Smart Randomization Discovery Feed request (zero Gateway/AI calls)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tab: LibraryTab = "all"
    provider: str = Field(
        default="toolzerhub",
        pattern=r"^[a-z0-9][a-z0-9_-]{0,99}$",
    )
    filters: LocalSearchFilters = Field(default_factory=LocalSearchFilters)
    seed: str | None = Field(
        default=None,
        min_length=4,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]{4,64}$",
    )
    exclude_library_ids: list[DiscoveryLibraryId] = Field(
        default_factory=list,
        max_length=200,
    )
    page_size: int | None = Field(default=None, ge=1, le=50)
    cursor: Cursor | None = None

    @model_validator(mode="after")
    def validate_tab_filter_compatibility(self) -> DiscoveryFeedQuery:
        validate_library_tab_filters(self.tab, self.filters)
        return self


class DiscoveryFeedResponse(BaseModel):
    """Smart Randomized Discovery Feed page served cleanly from Shared ADS Database."""

    model_config = ConfigDict(frozen=True)

    tab: LibraryTab
    seed: str
    items: list[LocalSearchAd]
    returned_count: int = Field(ge=0)
    page_size: int = Field(ge=1, le=50)
    has_more: bool
    next_cursor: Cursor | None = None
    data_source: Literal["local"] = "local"
    upstream_attempted: Literal[False] = False
    upstream_status: str = "not_attempted"
    freshness_status: FreshnessStatus
    coverage_status: CoverageStatus
    last_observed_at: datetime | None = None
    oldest_observed_at: datetime | None = None
    latest_source_updated_at: datetime | None = None
    freshness: FreshnessAssessment
    coverage: CoverageAssessment
    query_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    excluded_count: int = Field(default=0, ge=0)
    diversity_enabled: bool = True
    new_ads_window_days: int | None = None
    new_ads_cutoff_date: date | None = None
    as_of_date_utc: date
    timezone: Literal["UTC"] = "UTC"
    algorithm_version: str = "discovery-feed-v1.0"
    growth_window_days: int | None = None
    ranking_basis: str = (
        "Smart randomization seeded per session across shared ads (priority: unseen, active, media, recent, valid scores; distributed by Fanpage & creative group)."
    )
    disclaimer: str = (
        "Khám phá ngẫu nhiên thông minh từ kho quảng cáo công khai dùng chung; không gọi Gateway hoặc AI."
    )


class LibraryResponse(BaseModel):
    """Local-only ADS Library page response with transparent date/scope metadata."""

    model_config = ConfigDict(frozen=True)

    tab: LibraryTab
    items: list[LocalSearchAd]
    returned_count: int = Field(ge=0)
    has_more: bool
    next_cursor: Cursor | None = None
    data_source: Literal["local"] = "local"
    upstream_attempted: Literal[False] = False
    upstream_status: str = "not_attempted"
    freshness_status: FreshnessStatus
    coverage_status: CoverageStatus
    last_observed_at: datetime | None = None
    oldest_observed_at: datetime | None = None
    latest_source_updated_at: datetime | None = None
    freshness: FreshnessAssessment
    coverage: CoverageAssessment
    query_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    new_ads_window_days: int | None = None
    new_ads_cutoff_date: date | None = None
    as_of_date_utc: date
    timezone: Literal["UTC"] = "UTC"
    algorithm_version: str = "discovery-v1.0"
    growth_window_days: int | None = None
    ranking_basis: str = "Requested local sort, NULLS LAST, then last_seen_at/id; observed data only."
    reason_codes: tuple[str, ...] = ()
    disclaimer: str = (
        "Kho quảng cáo đã lưu nội bộ từ các lần thu thập hợp lệ; "
        "không bao gồm toàn bộ thư viện Meta Ads Library."
    )


class StatisticsRequest(BaseModel):
    """Optional scope filters for computing ADS Library statistics."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    country: str | None = Field(default=None, pattern=r"^(?:[A-Z]{2}|ALL)$")
    platform: str | None = Field(default=None, min_length=1, max_length=32)

    @field_validator("country", mode="before")
    @classmethod
    def normalize_country(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip().upper()
            return None if not stripped or stripped == "ALL" else stripped
        return value

    @field_validator("platform", mode="before")
    @classmethod
    def normalize_platform(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip().casefold()
            return stripped or None
        return value


class ProviderStatistic(BaseModel):
    """Per-provider breakdown within authorized local library statistics."""

    model_config = ConfigDict(frozen=True)

    provider: str
    ad_count: int = Field(ge=0)
    active_count: int = Field(ge=0)
    stopped_count: int = Field(ge=0)
    unknown_count: int = Field(ge=0)
    last_observed_at: datetime | None = None


class LibraryStatistics(BaseModel):
    """Observed local ADS repository statistics without deferred analytics."""

    model_config = ConfigDict(frozen=True)

    computed_at: datetime
    timezone: Literal["UTC"] = "UTC"
    scope_country: str | None = None
    scope_platform: str | None = None
    permitted_providers: list[str]
    total_valid_ads: int = Field(ge=0)
    active_ads: int = Field(ge=0)
    stopped_ads: int = Field(ge=0)
    unknown_status_ads: int = Field(ge=0)
    new_ads_5d: int = Field(ge=0)
    new_ads_window_days: int = 5
    new_ads_cutoff_date: date
    total_fanpages: int = Field(ge=0)
    total_creatives: int = Field(ge=0)
    last_observed_at: datetime | None = None
    by_provider: list[ProviderStatistic] = Field(default_factory=list)
    disclaimer: str = (
        "Statistics reflect authorized observed local records only; does not include "
        "estimated spend, reach, scaling scores, or full Meta Ads Library coverage."
    )
