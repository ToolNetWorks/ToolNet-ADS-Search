"""Shared analytics observation statistics and related-ad contracts (TASK 08)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.search import Cursor
from backend.app.services.search.local_schemas import LocalSearchAd

RelationReason = Literal[
    "same_fanpage",
    "same_verified_domain",
    "same_creative_group",
]


class ObservedAdStatistics(BaseModel):
    """Identity-deduplicated local advertisement statistics strictly bounded to policy."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    total_observed_ads: int = Field(ge=0)
    active_ads: int = Field(ge=0)
    stopped_ads: int = Field(ge=0)
    unknown_status_ads: int = Field(ge=0)
    new_ads_5d: int = Field(ge=0)
    ads_with_start_date_count: int = Field(ge=0)
    creative_group_count: int = Field(ge=0)
    new_ads_window_days: int = 5
    new_ads_cutoff_date: date
    as_of_date_utc: date
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    observed_scope: str = "authorized_local_warehouse"
    disclaimer: str = (
        "Observed counts reflect distinct authorized local advertisement identities only; "
        "not full competitor coverage, Ad Set counts, or estimated spend/reach."
    )


class RelatedAdItem(BaseModel):
    """One authorized local ad paired with its explicit relationship reason."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ad: LocalSearchAd
    relation_reason: RelationReason
    relation_reference: str
    relation_note: str


class RelatedAdsPage(BaseModel):
    """Keyset-paginated related advertisement list with source-policy guarantees."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    relation_reason: RelationReason
    relation_reference: str
    items: list[RelatedAdItem]
    returned_count: int = Field(ge=0)
    has_more: bool
    next_cursor: Cursor | None = None
    query_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    upstream_attempted: bool = False
    gateway_requests_made: int = 0
    observed_scope: str = "authorized_local_warehouse"
    disclaimer: str = (
        "Related advertisements are queried exclusively from authorized local records; "
        "Gateway, AI, and external URL fetches are never triggered."
    )
