"""Local-first search request, filter, freshness, coverage, and response contracts."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from backend.app.providers.gateway.schemas import CacheState
from backend.app.schemas.ads import META_PUBLISHER_PLATFORMS
from backend.app.schemas.analytics import PredictivePerformance
from backend.app.schemas.metrics import MetricAmount, MetricComparisonContext
from backend.app.schemas.search import Cursor, SearchMode, SearchQuery
from backend.app.services.search.exceptions import (
    UnsupportedFilterError,
    UnsupportedSortError,
)
from backend.app.services.search.schemas import SearchAd
from backend.app.utils.domain_normalization import (
    normalize_domain_search_fragment,
    parse_domain_or_url_input,
)

SearchExecutionMode = Literal["local_only", "auto", "refresh"]
DataSource = Literal["local", "gateway", "hybrid", "meta_official"]
FreshnessStatus = Literal["empty", "fresh", "partial_stale", "stale", "unknown"]
CoverageStatus = Literal["empty", "insufficient", "partial_observed", "unknown"]
LocalAdStatus = Literal["active", "inactive", "paused", "unknown"]
LocalActiveStatusFilter = Literal["all", "active", "inactive", "paused", "unknown"]
LocalSortField = Literal[
    "relevance",
    "start_date",
    "running_days",
    "first_seen_at",
    "last_seen_at",
    "duplicate_count",
    "similar_creative_count",
    "burst_index",
    "scaling_score",
    "estimated_spend",
    "estimated_reach",
]
LocalSortDirection = Literal["asc", "desc"]

_ESTIMATION_FILTER_FIELDS: tuple[str, ...] = (
    "estimated_spend_min",
    "estimated_spend_max",
    "estimated_reach_min",
    "estimated_reach_max",
)


class LocalSearchFilters(BaseModel):
    """Supported local PostgreSQL filters; deferred metrics fail closed if set."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    country: str | None = Field(default=None, pattern=r"^(?:[A-Z]{2}|ALL)$")
    language: str | None = Field(default=None, min_length=1, max_length=35)
    platform: str | None = Field(default=None, min_length=1, max_length=32)
    publisher_platforms: list[str] = Field(default_factory=list, max_length=20)
    publisher_platform_match_all: bool = False
    media_type: Literal["all", "image", "video"] = "all"
    active_status: LocalActiveStatusFilter = "all"
    statuses: list[LocalAdStatus] | None = Field(default=None, min_length=1, max_length=4)
    page_id: str | None = Field(default=None, min_length=1, max_length=255)
    fanpage_name: str | None = Field(default=None, min_length=1, max_length=500)
    page_name: str | None = Field(default=None, min_length=1, max_length=500)
    verified_domain: str | None = Field(default=None, min_length=1, max_length=253)
    domain: str | None = Field(default=None, min_length=1, max_length=2048)
    domain_match_mode: Literal["exact", "fuzzy"] = "exact"
    verified_domains_any: list[str] | None = Field(default=None, min_length=1, max_length=20)
    category: str | None = Field(default=None, min_length=1, max_length=255)
    exclude_advertisement_id: UUID | None = None
    start_date_from: date | None = None
    start_date_to: date | None = None
    end_date_from: date | None = None
    end_date_to: date | None = None
    min_running_days: int | None = Field(default=None, ge=1, le=36500)
    max_running_days: int | None = Field(default=None, ge=1, le=36500)

    # TASK 07 duplicate / creative group filters:
    duplicate_count_min: int | None = Field(default=None, ge=0, le=1_000_000)
    duplicate_count_max: int | None = Field(default=None, ge=0, le=1_000_000)
    similar_creative_count_min: int | None = Field(default=None, ge=0, le=1_000_000)
    similar_creative_count_max: int | None = Field(default=None, ge=0, le=1_000_000)
    creative_group_id: UUID | None = None

    # TASK 10 burst / scaling score filters (0..100 heuristic scores):
    burst_index_min: float | None = Field(default=None, ge=0.0, le=100.0)
    burst_index_max: float | None = Field(default=None, ge=0.0, le=100.0)
    scaling_score_min: float | None = Field(default=None, ge=0.0, le=100.0)
    scaling_score_max: float | None = Field(default=None, ge=0.0, le=100.0)

    # Both bounds compare the conservative lower bound in one explicit context.
    estimation_context: MetricComparisonContext | None = None
    estimated_spend_min: MetricAmount | None = None
    estimated_spend_max: MetricAmount | None = None
    estimated_reach_min: MetricAmount | None = None
    estimated_reach_max: MetricAmount | None = None

    @field_validator("country", mode="before")
    @classmethod
    def normalize_country(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip().upper()
            return stripped or None
        return value

    @field_validator("platform", "language", mode="before")
    @classmethod
    def normalize_lowercase_identifier(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip().casefold()
            return stripped or None
        return value

    @field_validator("publisher_platforms", mode="before")
    @classmethod
    def normalize_publisher_platforms(cls, values: str | list[str] | None) -> list[str]:
        """Normalize publisher_platforms: accept list[str] or comma-separated string."""
        if values is None:
            return []
        if isinstance(values, str):
            parts = [p.strip().lower() for p in values.split(",") if p.strip()]
        elif isinstance(values, list):
            parts = [str(p).strip().lower() for p in values if str(p).strip()]
        else:
            return []
        if any(not item for item in parts):
            raise ValueError("Publisher platforms cannot contain blank values.")
        allowed = frozenset(META_PUBLISHER_PLATFORMS)
        normalized = sorted({item for item in parts})
        unsupported = [item for item in normalized if item not in allowed]
        if unsupported:
            raise ValueError(
                f"Unsupported publisher platform filter value(s): {', '.join(unsupported)}"
            )
        return normalized

    @field_validator("verified_domain")
    @classmethod
    def normalize_verified_domain(cls, value: str | None) -> str | None:
        if value is None:
            return None
        candidate = value.strip().casefold().rstrip(".")
        if (
            not candidate
            or "://" in candidate
            or "/" in candidate
            or " " in candidate
            or "." not in candidate
        ):
            raise ValueError("verified_domain must be a valid hostname or domain.")
        return candidate

    @model_validator(mode="after")
    def validate_ranges_and_deferred_filters(self) -> LocalSearchFilters:
        for field_name in _ESTIMATION_FILTER_FIELDS:
            if getattr(self, field_name) is not None and self.estimation_context is None:
                raise UnsupportedFilterError(field_name)
        if (self.estimated_spend_min is not None or self.estimated_spend_max is not None) and self.estimation_context is not None and self.estimation_context.currency is None:
            raise ValueError("Spend comparison requires an explicit currency.")
        for metric in ("estimated_spend", "estimated_reach"):
            lower, upper = getattr(self, f"{metric}_min"), getattr(self, f"{metric}_max")
            if lower is not None and upper is not None and lower > upper:
                raise ValueError(f"{metric}_min must not exceed {metric}_max.")

        if self.active_status != "all" and self.statuses is not None:
            raise ValueError(
                "Specify either active_status or statuses, not both simultaneously."
            )
        if self.statuses is not None:
            self.statuses = sorted(set(self.statuses))

        if self.fanpage_name is not None and self.page_name is not None:
            raise ValueError(
                "Specify either fanpage_name or page_name, not both simultaneously."
            )
        if self.verified_domain is not None and self.domain is not None:
            raise ValueError(
                "Specify either verified_domain or domain, not both simultaneously."
            )
        if self.verified_domains_any is not None and (
            self.verified_domain is not None or self.domain is not None
        ):
            raise ValueError(
                "Specify verified_domains_any separately from domain/verified_domain."
            )
        if self.verified_domains_any is not None:
            normalized_any: list[str] = []
            for entry in self.verified_domains_any:
                parsed_entry = parse_domain_or_url_input(entry)
                if parsed_entry is None:
                    raise ValueError("verified_domains_any entries must be valid product domains.")
                normalized_any.append(parsed_entry.registrable_domain)
            self.verified_domains_any = sorted(set(normalized_any))
        if self.domain is not None:
            if self.domain_match_mode == "exact":
                parsed_domain = parse_domain_or_url_input(self.domain)
                if parsed_domain is None:
                    raise ValueError(
                        "domain must be a valid non-excluded product domain, subdomain, or URL."
                    )
                self.domain = parsed_domain.canonical_hostname
            else:
                fragment = normalize_domain_search_fragment(self.domain)
                if fragment is None:
                    raise ValueError(
                        "fuzzy domain search requires at least 3 valid non-excluded hostname characters."
                    )
                self.domain = fragment

        if (
            self.start_date_from is not None
            and self.start_date_to is not None
            and self.start_date_from > self.start_date_to
        ):
            raise ValueError("start_date_from must not exceed start_date_to.")
        if (
            self.end_date_from is not None
            and self.end_date_to is not None
            and self.end_date_from > self.end_date_to
        ):
            raise ValueError("end_date_from must not exceed end_date_to.")
        if (
            self.min_running_days is not None
            and self.max_running_days is not None
            and self.min_running_days > self.max_running_days
        ):
            raise ValueError("min_running_days must not exceed max_running_days.")
        if (
            self.duplicate_count_min is not None
            and self.duplicate_count_max is not None
            and self.duplicate_count_min > self.duplicate_count_max
        ):
            raise ValueError(
                "duplicate_count_min must not exceed duplicate_count_max."
            )
        if (
            self.similar_creative_count_min is not None
            and self.similar_creative_count_max is not None
            and self.similar_creative_count_min > self.similar_creative_count_max
        ):
            raise ValueError(
                "similar_creative_count_min must not exceed similar_creative_count_max."
            )
        if (
            self.burst_index_min is not None
            and self.burst_index_max is not None
            and self.burst_index_min > self.burst_index_max
        ):
            raise ValueError("burst_index_min must not exceed burst_index_max.")
        if (
            self.scaling_score_min is not None
            and self.scaling_score_max is not None
            and self.scaling_score_min > self.scaling_score_max
        ):
            raise ValueError("scaling_score_min must not exceed scaling_score_max.")
        return self


class LocalSearchQuery(BaseModel):
    """Submitted local-first search query supporting optional browse mode."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    keyword: str | None = Field(default=None, min_length=1, max_length=250)
    mode: SearchMode = "keyword"
    exact_match: bool = False
    provider: str = Field(
        default="auto",
        pattern=r"^[a-z0-9][a-z0-9_-]{0,99}$",
    )
    filters: LocalSearchFilters = Field(default_factory=LocalSearchFilters)
    sort_by: str | None = None
    sort_direction: LocalSortDirection = "desc"
    page_size: int = Field(default=20, ge=1, le=100)
    cursor: Cursor | None = None
    discovery_tab: Literal["all", "new_5d", "ready_to_scale", "weekly_breakout", "active", "stopped"] | None = None

    @field_validator("keyword")
    @classmethod
    def validate_searchable_keyword(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not any(character.isalnum() for character in value):
            raise ValueError("Search query must contain letters or numbers")
        return value

    @model_validator(mode="after")
    def validate_sort_and_exact_mode(self) -> LocalSearchQuery:
        if self.mode == "exact" and self.keyword is None:
            raise ValueError("Exact match mode requires a keyword.")
        if self.mode == "exact":
            self.exact_match = True

        resolved_sort = self.sort_by
        if resolved_sort is None:
            resolved_sort = "relevance" if self.keyword is not None else "last_seen_at"

        supported_sorts: frozenset[str] = frozenset(
            {
                "relevance",
                "start_date",
                "running_days",
                "first_seen_at",
                "last_seen_at",
                "duplicate_count",
                "similar_creative_count",
                "burst_index",
                "scaling_score",
                "estimated_spend",
                "estimated_reach",
            }
        )
        if resolved_sort not in supported_sorts:
            raise UnsupportedSortError(resolved_sort)
        if resolved_sort == "relevance" and self.keyword is None:
            raise UnsupportedSortError("relevance")
        if resolved_sort in {"estimated_spend", "estimated_reach"}:
            context = self.filters.estimation_context
            if context is None:
                raise UnsupportedSortError(resolved_sort)
            if resolved_sort == "estimated_spend" and context.currency is None:
                raise ValueError("Spend sort requires an explicit currency.")
        self.sort_by = resolved_sort
        return self

    @property
    def resolved_sort_by(self) -> LocalSortField:
        assert self.sort_by in {
            "relevance",
            "start_date",
            "running_days",
            "first_seen_at",
            "last_seen_at",
            "duplicate_count",
            "similar_creative_count",
            "burst_index",
            "scaling_score",
            "estimated_spend",
            "estimated_reach",
        }
        return self.sort_by  # type: ignore[return-value]

    @classmethod
    def from_search_query(
        cls,
        query: SearchQuery,
        *,
        filters: LocalSearchFilters | None = None,
        sort_by: LocalSortField | None = None,
        sort_direction: LocalSortDirection = "desc",
        cursor: Cursor | None = None,
        page_size: int | None = None,
    ) -> LocalSearchQuery:
        """Adapt shared `SearchQuery` (Keyword / Vision / Video) to local search."""

        merged_filters = filters or LocalSearchFilters(
            country=query.country,
            active_status=query.active_status,
            media_type=query.media_type,
        )
        return cls(
            keyword=query.keyword,
            mode=query.mode,
            exact_match=query.exact_match,
            provider=query.provider,
            filters=merged_filters,
            sort_by=sort_by,
            sort_direction=sort_direction,
            page_size=page_size if page_size is not None else query.page_size,
            cursor=cursor,
        )


class LocalSearchAd(SearchAd):
    """Local advertisement search result preserving NormalizedAd & SearchAd compatibility."""

    advertisement_id: UUID | None = None
    predictive: PredictivePerformance | None = None
    reach_history: list[dict[str, Any]] = Field(default_factory=list)
    details_checked_at: str | None = None
    detail_contract: str | None = None
    platform: str
    status: LocalAdStatus
    country_code: str | None = None
    language: str | None = None
    category: str | None = None
    verified_domains: list[str] = Field(default_factory=list)
    first_seen_at: datetime
    last_seen_at: datetime
    source_updated_at: datetime | None = None
    running_days: int | None = None
    running_days_basis: Literal["start_to_end", "start_to_utc_today"] | None = None
    running_days_cutoff: date | None = None
    providers: list[str] = Field(default_factory=list)
    observed_scope: str | None = None
    creative_media_types: list[str] = Field(default_factory=list)
    creative_group_id: UUID | None = None
    duplicate_count: int | None = Field(default=None, ge=0)
    similar_creative_count: int | None = Field(default=None, ge=0)
    duplicate_classification: str | None = None
    duplicate_scope_note: str | None = None
    estimated_spend_min: Decimal | None = None
    estimated_spend_max: Decimal | None = None
    estimated_reach_min: Decimal | None = None
    estimated_reach_max: Decimal | None = None
    estimation_context: MetricComparisonContext | None = None
    metric_estimates: dict[str, Any] = Field(default_factory=dict)
    burst_index: float | None = Field(default=None, ge=0.0, le=100.0)
    scaling_score: float | None = Field(default=None, ge=0.0, le=100.0)
    scoring_status: str | None = None
    scoring_algorithm_version: str | None = None
    scoring_config_version: str | None = None
    ready_to_scale_eligible: bool = False
    weekly_breakout_eligible: bool = False
    scoring_scope_note: str | None = None


class FreshnessAssessment(BaseModel):
    """Transparent freshness summary derived strictly from observed timestamps."""

    model_config = ConfigDict(frozen=True)

    status: FreshnessStatus
    last_observed_at: datetime | None = None
    oldest_observed_at: datetime | None = None
    latest_source_updated_at: datetime | None = None
    fresh_item_count: int = Field(default=0, ge=0)
    stale_item_count: int = Field(default=0, ge=0)
    freshness_threshold_seconds: int = Field(ge=1)
    provenance_scopes: list[str] = Field(default_factory=list)
    providers: list[str] = Field(default_factory=list)
    note: str


class CoverageAssessment(BaseModel):
    """Observed database coverage evaluation without claiming full Meta coverage."""

    model_config = ConfigDict(frozen=True)

    status: CoverageStatus
    returned_count: int = Field(ge=0)
    has_more: bool
    min_results_threshold: int = Field(ge=1)
    effective_min_results: int = Field(ge=1)
    is_narrow_scope: bool = False
    scope_description: str
    disclaimer: str = (
        "Observed inventory only; does not cover the full Meta Ads Library."
    )


class UpstreamAccessContext(BaseModel):
    """Fail-closed authorization and budget gate for Gateway calls."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    authorized: bool = False
    remaining_customer_budget: int = Field(default=0, ge=0)
    provider_quota_available: bool = False
    max_upstream_pages: int = Field(default=1, ge=1, le=3)
    actor_scope: str | None = None


class LocalFirstSearchRequest(BaseModel):
    """Orchestration request combining local query, execution mode, and access gate."""

    model_config = ConfigDict(extra="forbid")

    query: LocalSearchQuery
    execution_mode: SearchExecutionMode | None = None
    upstream_access: UpstreamAccessContext = Field(
        default_factory=UpstreamAccessContext
    )
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=255)


class LocalFirstSearchResponse(BaseModel):
    """Unified local-first search response distinguishing local vs upstream origin."""

    model_config = ConfigDict(frozen=True)

    items: list[LocalSearchAd]
    returned_count: int = Field(ge=0)
    has_more: bool
    next_cursor: Cursor | None = None
    search_mode: SearchExecutionMode
    data_source: DataSource
    freshness_status: FreshnessStatus
    coverage_status: CoverageStatus
    last_observed_at: datetime | None = None
    upstream_attempted: bool
    upstream_status: str
    partial_result: bool
    query_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    oldest_observed_at: datetime | None = None
    latest_source_updated_at: datetime | None = None
    freshness: FreshnessAssessment
    coverage: CoverageAssessment
    gateway_requests_made: int = Field(default=0, ge=0)
    meta_official_requests_made: int = Field(default=0, ge=0)
    crawl_ads_requests_made: int = Field(default=0, ge=0)
    gateway_cache_state: CacheState | None = None
    upstream_scope_note: str | None = None
    pagination_consistency_note: str = (
        "Keyset pagination reflects committed database snapshots at read time; "
        "concurrent ingestion may shift boundary items."
    )


class AdDetailEnrichmentRequest(BaseModel):
    """Explicit single-ad on-demand enrichment request via Gateway Details/Page."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: str = Field(default="meta", min_length=1, max_length=32)
    library_id: str = Field(min_length=1, max_length=255)
    source: Literal["auto", "details", "page"] = "auto"
    cache_only: bool = False


class AdDetailEnrichmentResponse(BaseModel):
    """Result of bounded single-ad enrichment returning updated stored data."""

    model_config = ConfigDict(frozen=True)

    ad: LocalSearchAd
    enrichment_attempted: bool
    enrichment_status: str
    gateway_requests_made: int = Field(default=0, ge=0)
    crawl_ads_requests_made: int = Field(default=0, ge=0)
    message: str
