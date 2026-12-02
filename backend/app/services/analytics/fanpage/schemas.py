"""Response contracts for Fanpage Analyzer (TASK 08)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from backend.app.services.analytics.schemas import ObservedAdStatistics


class FanpageSummary(BaseModel):
    """Distinct Fanpage analytics summary keyed strictly by `(platform, page_id)`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: str
    page_id: str = Field(min_length=1, max_length=255)
    page_name: str
    page_url: str | None = None
    avatar_url: str | None = None
    followers: int | None = Field(default=None, ge=0)
    likes: int | None = Field(default=None, ge=0)
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    total_observed_ads: int = Field(ge=0)
    active_ads: int = Field(ge=0)
    stopped_ads: int = Field(ge=0)
    unknown_status_ads: int = Field(ge=0)
    new_ads_5d: int = Field(ge=0)
    creative_group_count: int = Field(ge=0)
    related_ad_count: int = Field(ge=0)
    verified_domains: list[str] = Field(default_factory=list)


class FanpageAnalysisResult(FanpageSummary):
    """Detailed authorized Fanpage analysis with explicit scope and boundaries."""

    statistics: ObservedAdStatistics
    founded_at: None = None
    scope_note: str = (
        "Counts reflect distinct authorized local advertisements observed under this "
        "specific (platform, page_id) identity; followers/likes are null unless directly observed."
    )
    disclaimer: str = (
        "Observed metrics do not represent full competitor ad inventory, Fanpage creation date, "
        "estimated spend, or reach; same-name Fanpages are never merged."
    )


class FanpageSearchPage(BaseModel):
    """Keyset-paginated authorized Fanpage search results."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    items: list[FanpageSummary]
    returned_count: int = Field(ge=0)
    has_more: bool
    next_cursor: str | None = None
    observed_scope: str = "authorized_local_warehouse"
    disclaimer: str = (
        "Each entry represents a distinct (platform, page_id) identity with active authorized local ads; "
        "same-name Fanpages are returned separately."
    )
