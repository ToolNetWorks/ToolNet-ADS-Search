"""Response contracts for Domain Analyzer (TASK 08)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from backend.app.services.analytics.schemas import ObservedAdStatistics


class DomainFanpageLink(BaseModel):
    """Authorized Fanpage observed linking to a verified product domain."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: str
    page_id: str = Field(min_length=1, max_length=255)
    page_name: str | None = None
    page_url: str | None = None
    observed_ads: int = Field(ge=0)
    active_ads: int = Field(ge=0)
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None


class DomainSummary(BaseModel):
    """Verified product domain analytics aggregated strictly per registrable domain."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    registrable_domain: str
    observed_hostnames: list[str]
    valid_landing_urls: list[str]
    total_observed_ads: int = Field(ge=0)
    active_ads: int = Field(ge=0)
    stopped_ads: int = Field(ge=0)
    unknown_status_ads: int = Field(ge=0)
    new_ads_5d: int = Field(ge=0)
    creative_group_count: int = Field(ge=0)
    linked_fanpages: list[DomainFanpageLink]
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None


class DomainAnalysisResult(DomainSummary):
    """Detailed authorized product domain analytics with explicit non-ownership boundaries."""

    matched_hostname: str | None = None
    statistics: ObservedAdStatistics
    ownership_claim: None = None
    same_owner_inferred: bool = False
    scope_note: str = (
        "Includes verified domain associations backed by currently authorized local ads only; "
        "excludes social platforms, shorteners, tracking hosts, and unverified links."
    )
    disclaimer: str = (
        "Shared verified domains do not prove linked Fanpages belong to the same owner; "
        "counts reflect authorized local observations only, not full market volume."
    )


class DomainSearchPage(BaseModel):
    """Keyset-paginated verified product domain search results."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    items: list[DomainSummary]
    returned_count: int = Field(ge=0)
    has_more: bool
    next_cursor: str | None = None
    match_mode: str = "exact"
    observed_scope: str = "authorized_local_warehouse"
    disclaimer: str = (
        "Only verified domains backed by currently authorized local advertisements are returned; "
        "shared domains never assert shared Fanpage ownership."
    )
