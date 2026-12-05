"""PostgreSQL local-first advertisement search queries (flush/read-only)."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from typing import cast as typing_cast
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Integer,
    Numeric,
    Select,
    and_,
    case,
    cast,
    exists,
    func,
    literal,
    nullslast,
    or_,
    select,
    text,
    tuple_,
    union,
)
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql import ColumnElement

from backend.app.models import (
    SCORING_ALGORITHM_VERSION,
    SCORING_CONFIG_VERSION,
    Advertisement,
    AdvertisementObservation,
    AdvertisementScore,
    AdvertisementSource,
    Creative,
    CreativeGroup,
    CreativeGroupMember,
    Domain,
    Fanpage,
)
from backend.app.models.domain import advertisement_domains
from backend.app.models.duplicate import DUPLICATE_ALGORITHM_VERSION
from backend.app.repositories.ad_analytics import analytics_payload_expression
from backend.app.repositories.discovery_scores import (
    DiscoveryScoreRequirements,
    discovery_score_predicate,
)
from backend.app.repositories.estimation_search import join_metric_estimates
from backend.app.repositories.source_policy import (
    advertisement_source_policy_predicate,
    observation_within_retention,
    valid_source_row_predicate,
)
from backend.app.schemas.ads import MESSAGE_DESTINATION_APPS
from backend.app.schemas.metrics import MetricComparisonContext, metric_fingerprint
from backend.app.utils.domain_normalization import (
    normalize_domain_search_fragment,
    parse_domain_or_url_input,
)
from backend.app.utils.text_normalization import (
    dress_query_phrases,
    normalize_search_text,
    product_noun_queries,
    product_query_variants,
)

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
LocalSearchMode = Literal["keyword", "product", "exact"]


@dataclass(frozen=True)
class LocalAdCursorKey:
    """Typed keyset cursor boundary matching SQL sort order."""

    is_primary_null: bool
    last_seen_at: datetime
    id: UUID
    primary_int: int | None = None
    primary_date: date | None = None
    primary_datetime: datetime | None = None


@dataclass(frozen=True)
class LocalAdSearchCriteria:
    """Validated query, filters, provenance gate, and keyset cursor for PostgreSQL."""

    permitted_providers: frozenset[str]
    evaluated_at: datetime
    running_days_freshness_seconds: int = 86_400
    keyword: str | None = None
    normalized_keyword: str = ""
    exact_match: bool = False
    search_mode: LocalSearchMode = "keyword"
    provider_allowed_countries: Mapping[str, frozenset[str] | None] = field(
        default_factory=dict
    )
    country_code: str | None = None
    language: str | None = None
    platform: str | None = None
    publisher_platforms: tuple[str, ...] = ()
    publisher_platform_match_all: bool = False
    media_type: Literal["all", "image", "video"] = "all"
    statuses: frozenset[str] | None = None
    page_id: str | None = None
    fanpage_name: str | None = None
    verified_domain: str | None = None
    domain: str | None = None
    domain_match_mode: Literal["exact", "fuzzy"] = "exact"
    verified_domains_any: tuple[str, ...] = ()
    category: str | None = None
    include_advertisement_ids: tuple[UUID, ...] = ()
    include_platform_library_pairs: tuple[tuple[str, str], ...] = ()
    exclude_advertisement_ids: tuple[UUID, ...] = ()
    start_date_from: date | None = None
    start_date_to: date | None = None
    end_date_from: date | None = None
    end_date_to: date | None = None
    min_running_days: int | None = None
    max_running_days: int | None = None
    duplicate_count_min: int | None = None
    duplicate_count_max: int | None = None
    similar_creative_count_min: int | None = None
    similar_creative_count_max: int | None = None
    creative_group_id: UUID | None = None
    duplicate_algorithm_version: str = DUPLICATE_ALGORITHM_VERSION
    burst_index_min: float | None = None
    burst_index_max: float | None = None
    scaling_score_min: float | None = None
    scaling_score_max: float | None = None
    ready_to_scale_only: bool | None = None
    weekly_breakout_only: bool | None = None
    scoring_algorithm_version: str = SCORING_ALGORITHM_VERSION
    scoring_config_version: str = SCORING_CONFIG_VERSION
    estimation_context: MetricComparisonContext | None = None
    analytics_benchmark_fingerprint: str = metric_fingerprint([])
    estimated_spend_min: Decimal | None = None
    estimated_spend_max: Decimal | None = None
    estimated_reach_min: Decimal | None = None
    estimated_reach_max: Decimal | None = None
    sort_by: LocalSortField = "last_seen_at"
    sort_direction: LocalSortDirection = "desc"
    page_size: int = 20
    cursor_key: LocalAdCursorKey | None = None
    query_timeout_ms: int | None = None
    discovery_score_requirements: DiscoveryScoreRequirements | None = None
    require_verified_start_date: bool = False


@dataclass(frozen=True)
class LocalAdCreativeRow:
    source_provider: str
    media_type: str
    media_url: str | None
    media_url_kind: str
    thumbnail_url: str | None


@dataclass(frozen=True)
class LocalAdSourceRow:
    provider: str
    permission_status: str
    retention_policy: str
    retention_expires_at: datetime | None
    last_seen_at: datetime


@dataclass(frozen=True)
class LocalAdObservationSummary:
    observed_at: datetime
    source_updated_at: datetime | None
    observed_scope: str | None
    message_destination_app: str | None = None
    messaging_destinations: tuple[str, ...] = ()
    ad_transparency: dict[str, Any] = field(default_factory=dict)
    details_checked_at: str | None = None


@dataclass(frozen=True)
class LocalAdSearchRow:
    id: UUID
    platform: str
    library_id: str
    page_id: str | None
    page_name: str | None
    page_url: str | None
    title: str | None
    body: str | None
    description: str | None
    cta: str | None
    landing_url: str | None
    status: str
    start_date: date | None
    end_date: date | None
    publisher_platforms: tuple[str, ...]
    country_code: str | None
    language: str | None
    category: str | None
    impressions_min: int | None
    impressions_max: int | None
    first_seen_at: datetime
    last_seen_at: datetime
    running_days: int | None
    running_days_basis: Literal["start_to_end", "start_to_utc_today"] | None
    running_days_cutoff: date | None
    relevance_bp: int | None
    creatives: tuple[LocalAdCreativeRow, ...] = ()
    verified_domains: tuple[str, ...] = ()
    sources: tuple[LocalAdSourceRow, ...] = ()
    latest_observation: LocalAdObservationSummary | None = None
    creative_group_id: UUID | None = None
    duplicate_count: int | None = None
    similar_creative_count: int | None = None
    duplicate_classification: str | None = None
    burst_index: float | None = None
    scaling_score: float | None = None
    scoring_status: str | None = None
    scoring_algorithm_version: str | None = None
    scoring_config_version: str | None = None
    ready_to_scale_eligible: bool = False
    weekly_breakout_eligible: bool = False
    estimated_spend_min: Decimal | None = None
    estimated_spend_max: Decimal | None = None
    estimated_reach_min: Decimal | None = None
    estimated_reach_max: Decimal | None = None
    metric_estimates: dict[str, Any] = field(default_factory=dict)
    analytics_payload: dict[str, Any] | None = None
    score_eligibility_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class _DuplicateSummary:
    creative_group_id: UUID | None
    duplicate_count: int | None
    similar_creative_count: int | None
    duplicate_classification: str | None


@dataclass(frozen=True)
class _ScoreSummary:
    burst_index: float | None
    scaling_score: float | None
    scoring_status: str | None
    scoring_algorithm_version: str | None
    scoring_config_version: str | None
    ready_to_scale_eligible: bool
    weekly_breakout_eligible: bool
    eligibility_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class LocalAdSearchPage:
    rows: tuple[LocalAdSearchRow, ...]
    has_more: bool


class AdSearchRepository:
    """Indexed, provenance-enforced PostgreSQL search over stored advertisements."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def search(self, criteria: LocalAdSearchCriteria) -> LocalAdSearchPage:
        """Execute bounded keyset search with source policy enforcement and hydration."""

        if not criteria.permitted_providers:
            return LocalAdSearchPage(rows=(), has_more=False)
        if criteria.page_size < 1:
            raise ValueError("page_size must be at least 1.")

        if criteria.query_timeout_ms is not None:
            if criteria.query_timeout_ms < 1:
                raise ValueError("query_timeout_ms must be positive.")
            await self.session.execute(
                text("SELECT set_config('statement_timeout', :ms, true)"),
                {"ms": str(criteria.query_timeout_ms)},
            )

        statement = self._build_search_statement(criteria)
        raw_rows = (await self.session.execute(statement)).all()
        has_more = len(raw_rows) > criteria.page_size
        page_rows = raw_rows[: criteria.page_size]
        if not page_rows:
            return LocalAdSearchPage(rows=(), has_more=False)

        items = await self._hydrate_page_rows(page_rows, criteria=criteria)
        return LocalAdSearchPage(rows=items, has_more=has_more)

    async def fetch_rows_by_ordered_ids(
        self,
        ordered_ids: Sequence[UUID],
        *,
        criteria: LocalAdSearchCriteria,
    ) -> tuple[LocalAdSearchRow, ...]:
        """Hydrate full LocalAdSearchRow contracts for pre-selected IDs in exact order."""
        if not ordered_ids:
            return ()
        scoped_criteria = replace(
            criteria,
            include_advertisement_ids=tuple(ordered_ids),
            exclude_advertisement_ids=(),
            cursor_key=None,
            page_size=len(ordered_ids),
        )
        page = await self.search(scoped_criteria)
        by_id = {row.id: row for row in page.rows}
        return tuple(by_id[ad_id] for ad_id in ordered_ids if ad_id in by_id)

    async def _hydrate_page_rows(
        self,
        page_rows: Sequence[Any],
        *,
        criteria: LocalAdSearchCriteria,
    ) -> tuple[LocalAdSearchRow, ...]:
        ad_ids = [row.id for row in page_rows]
        sources_by_ad = await self._load_sources(ad_ids)
        observations_by_ad = await self._load_latest_observations(ad_ids, criteria)
        dup_by_ad = await self._resolve_page_duplicate_summaries(
            page_rows, criteria=criteria
        )

        return tuple(
            self._to_search_row(
                row,
                creatives=tuple(LocalAdCreativeRow(**item) for item in (row.creatives or ())),
                verified_domains=tuple(row.verified_domains or ()),
                sources=sources_by_ad.get(row.id, ()),
                latest_observation=observations_by_ad.get(row.id),
                duplicate_summary=dup_by_ad.get(row.id),
                score_summary=self._extract_score_summary(row),
            )
            for row in page_rows
        )

    def build_discovery_filter_context(
        self, criteria: LocalAdSearchCriteria
    ) -> tuple[Any, list[Any], Any, Any, Any]:
        """Build shared base joins & predicates for policy-enforced feed selection."""
        running_days_expr, _, _ = _running_days_expressions(
            evaluated_at=criteria.evaluated_at,
            freshness_seconds=criteria.running_days_freshness_seconds,
        )
        statement = (
            select(Advertisement.id)
            .select_from(Advertisement)
            .outerjoin(
                Fanpage,
                and_(
                    Advertisement.platform == Fanpage.platform,
                    Advertisement.page_id == Fanpage.page_id,
                ),
            )
        )
        self_cgm: Any = None
        duplicate_count_expr: Any = None
        similar_creative_count_expr: Any = None
        if _needs_duplicate_query_join(criteria):
            self_cgm = aliased(CreativeGroupMember)
            cg = aliased(CreativeGroup)
            duplicate_count_expr, similar_creative_count_expr = (
                _duplicate_metric_expressions(criteria=criteria, self_cgm=self_cgm)
            )
            statement = statement.outerjoin(
                self_cgm,
                and_(
                    self_cgm.advertisement_id == Advertisement.id,
                    self_cgm.algorithm_version == criteria.duplicate_algorithm_version,
                ),
            ).outerjoin(cg, cg.id == self_cgm.group_id)

        score_alias = aliased(AdvertisementScore)
        score_valid_pred = _score_validity_predicate(
            score_alias=score_alias, criteria=criteria
        )
        statement = statement.outerjoin(
            score_alias,
            and_(
                score_alias.advertisement_id == Advertisement.id,
                score_alias.algorithm_version == criteria.scoring_algorithm_version,
                score_alias.config_version == criteria.scoring_config_version,
            ),
        )

        predicates: list[Any] = [self._source_policy_predicate(criteria)]
        if criteria.require_verified_start_date:
            verified_snapshot = aliased(AdvertisementObservation)
            snapshot_source = aliased(AdvertisementSource)
            snapshot_policy = advertisement_source_policy_predicate(
                permitted_providers=criteria.permitted_providers,
                evaluated_at=criteria.evaluated_at,
                provider_allowed_countries=criteria.provider_allowed_countries,
                ad_model=Advertisement,
            )
            predicates.append(
                exists(
                    select(1)
                    .select_from(verified_snapshot)
                    .join(
                        snapshot_source,
                        and_(
                            snapshot_source.advertisement_id == verified_snapshot.advertisement_id,
                            snapshot_source.provider == verified_snapshot.provider,
                        ),
                    )
                    .where(
                        verified_snapshot.advertisement_id == Advertisement.id,
                        verified_snapshot.is_verified_observation.is_(True),
                        verified_snapshot.start_date == Advertisement.start_date,
                        verified_snapshot.start_date.is_not(None),
                        verified_snapshot.observed_at <= criteria.evaluated_at,
                        snapshot_policy,
                    )
                    .correlate(Advertisement)
                )
            )

        if criteria.estimated_spend_min is not None or criteria.estimated_spend_max is not None or criteria.estimated_reach_min is not None or criteria.estimated_reach_max is not None:
            analytics_payload = analytics_payload_expression(
                context=criteria.estimation_context,
                evaluated_at=criteria.evaluated_at,
                benchmark_fingerprint=criteria.analytics_benchmark_fingerprint,
                permitted_providers=criteria.permitted_providers,
                provider_allowed_countries=criteria.provider_allowed_countries,
            )
            statement, estimation_expressions = join_metric_estimates(
                statement,
                context=criteria.estimation_context,
                permitted_providers=criteria.permitted_providers,
                provider_allowed_countries=criteria.provider_allowed_countries,
                evaluated_at=criteria.evaluated_at,
                analytics_payload=analytics_payload,
            )
            for metric in ("estimated_spend", "estimated_reach"):
                lower = getattr(criteria, f"{metric}_min")
                upper = getattr(criteria, f"{metric}_max")
                if lower is not None:
                    predicates.append(estimation_expressions[metric] >= lower)
                if upper is not None:
                    predicates.append(estimation_expressions[metric] <= upper)

        predicates.extend(
            _filter_predicates(
                criteria,
                running_days_expr=running_days_expr,
                self_cgm=self_cgm,
                duplicate_count_expr=duplicate_count_expr,
                similar_creative_count_expr=similar_creative_count_expr,
                score_alias=score_alias,
                score_valid_pred=score_valid_pred,
            )
        )
        return statement, predicates, score_alias, score_valid_pred, self_cgm

    def _build_search_statement(self, criteria: LocalAdSearchCriteria) -> Select[Any]:
        running_days_expr, running_basis_expr, running_cutoff_expr = (
            _running_days_expressions(
                evaluated_at=criteria.evaluated_at,
                freshness_seconds=criteria.running_days_freshness_seconds,
            )
        )
        relevance_expr = _relevance_bp_expression(criteria)
        needs_dup_join = _needs_duplicate_query_join(criteria)

        # Always include duplicate columns to avoid separate hydration query.
        self_cgm = aliased(CreativeGroupMember)
        cg = aliased(CreativeGroup)
        duplicate_count_expr, similar_creative_count_expr = (
            _duplicate_metric_expressions(criteria=criteria, self_cgm=self_cgm)
        )

        # Keep one row per advertisement. The page projection also supplies the
        # ordered creative records and verified domains without a second network trip.
        creative_record = func.jsonb_build_object(
            "source_provider", Creative.source_provider, "media_type", Creative.media_type,
            "media_url", Creative.media_url, "media_url_kind", Creative.media_url_kind,
            "thumbnail_url", Creative.thumbnail_url,
        )
        creatives = select(func.jsonb_agg(aggregate_order_by(creative_record, Creative.id))).where(
            Creative.advertisement_id == Advertisement.id,
        ).correlate(Advertisement).scalar_subquery()
        verified_domains = select(func.array_agg(aggregate_order_by(Domain.hostname, Domain.hostname))).select_from(
            advertisement_domains.join(Domain, Domain.id == advertisement_domains.c.domain_id)
        ).where(advertisement_domains.c.advertisement_id == Advertisement.id,
                Domain.verification_status == "verified").correlate(Advertisement).scalar_subquery()

        columns: list[Any] = [
            cast(creatives, JSONB).label("creatives"),
            verified_domains.label("verified_domains"),
            Advertisement.id,
            Advertisement.platform,
            Advertisement.library_id,
            Advertisement.page_id,
            Fanpage.page_name,
            Fanpage.page_url,
            Advertisement.title,
            Advertisement.body,
            Advertisement.description,
            Advertisement.cta,
            Advertisement.landing_url,
            Advertisement.status,
            Advertisement.start_date,
            Advertisement.end_date,
            Advertisement.publisher_platforms,
            Advertisement.country_code,
            Advertisement.language,
            Advertisement.category,
            Advertisement.impressions_min,
            Advertisement.impressions_max,
            Advertisement.first_seen_at,
            Advertisement.last_seen_at,
            Advertisement.duplicate_evidence_status,
            running_days_expr.label("running_days"),
            running_basis_expr.label("running_days_basis"),
            running_cutoff_expr.label("running_days_cutoff"),
            relevance_expr.label("relevance_bp"),
            self_cgm.group_id.label("raw_creative_group_id"),
            cg.classification.label("raw_duplicate_classification"),
            duplicate_count_expr.label("duplicate_count"),
            similar_creative_count_expr.label("similar_creative_count"),
        ]

        statement = (
            select(*columns)
            .select_from(Advertisement)
            .outerjoin(
                Fanpage,
                and_(
                    Advertisement.platform == Fanpage.platform,
                    Advertisement.page_id == Fanpage.page_id,
                ),
            )
            .outerjoin(
                self_cgm,
                and_(
                    self_cgm.advertisement_id == Advertisement.id,
                    self_cgm.algorithm_version
                    == criteria.duplicate_algorithm_version,
                ),
            )
            .outerjoin(cg, cg.id == self_cgm.group_id)
        )

        # Additional filter conditions for duplicate join only when needed.
        if needs_dup_join:
            # The join is already added above; no extra action needed.
            pass

        score_alias = aliased(AdvertisementScore)
        score_valid_pred = _score_validity_predicate(
            score_alias=score_alias, criteria=criteria
        )
        null_score = cast(literal(None), Numeric(7, 4))
        burst_index_expr = case(
            (score_valid_pred, score_alias.burst_index),
            else_=null_score,
        )
        scaling_score_expr = case(
            (score_valid_pred, score_alias.scaling_score),
            else_=null_score,
        )
        statement = statement.add_columns(
            burst_index_expr.label("valid_burst_index"),
            scaling_score_expr.label("valid_scaling_score"),
            score_alias.scoring_status.label("raw_scoring_status"),
            score_alias.eligibility_reasons.label("raw_score_eligibility_reasons"),
            score_alias.algorithm_version.label("raw_scoring_algorithm_version"),
            score_alias.config_version.label("raw_scoring_config_version"),
            case(
                (
                    and_(score_valid_pred, score_alias.ready_to_scale_eligible.is_(True)),
                    literal(True),
                ),
                else_=literal(False),
            ).label("valid_ready_to_scale_eligible"),
            case(
                (
                    and_(score_valid_pred, score_alias.weekly_breakout_eligible.is_(True)),
                    literal(True),
                ),
                else_=literal(False),
            ).label("valid_weekly_breakout_eligible"),
            case((score_valid_pred, literal(True)), else_=literal(False)).label(
                "score_is_valid_active"
            ),
        ).outerjoin(
            score_alias,
            and_(
                score_alias.advertisement_id == Advertisement.id,
                score_alias.algorithm_version == criteria.scoring_algorithm_version,
                score_alias.config_version == criteria.scoring_config_version,
            ),
        )

        analytics_payload = analytics_payload_expression(
            context=criteria.estimation_context, evaluated_at=criteria.evaluated_at,
            benchmark_fingerprint=criteria.analytics_benchmark_fingerprint,
            permitted_providers=criteria.permitted_providers,
            provider_allowed_countries=criteria.provider_allowed_countries,
        )
        statement, estimation_expressions = join_metric_estimates(
            statement, context=criteria.estimation_context,
            permitted_providers=criteria.permitted_providers,
            provider_allowed_countries=criteria.provider_allowed_countries, evaluated_at=criteria.evaluated_at,
            analytics_payload=analytics_payload,
        )
        statement = statement.add_columns(analytics_payload.label("analytics_payload"))
        predicates: list[Any] = [self._source_policy_predicate(criteria)]
        if criteria.require_verified_start_date:
            verified_snapshot = aliased(AdvertisementObservation)
            snapshot_source = aliased(AdvertisementSource)
            snapshot_policy = advertisement_source_policy_predicate(
                permitted_providers=criteria.permitted_providers,
                evaluated_at=criteria.evaluated_at,
                provider_allowed_countries=criteria.provider_allowed_countries,
                ad_model=Advertisement,
            )
            predicates.append(exists(select(1).select_from(verified_snapshot).join(
                snapshot_source, and_(snapshot_source.advertisement_id == verified_snapshot.advertisement_id,
                    snapshot_source.provider == verified_snapshot.provider)).where(
                        verified_snapshot.advertisement_id == Advertisement.id,
                        verified_snapshot.is_verified_observation.is_(True),
                        verified_snapshot.start_date == Advertisement.start_date,
                        verified_snapshot.start_date.is_not(None),
                        verified_snapshot.observed_at <= criteria.evaluated_at,
                        snapshot_policy,
                    ).correlate(Advertisement)))
        for metric in ("estimated_spend", "estimated_reach"):
            lower, upper = getattr(criteria, f"{metric}_min"), getattr(criteria, f"{metric}_max")
            if lower is not None:
                predicates.append(estimation_expressions[metric] >= lower)
            if upper is not None:
                predicates.append(estimation_expressions[metric] <= upper)

        candidate_cte = _build_candidate_ids_cte(criteria)
        if candidate_cte is not None:
            statement = statement.join(
                candidate_cte, candidate_cte.c.ad_id == Advertisement.id
            )
            if criteria.exact_match:
                exact_pred = _exact_phrase_predicate(criteria)
                if exact_pred is not None:
                    predicates.append(exact_pred)

        predicates.extend(
            _filter_predicates(
                criteria,
                running_days_expr=running_days_expr,
                self_cgm=self_cgm,
                duplicate_count_expr=duplicate_count_expr,
                similar_creative_count_expr=similar_creative_count_expr,
                score_alias=score_alias,
                score_valid_pred=score_valid_pred,
            )
        )

        primary_expr = _primary_sort_expression(
            criteria.sort_by,
            running_days_expr=running_days_expr,
            relevance_expr=relevance_expr,
            duplicate_count_expr=duplicate_count_expr,
            similar_creative_count_expr=similar_creative_count_expr,
            burst_index_expr=burst_index_expr,
            scaling_score_expr=scaling_score_expr,
            estimated_spend_expr=estimation_expressions["estimated_spend"],
            estimated_reach_expr=estimation_expressions["estimated_reach"],
        )
        if criteria.cursor_key is not None:
            predicates.append(
                _keyset_cursor_predicate(
                    criteria=criteria,
                    primary_expr=primary_expr,
                    cursor=criteria.cursor_key,
                )
            )

        statement = statement.where(*predicates)
        order_clauses = _order_by_clauses(
            sort_by=criteria.sort_by,
            sort_direction=criteria.sort_direction,
            primary_expr=primary_expr,
        )
        return typing_cast(
            Select[Any],
            statement.order_by(*order_clauses).limit(criteria.page_size + 1),
        )

    @staticmethod
    def _source_policy_predicate(criteria: LocalAdSearchCriteria) -> Any:
        return advertisement_source_policy_predicate(
            permitted_providers=criteria.permitted_providers,
            evaluated_at=criteria.evaluated_at,
            provider_allowed_countries=criteria.provider_allowed_countries,
        )

    async def _load_sources(
        self, ad_ids: Sequence[UUID]
    ) -> dict[UUID, tuple[LocalAdSourceRow, ...]]:
        statement = (
            select(
                AdvertisementSource.advertisement_id,
                AdvertisementSource.provider,
                AdvertisementSource.permission_status,
                AdvertisementSource.retention_policy,
                AdvertisementSource.retention_expires_at,
                AdvertisementSource.last_seen_at,
            )
            .where(AdvertisementSource.advertisement_id.in_(ad_ids))
            .order_by(
                AdvertisementSource.advertisement_id, AdvertisementSource.provider
            )
        )
        grouped: dict[UUID, list[LocalAdSourceRow]] = defaultdict(list)
        for row in (await self.session.execute(statement)).all():
            grouped[row.advertisement_id].append(
                LocalAdSourceRow(
                    provider=row.provider,
                    permission_status=row.permission_status,
                    retention_policy=row.retention_policy,
                    retention_expires_at=row.retention_expires_at,
                    last_seen_at=row.last_seen_at,
                )
            )
        return {ad_id: tuple(items) for ad_id, items in grouped.items()}

    async def _load_latest_observations(
        self, ad_ids: Sequence[UUID], criteria: LocalAdSearchCriteria
    ) -> dict[UUID, LocalAdObservationSummary]:
        """Single query to load latest observations and detail transparency."""
        is_detail = AdvertisementObservation.source_metadata["details_checked_at"].as_string().is_not(None)
        obs = AdvertisementObservation
        observations = select(
            obs.advertisement_id, obs.observed_at, obs.id, obs.source_updated_at,
            obs.source_metadata, obs.impressions_min, obs.impressions_max, obs.provider, is_detail.label("is_detail"),
        ).join(Advertisement, Advertisement.id == obs.advertisement_id).join(
            AdvertisementSource, and_(AdvertisementSource.advertisement_id == obs.advertisement_id,
                                      AdvertisementSource.provider == obs.provider),
        ).where(obs.advertisement_id.in_(ad_ids), observation_within_retention(criteria.evaluated_at), valid_source_row_predicate(
            permitted_providers=criteria.permitted_providers, evaluated_at=criteria.evaluated_at,
            provider_allowed_countries=criteria.provider_allowed_countries,
        )).cte("page_observations")
        o = observations.c
        latest = select(observations).ext(distinct_on(o.advertisement_id)).order_by(
            o.advertisement_id, o.observed_at.desc(), o.id.desc(),
        ).subquery()
        # Select the newest supplied value per field. An absent field on a later
        # search or a partial details response cannot erase previously observed facts.
        facts = o.source_metadata["ad_transparency"]
        empty_object = cast(literal("{}"), JSONB)
        impression_fact = case((or_(o.impressions_min.is_not(None), o.impressions_max.is_not(None)),
            func.jsonb_build_object("impressions", func.jsonb_build_object("lower", o.impressions_min, "upper", o.impressions_max))),
            else_=empty_object)
        entries = func.jsonb_each(func.coalesce(facts, empty_object).op("||")(impression_fact)).table_valued("key", "value").alias("fact")
        chosen = select(
            o.advertisement_id, entries.c.key, entries.c.value,
            func.coalesce(facts["field_sources"].op("->")(entries.c.key), func.to_jsonb(o.provider)).label("owner"),
            func.jsonb_build_object("observed_at", o.observed_at).op("||")(func.coalesce(
                facts["field_provenance"].op("->")(entries.c.key), empty_object)).label("provenance"),
        ).select_from(observations.join(entries, literal(True))).ext(
            distinct_on(o.advertisement_id, entries.c.key)
        ).order_by(o.advertisement_id, entries.c.key, (o.provider == "meta_official").desc(),
                   o.is_detail.desc(), o.observed_at.desc(), o.id.desc()).subquery()
        by_ad = select(
            chosen.c.advertisement_id,
            func.jsonb_object_agg(chosen.c.key, chosen.c.value).label("facts"),
            func.jsonb_object_agg(chosen.c.key, chosen.c.owner).filter(chosen.c.owner.is_not(None)).label("owners"),
            func.jsonb_object_agg(chosen.c.key, chosen.c.provenance).filter(chosen.c.provenance.is_not(None)).label("provenance"),
        ).group_by(chosen.c.advertisement_id).subquery()
        checked = select(
            o.advertisement_id, func.max(o.source_metadata["details_checked_at"].as_string()).label("checked_at")
        ).where(o.is_detail).group_by(o.advertisement_id).subquery()
        # A spend range and its currency must come from a single observation.
        spend = select(o.advertisement_id, facts.label("spend_facts"), o.provider.label("spend_owner"), o.observed_at.label("spend_observed_at")).where(
            or_(*(facts[k].as_string().is_not(None) for k in ("spend", "spend_min", "spend_max", "spend_text")))
        ).ext(distinct_on(o.advertisement_id)).order_by(o.advertisement_id, (o.provider == "meta_official").desc(),
                                                      o.is_detail.desc(), o.observed_at.desc(), o.id.desc()).subquery()
        statement = select(latest, spend.c.spend_facts, spend.c.spend_owner, spend.c.spend_observed_at, by_ad.c.facts, by_ad.c.owners, by_ad.c.provenance, checked.c.checked_at).outerjoin(
            by_ad, by_ad.c.advertisement_id == latest.c.advertisement_id
        ).outerjoin(checked, checked.c.advertisement_id == latest.c.advertisement_id).outerjoin(
            spend, spend.c.advertisement_id == latest.c.advertisement_id
        )
        result: dict[UUID, LocalAdObservationSummary] = {}
        for row in (await self.session.execute(statement)).all():
            stored = dict(row.facts or {})
            if row.owners:
                stored["field_sources"] = row.owners
            if row.provenance:
                stored["field_provenance"] = row.provenance

            if row.spend_facts:
                owners = stored.setdefault("field_sources", {})
                provenance = stored.setdefault("field_provenance", {})
                for key in ("spend", "spend_min", "spend_max", "spend_text", "currency"):
                    stored.pop(key, None)
                    owners.pop(key, None)
                    provenance.pop(key, None)
                    if row.spend_facts.get(key) is not None:
                        stored[key] = row.spend_facts[key]
                        owners[key] = row.spend_facts.get("field_sources", {}).get(key, row.spend_owner)
                        provenance[key] = {"observed_at": row.spend_observed_at.isoformat(),
                                           **row.spend_facts.get("field_provenance", {}).get(key, {})}

            observed_scope: str | None = None
            dest_app: str | None = None
            messaging_destinations: tuple[str, ...] = ()
            if isinstance(row.source_metadata, dict):
                raw_scope = row.source_metadata.get("observed_scope")
                if isinstance(raw_scope, str):
                    observed_scope = raw_scope
                raw_dest = row.source_metadata.get("message_destination_app")
                if isinstance(raw_dest, str) and raw_dest in MESSAGE_DESTINATION_APPS:
                    dest_app = raw_dest
                raw_messaging = row.source_metadata.get("messaging_destinations")
                if isinstance(raw_messaging, list):
                    valid_destinations = [
                        d.strip().casefold()
                        for d in raw_messaging
                        if isinstance(d, str) and d.strip().casefold() in MESSAGE_DESTINATION_APPS
                    ]
                    if valid_destinations:
                        messaging_destinations = tuple(sorted(set(valid_destinations)))

            result[row.advertisement_id] = LocalAdObservationSummary(
                observed_at=row.observed_at,
                source_updated_at=row.source_updated_at,
                observed_scope=observed_scope,
                message_destination_app=dest_app,
                messaging_destinations=messaging_destinations,
                ad_transparency=stored,
                details_checked_at=row.checked_at,
            )
        return result

    async def _resolve_page_duplicate_summaries(
        self,
        page_rows: Sequence[Any],
        *,
        criteria: LocalAdSearchCriteria,
    ) -> dict[UUID, _DuplicateSummary]:
        """Duplicate summary columns are now included in the main search query."""
        summaries: dict[UUID, _DuplicateSummary] = {}
        for row in page_rows:
            dup_count = (
                int(row.duplicate_count)
                if row.duplicate_count is not None
                else None
            )
            sim_count = (
                int(row.similar_creative_count)
                if row.similar_creative_count is not None
                else None
            )
            has_cluster = dup_count is not None and dup_count >= 1
            summaries[row.id] = _DuplicateSummary(
                creative_group_id=(
                    row.raw_creative_group_id if has_cluster else None
                ),
                duplicate_count=dup_count,
                similar_creative_count=sim_count,
                duplicate_classification=(
                    row.raw_duplicate_classification if has_cluster else None
                ),
            )
        return summaries

    @staticmethod
    def _extract_score_summary(row: Any) -> _ScoreSummary:
        valid = bool(getattr(row, "score_is_valid_active", False))
        raw_reasons = getattr(row, "raw_score_eligibility_reasons", None)
        reasons: tuple[str, ...] = (
            tuple(str(item) for item in raw_reasons if isinstance(item, str))
            if isinstance(raw_reasons, (list, tuple))
            else ()
        )
        return _ScoreSummary(
            burst_index=(
                float(row.valid_burst_index)
                if valid and row.valid_burst_index is not None
                else None
            ),
            scaling_score=(
                float(row.valid_scaling_score)
                if valid and row.valid_scaling_score is not None
                else None
            ),
            scoring_status=(
                row.raw_scoring_status if valid and row.raw_scoring_status else None
            ),
            scoring_algorithm_version=(
                row.raw_scoring_algorithm_version if valid else None
            ),
            scoring_config_version=(
                row.raw_scoring_config_version if valid else None
            ),
            ready_to_scale_eligible=bool(valid and row.valid_ready_to_scale_eligible),
            weekly_breakout_eligible=bool(
                valid and row.valid_weekly_breakout_eligible
            ),
            eligibility_reasons=reasons,
        )

    @staticmethod
    def _to_search_row(
        row: Any,
        *,
        creatives: tuple[LocalAdCreativeRow, ...],
        verified_domains: tuple[str, ...],
        sources: tuple[LocalAdSourceRow, ...],
        latest_observation: LocalAdObservationSummary | None,
        duplicate_summary: _DuplicateSummary | None = None,
        score_summary: _ScoreSummary | None = None,
    ) -> LocalAdSearchRow:
        platforms_raw = row.publisher_platforms or []
        return LocalAdSearchRow(
            analytics_payload=row.analytics_payload,
            estimated_spend_min=row.estimated_spend_min,
            estimated_spend_max=row.estimated_spend_max,
            estimated_reach_min=row.estimated_reach_min,
            estimated_reach_max=row.estimated_reach_max,
            metric_estimates={name: payload for name, payload in (
                ("spend", row.estimated_spend_payload), ("reach", row.estimated_reach_payload),
            ) if payload is not None},
            id=row.id,
            platform=row.platform,
            library_id=row.library_id,
            page_id=row.page_id,
            page_name=row.page_name,
            page_url=row.page_url,
            title=row.title,
            body=row.body,
            description=row.description,
            cta=row.cta,
            landing_url=row.landing_url,
            status=row.status,
            start_date=row.start_date,
            end_date=row.end_date,
            publisher_platforms=tuple(str(item) for item in platforms_raw),
            country_code=row.country_code,
            language=row.language,
            category=row.category,
            impressions_min=row.impressions_min,
            impressions_max=row.impressions_max,
            first_seen_at=_ensure_utc(row.first_seen_at),
            last_seen_at=_ensure_utc(row.last_seen_at),
            running_days=row.running_days,
            running_days_basis=row.running_days_basis,
            running_days_cutoff=row.running_days_cutoff,
            relevance_bp=row.relevance_bp,
            creatives=creatives,
            verified_domains=verified_domains,
            sources=sources,
            latest_observation=latest_observation,
            creative_group_id=(
                duplicate_summary.creative_group_id
                if duplicate_summary is not None
                else None
            ),
            duplicate_count=(
                duplicate_summary.duplicate_count
                if duplicate_summary is not None
                else None
            ),
            similar_creative_count=(
                duplicate_summary.similar_creative_count
                if duplicate_summary is not None
                else None
            ),
            duplicate_classification=(
                duplicate_summary.duplicate_classification
                if duplicate_summary is not None
                else None
            ),
            burst_index=(
                score_summary.burst_index if score_summary is not None else None
            ),
            scaling_score=(
                score_summary.scaling_score if score_summary is not None else None
            ),
            scoring_status=(
                score_summary.scoring_status if score_summary is not None else None
            ),
            scoring_algorithm_version=(
                score_summary.scoring_algorithm_version
                if score_summary is not None
                else None
            ),
            scoring_config_version=(
                score_summary.scoring_config_version
                if score_summary is not None
                else None
            ),
            ready_to_scale_eligible=(
                score_summary.ready_to_scale_eligible
                if score_summary is not None
                else False
            ),
            weekly_breakout_eligible=(
                score_summary.weekly_breakout_eligible
                if score_summary is not None
                else False
            ),
            score_eligibility_reasons=(
                score_summary.eligibility_reasons
                if score_summary is not None
                else ()
            ),
        )


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _fanpage_fts_vector() -> Any:
    return func.to_tsvector(
        text("'simple'::regconfig"),
        func.coalesce(Fanpage.page_name_normalized, ""),
    )


def _running_days_expressions(
    *, evaluated_at: datetime, freshness_seconds: int
) -> tuple[Any, Any, Any]:
    if evaluated_at.tzinfo is None or evaluated_at.utcoffset() is None:
        raise ValueError("Running-day evaluation timestamp must include a timezone.")
    if freshness_seconds < 1:
        raise ValueError("Running-day freshness threshold must be positive.")
    utc_today = evaluated_at.astimezone(UTC).date()
    active_verified = and_(
        Advertisement.start_date.is_not(None),
        Advertisement.status == "active",
        Advertisement.start_date <= utc_today,
        or_(Advertisement.end_date.is_(None), Advertisement.end_date >= Advertisement.start_date),
        Advertisement.last_seen_at <= evaluated_at,
        Advertisement.last_seen_at >= evaluated_at - timedelta(seconds=freshness_seconds),
    )
    inactive_verified = and_(
        Advertisement.start_date.is_not(None),
        Advertisement.end_date.is_not(None),
        Advertisement.status == "inactive",
        Advertisement.start_date <= utc_today,
        Advertisement.end_date >= Advertisement.start_date,
        Advertisement.end_date <= utc_today,
    )
    running_days = case(
        (
            active_verified,
            cast(literal(utc_today) - Advertisement.start_date, Integer) + 1,
        ),
        (
            inactive_verified,
            cast(Advertisement.end_date - Advertisement.start_date, Integer) + 1,
        ),
        else_=None,
    )
    running_basis = case(
        (active_verified, literal("start_to_utc_today")),
        (inactive_verified, literal("start_to_end")),
        else_=None,
    )
    running_cutoff = case(
        (active_verified, literal(utc_today)),
        (inactive_verified, Advertisement.end_date),
        else_=None,
    )
    return running_days, running_basis, running_cutoff


def _product_tsquery(keyword: str, *, exact: bool) -> Any:
    config = text("'simple'::regconfig")
    result: ColumnElement[Any] = func.plainto_tsquery(config, keyword)
    if exact:
        return result
    variants = product_query_variants(keyword)[1:]
    if product_noun_queries(keyword) and keyword != normalize_search_text(keyword):
        variants += product_query_variants(normalize_search_text(keyword))
    for variant in dict.fromkeys(variants):
        result = result.op("||")(func.plainto_tsquery(config, variant))
    return result


def _build_candidate_ids_cte(criteria: LocalAdSearchCriteria) -> Any:
    if not criteria.normalized_keyword and not (criteria.keyword or "").strip():
        return None

    branches: list[Select[Any]] = []
    norm_kw = criteria.normalized_keyword
    raw_trimmed = (criteria.keyword or "").strip()
    tokens = norm_kw.split() if norm_kw else []

    if norm_kw:
        tsq = func.plainto_tsquery(text("'simple'::regconfig"), norm_kw)
        branches.append(
            select(Advertisement.id.label("ad_id")).where(
                Advertisement.search_vector.op("@@")(_product_tsquery(norm_kw, exact=criteria.exact_match))
            )
        )
        branches.append(
            select(Advertisement.id.label("ad_id"))
            .select_from(Advertisement)
            .join(
                Fanpage,
                and_(
                    Advertisement.platform == Fanpage.platform,
                    Advertisement.page_id == Fanpage.page_id,
                ),
            )
            .where(_fanpage_fts_vector().op("@@")(tsq))
        )
        cta_vector = func.to_tsvector(
            text("'simple'::regconfig"),
            _sql_folded_text(func.coalesce(Advertisement.cta, "")),
        )
        branches.append(
            select(Advertisement.id.label("ad_id")).where(
                cta_vector.op("@@")(_product_tsquery(norm_kw, exact=criteria.exact_match))
            )
        )

        creative_variant_match = _creative_variant_match_predicate(criteria)
        if creative_variant_match is not None:
            branches.append(
                select(Advertisement.id.label("ad_id")).where(creative_variant_match)
            )

    if raw_trimmed and " " not in raw_trimmed and len(raw_trimmed) <= 255:
        branches.append(
            select(Advertisement.id.label("ad_id")).where(
                Advertisement.library_id == raw_trimmed
            )
        )
        branches.append(
            select(Advertisement.id.label("ad_id")).where(
                Advertisement.page_id == raw_trimmed
            )
        )

        domain_candidate = raw_trimmed.casefold().rstrip(".")
        if "." in domain_candidate and len(domain_candidate) <= 253:
            branches.append(
                select(advertisement_domains.c.advertisement_id.label("ad_id"))
                .select_from(
                    advertisement_domains.join(
                        Domain, Domain.id == advertisement_domains.c.domain_id
                    )
                )
                .where(
                    Domain.verification_status == "verified",
                    or_(
                        Domain.hostname == domain_candidate,
                        Domain.registrable_domain == domain_candidate,
                    ),
                )
            )

    if not criteria.exact_match and len(tokens) == 1 and len(tokens[0]) >= 3:
        token = tokens[0]
        escaped = _escape_like(token)
        branches.append(
            select(advertisement_domains.c.advertisement_id.label("ad_id"))
            .select_from(
                advertisement_domains.join(
                    Domain, Domain.id == advertisement_domains.c.domain_id
                )
            )
            .where(
                Domain.verification_status == "verified",
                Domain.registrable_domain.like(f"%{escaped}%", escape="\\"),
            )
        )
        if len(token) >= 4:
            branches.append(
                select(Advertisement.id.label("ad_id")).where(
                    Advertisement.title_normalized.is_not(None),
                    Advertisement.title_normalized.like(f"%{escaped}%", escape="\\"),
                )
            )
            branches.append(
                select(Advertisement.id.label("ad_id"))
                .select_from(Advertisement)
                .join(
                    Fanpage,
                    and_(
                        Advertisement.platform == Fanpage.platform,
                        Advertisement.page_id == Fanpage.page_id,
                    ),
                )
                .where(
                    Fanpage.page_name_normalized.is_not(None),
                    Fanpage.page_name_normalized.like(f"%{escaped}%", escape="\\"),
                )
            )

    if not branches:
        return None
    return union(*branches).cte("matched_ad_ids")



def _sql_folded_text(value: Any) -> Any:
    """Fold NFD combining marks and Vietnamese đ in JSON-backed creative text."""
    decomposed = func.normalize(value, text("NFD"))
    stripped = func.regexp_replace(decomposed, "[̀-ͯ]", "", "g")
    return func.lower(func.translate(stripped, "đĐ", "dD"))


def _creative_variant_match_predicate(
    criteria: LocalAdSearchCriteria,
    *,
    title_only: bool = False,
) -> Any | None:
    keyword = criteria.normalized_keyword
    if not keyword:
        return None

    observation = aliased(AdvertisementObservation)
    source = aliased(AdvertisementSource)
    raw_variants = func.coalesce(
        observation.source_metadata["ad_transparency"]["creative_variants"],
        cast(literal("[]"), JSONB),
    )
    variant_array = case(
        (func.jsonb_typeof(raw_variants) == "array", raw_variants),
        else_=cast(literal("[]"), JSONB),
    )
    variants = func.jsonb_array_elements(variant_array).table_valued(
        "value", joins_implicitly=True
    )
    variant = cast(variants.c.value, JSONB)
    fields = ("title", "description") if title_only else (
        "title", "description", "body", "cta_text"
    )
    folded_fields = tuple(
        _sql_folded_text(variant[field].astext) for field in fields
    )
    if criteria.exact_match:
        phrase_pattern = f"% {_escape_like(keyword)} %"
        match = or_(
            *((' ' + value + ' ').like(phrase_pattern, escape="\\") for value in folded_fields)
        )
    else:
        vector = func.to_tsvector(
            text("'simple'::regconfig"), func.concat_ws(" ", *folded_fields)
        )
        query = func.plainto_tsquery(text("'simple'::regconfig"), keyword)
        match = vector.op("@@")(query)

    source_validity = valid_source_row_predicate(
        permitted_providers=criteria.permitted_providers,
        evaluated_at=criteria.evaluated_at,
        provider_allowed_countries=criteria.provider_allowed_countries,
        source_model=source,
        ad_model=Advertisement,
    )
    return exists(
        select(literal(1))
        .select_from(observation)
        .join(
            source,
            and_(
                source.advertisement_id == observation.advertisement_id,
                source.provider == observation.provider,
            ),
        )
        .join(variants, literal(True))
        .where(
            observation.advertisement_id == Advertisement.id,
            observation.observed_at <= criteria.evaluated_at,
            source_validity,
            match,
        )
        .correlate(Advertisement)
    )


def _exact_phrase_predicate(criteria: LocalAdSearchCriteria) -> Any:
    norm_kw = criteria.normalized_keyword
    raw_trimmed = (criteria.keyword or "").strip()
    checks: list[Any] = []

    if norm_kw:
        pattern = f"% {_escape_like(norm_kw)} %"
        checks.extend(
            [
                (" " + func.coalesce(Advertisement.title_normalized, "") + " ").like(
                    pattern, escape="\\"
                ),
                (" " + func.coalesce(Advertisement.body_normalized, "") + " ").like(
                    pattern, escape="\\"
                ),
                (
                    " " + func.coalesce(Advertisement.description_normalized, "") + " "
                ).like(pattern, escape="\\"),
                (" " + func.coalesce(Fanpage.page_name_normalized, "") + " ").like(
                    pattern, escape="\\"
                ),
            ]
        )
        cta_text = _sql_folded_text(func.coalesce(Advertisement.cta, ""))
        checks.append(
            (" " + cta_text + " ").like(pattern, escape="\\")
        )
        variant_phrase = _creative_variant_match_predicate(criteria)
        if variant_phrase is not None:
            checks.append(variant_phrase)

    if raw_trimmed and " " not in raw_trimmed:
        checks.append(Advertisement.library_id == raw_trimmed)
        checks.append(Advertisement.page_id == raw_trimmed)
        domain_candidate = raw_trimmed.casefold().rstrip(".")
        if "." in domain_candidate and len(domain_candidate) <= 253:
            checks.append(
                exists().where(
                    advertisement_domains.c.advertisement_id == Advertisement.id,
                    Domain.id == advertisement_domains.c.domain_id,
                    Domain.verification_status == "verified",
                    or_(
                        Domain.hostname == domain_candidate,
                        Domain.registrable_domain == domain_candidate,
                    ),
                )
            )

    return or_(*checks) if checks else None


def _needs_duplicate_query_join(criteria: LocalAdSearchCriteria) -> bool:
    return (
        criteria.duplicate_count_min is not None
        or criteria.duplicate_count_max is not None
        or criteria.similar_creative_count_min is not None
        or criteria.similar_creative_count_max is not None
        or criteria.creative_group_id is not None
        or criteria.sort_by in {"duplicate_count", "similar_creative_count"}
    )


def _score_validity_predicate(
    *, score_alias: Any, criteria: LocalAdSearchCriteria
) -> Any:
    if not criteria.permitted_providers:
        return literal(False)
    permitted_json = cast(
        literal(json.dumps(sorted(criteria.permitted_providers))), JSONB
    )
    return and_(
        score_alias.is_valid.is_(True),
        score_alias.scoring_status == "COMPUTED",
        or_(
            score_alias.score_expires_at.is_(None),
            score_alias.score_expires_at > criteria.evaluated_at,
        ),
        score_alias.evaluated_providers.op("<@")(permitted_json),
        discovery_score_predicate(score_alias, criteria),
    )


def _duplicate_metric_expressions(
    *,
    criteria: LocalAdSearchCriteria,
    self_cgm: Any,
) -> tuple[Any, Any]:
    sib_cgm = aliased(CreativeGroupMember)
    sib_ad = aliased(Advertisement)
    sib_policy = advertisement_source_policy_predicate(
        permitted_providers=criteria.permitted_providers,
        evaluated_at=criteria.evaluated_at,
        provider_allowed_countries=criteria.provider_allowed_countries,
        ad_model=sib_ad,
    )
    authorized_sibling_count = (
        select(func.count(sib_cgm.id))
        .select_from(sib_cgm)
        .join(sib_ad, sib_ad.id == sib_cgm.advertisement_id)
        .where(
            sib_cgm.group_id == self_cgm.group_id,
            sib_cgm.advertisement_id != Advertisement.id,
            sib_policy,
        )
        .correlate(self_cgm, Advertisement)
        .scalar_subquery()
    )
    authorized_similar_sibling_count = (
        select(func.count(sib_cgm.id))
        .select_from(sib_cgm)
        .join(sib_ad, sib_ad.id == sib_cgm.advertisement_id)
        .where(
            sib_cgm.group_id == self_cgm.group_id,
            sib_cgm.advertisement_id != Advertisement.id,
            sib_cgm.classification == "NEAR_DUPLICATE_CREATIVE",
            sib_policy,
        )
        .correlate(self_cgm, Advertisement)
        .scalar_subquery()
    )

    zero_big = cast(literal(0), BigInteger)
    null_big = cast(literal(None), BigInteger)
    dup_expr = case(
        (self_cgm.group_id.is_not(None), authorized_sibling_count),
        (Advertisement.duplicate_evidence_status == "evaluated_unique", zero_big),
        else_=null_big,
    )
    sim_expr = case(
        (self_cgm.group_id.is_not(None), authorized_similar_sibling_count),
        (Advertisement.duplicate_evidence_status == "evaluated_unique", zero_big),
        else_=null_big,
    )
    return dup_expr, sim_expr


def _filter_predicates(
    criteria: LocalAdSearchCriteria,
    *,
    running_days_expr: Any,
    self_cgm: Any = None,
    duplicate_count_expr: Any = None,
    similar_creative_count_expr: Any = None,
    score_alias: Any = None,
    score_valid_pred: Any = None,
) -> list[Any]:
    predicates: list[Any] = []

    if criteria.country_code is not None:
        predicates.append(Advertisement.country_code == criteria.country_code)

    if criteria.language is not None:
        predicates.append(
            func.lower(Advertisement.language) == criteria.language.casefold()
        )

    if criteria.platform is not None:
        predicates.append(Advertisement.platform == criteria.platform.casefold())

    if criteria.publisher_platforms:
        if criteria.publisher_platform_match_all:
            predicates.append(
                Advertisement.publisher_platforms.op("@>")(
                    literal(list(criteria.publisher_platforms), type_=JSONB)
                )
            )
        else:
            predicates.append(
                or_(
                    *(
                        Advertisement.publisher_platforms.op("@>")(
                            literal([item], type_=JSONB)
                        )
                        for item in criteria.publisher_platforms
                    )
                )
            )

    if criteria.media_type in {"image", "video"}:
        predicates.append(
            exists().where(
                Creative.advertisement_id == Advertisement.id,
                Creative.media_type == criteria.media_type,
            )
        )

    if criteria.statuses is not None:
        predicates.append(Advertisement.status.in_(sorted(criteria.statuses)))

    if criteria.page_id is not None:
        predicates.append(Advertisement.page_id == criteria.page_id)

    if criteria.fanpage_name is not None:
        norm_page = normalize_search_text(criteria.fanpage_name)
        if norm_page:
            page_tsq = func.plainto_tsquery(text("'simple'::regconfig"), norm_page)
            predicates.append(
                or_(
                    _fanpage_fts_vector().op("@@")(page_tsq),
                    (
                        " " + func.coalesce(Fanpage.page_name_normalized, "") + " "
                    ).like(f"% {_escape_like(norm_page)} %", escape="\\"),
                )
            )

    if criteria.verified_domain is not None:
        domain_value = criteria.verified_domain.strip().casefold().rstrip(".")
        predicates.append(
            exists().where(
                advertisement_domains.c.advertisement_id == Advertisement.id,
                Domain.id == advertisement_domains.c.domain_id,
                Domain.verification_status == "verified",
                or_(
                    Domain.hostname == domain_value,
                    Domain.registrable_domain == domain_value,
                ),
            )
        )

    if criteria.domain is not None:
        if criteria.domain_match_mode == "exact":
            parsed = parse_domain_or_url_input(criteria.domain)
            if parsed is None:
                predicates.append(literal(False))
            elif parsed.is_subdomain:
                hosts = sorted({parsed.hostname, parsed.canonical_hostname})
                predicates.append(
                    exists().where(
                        advertisement_domains.c.advertisement_id == Advertisement.id,
                        Domain.id == advertisement_domains.c.domain_id,
                        Domain.verification_status == "verified",
                        Domain.hostname.in_(hosts),
                    )
                )
            else:
                predicates.append(
                    exists().where(
                        advertisement_domains.c.advertisement_id == Advertisement.id,
                        Domain.id == advertisement_domains.c.domain_id,
                        Domain.verification_status == "verified",
                        Domain.registrable_domain == parsed.registrable_domain,
                    )
                )
        else:
            fragment = normalize_domain_search_fragment(criteria.domain)
            if fragment is None:
                predicates.append(literal(False))
            else:
                escaped = _escape_like(fragment)
                fuzzy_clauses = [
                    Domain.registrable_domain.like(f"%{escaped}%", escape="\\"),
                    Domain.hostname.like(f"%{escaped}%", escape="\\"),
                ]
                if len(fragment) >= 4:
                    fuzzy_clauses.append(Domain.registrable_domain.op("%")(fragment))
                predicates.append(
                    exists().where(
                        advertisement_domains.c.advertisement_id == Advertisement.id,
                        Domain.id == advertisement_domains.c.domain_id,
                        Domain.verification_status == "verified",
                        or_(*fuzzy_clauses),
                    )
                )

    if criteria.verified_domains_any:
        predicates.append(
            exists().where(
                advertisement_domains.c.advertisement_id == Advertisement.id,
                Domain.id == advertisement_domains.c.domain_id,
                Domain.verification_status == "verified",
                Domain.registrable_domain.in_(sorted(set(criteria.verified_domains_any))),
            )
        )

    if criteria.include_advertisement_ids or criteria.include_platform_library_pairs:
        include_clauses: list[Any] = []
        if criteria.include_advertisement_ids:
            include_clauses.append(
                Advertisement.id.in_(criteria.include_advertisement_ids)
            )
        if criteria.include_platform_library_pairs:
            include_clauses.append(
                tuple_(Advertisement.platform, Advertisement.library_id).in_(
                    criteria.include_platform_library_pairs
                )
            )
        predicates.append(or_(*include_clauses))

    if criteria.exclude_advertisement_ids:
        predicates.append(Advertisement.id.not_in(criteria.exclude_advertisement_ids))

    if criteria.category is not None:
        predicates.append(
            func.lower(Advertisement.category) == criteria.category.strip().casefold()
        )

    if criteria.start_date_from is not None:
        predicates.append(Advertisement.start_date.is_not(None))
        predicates.append(Advertisement.start_date >= criteria.start_date_from)
    if criteria.start_date_to is not None:
        predicates.append(Advertisement.start_date.is_not(None))
        predicates.append(Advertisement.start_date <= criteria.start_date_to)

    if criteria.end_date_from is not None:
        predicates.append(Advertisement.end_date.is_not(None))
        predicates.append(Advertisement.end_date >= criteria.end_date_from)
    if criteria.end_date_to is not None:
        predicates.append(Advertisement.end_date.is_not(None))
        predicates.append(Advertisement.end_date <= criteria.end_date_to)

    if criteria.min_running_days is not None:
        predicates.append(running_days_expr.is_not(None))
        predicates.append(running_days_expr >= criteria.min_running_days)
    if criteria.max_running_days is not None:
        predicates.append(running_days_expr.is_not(None))
        predicates.append(running_days_expr <= criteria.max_running_days)

    if criteria.creative_group_id is not None:
        assert self_cgm is not None and duplicate_count_expr is not None
        predicates.append(self_cgm.group_id == criteria.creative_group_id)
        predicates.append(duplicate_count_expr.is_not(None))
        predicates.append(duplicate_count_expr >= 1)

    if criteria.duplicate_count_min is not None:
        assert duplicate_count_expr is not None
        predicates.append(duplicate_count_expr.is_not(None))
        predicates.append(duplicate_count_expr >= criteria.duplicate_count_min)
    if criteria.duplicate_count_max is not None:
        assert duplicate_count_expr is not None
        predicates.append(duplicate_count_expr.is_not(None))
        predicates.append(duplicate_count_expr <= criteria.duplicate_count_max)

    if criteria.similar_creative_count_min is not None:
        assert similar_creative_count_expr is not None
        predicates.append(similar_creative_count_expr.is_not(None))
        predicates.append(
            similar_creative_count_expr >= criteria.similar_creative_count_min
        )
    if criteria.similar_creative_count_max is not None:
        assert similar_creative_count_expr is not None
        predicates.append(similar_creative_count_expr.is_not(None))
        predicates.append(
            similar_creative_count_expr <= criteria.similar_creative_count_max
        )

    has_score_filter = (
        criteria.burst_index_min is not None
        or criteria.burst_index_max is not None
        or criteria.scaling_score_min is not None
        or criteria.scaling_score_max is not None
        or criteria.ready_to_scale_only is True
        or criteria.weekly_breakout_only is True
    )
    if has_score_filter:
        assert score_alias is not None and score_valid_pred is not None
        predicates.extend(
            [
                score_alias.algorithm_version == criteria.scoring_algorithm_version,
                score_alias.config_version == criteria.scoring_config_version,
                score_alias.is_valid.is_(True),
                score_alias.scoring_status == "COMPUTED",
                score_valid_pred,
            ]
        )
        if criteria.burst_index_min is not None:
            predicates.append(score_alias.burst_index.is_not(None))
            predicates.append(
                score_alias.burst_index >= Decimal(f"{criteria.burst_index_min:.4f}")
            )
        if criteria.burst_index_max is not None:
            predicates.append(score_alias.burst_index.is_not(None))
            predicates.append(
                score_alias.burst_index <= Decimal(f"{criteria.burst_index_max:.4f}")
            )
        if criteria.scaling_score_min is not None:
            predicates.append(score_alias.scaling_score.is_not(None))
            predicates.append(
                score_alias.scaling_score
                >= Decimal(f"{criteria.scaling_score_min:.4f}")
            )
        if criteria.scaling_score_max is not None:
            predicates.append(score_alias.scaling_score.is_not(None))
            predicates.append(
                score_alias.scaling_score
                <= Decimal(f"{criteria.scaling_score_max:.4f}")
            )
        if criteria.ready_to_scale_only is True:
            predicates.append(score_alias.ready_to_scale_eligible.is_(True))
            if criteria.discovery_score_requirements is not None:
                predicates.extend([Advertisement.status == "active", score_alias.scaling_score >= criteria.discovery_score_requirements.ready_min_score])
        if criteria.weekly_breakout_only is True:
            predicates.append(score_alias.weekly_breakout_eligible.is_(True))
            if criteria.discovery_score_requirements is not None:
                predicates.extend([Advertisement.status == "active", score_alias.burst_index >= criteria.discovery_score_requirements.breakout_min_score])

    return predicates


def _relevance_bp_expression(criteria: LocalAdSearchCriteria) -> Any:
    if not criteria.normalized_keyword and not (criteria.keyword or "").strip():
        return cast(literal(None), BigInteger)

    norm_kw = criteria.normalized_keyword
    raw_trimmed = (criteria.keyword or "").strip()
    terms: list[Any] = []

    family = dress_query_phrases(norm_kw) or product_query_variants(norm_kw)
    if family and not criteria.exact_match:
        featured = func.concat_ws(" ", Advertisement.title_normalized,
            Advertisement.description_normalized, func.left(Advertisement.body_normalized, 200))
        pattern = f"% {family[0]} %"
        terms.append(case(((" " + featured + " ").like(pattern), 2_000_000), else_=0))

    if raw_trimmed:
        raw_query = func.plainto_tsquery(text("'simple'::regconfig"), norm_kw)
        raw_text = func.concat_ws(
            " ", Advertisement.title, Advertisement.body,
            Advertisement.description, Advertisement.cta,
        )
        raw_vector = func.to_tsvector(
            text("'simple'::regconfig"), _sql_folded_text(raw_text)
        )
        terms.append(case((raw_vector.op("@@")(raw_query), 500_000), else_=0))

    if norm_kw:
        tsq = func.plainto_tsquery(text("'simple'::regconfig"), norm_kw)
        ad_ts_rank = func.ts_rank(
            text("'{0.1, 0.2, 0.4, 1.0}'::real[]"),
            Advertisement.search_vector,
            tsq,
            1,
        )
        page_ts_rank = func.ts_rank(_fanpage_fts_vector(), tsq, 1)
        phrase_pattern = f"% {_escape_like(norm_kw)} %"
        title_phrase = (
            " " + func.coalesce(Advertisement.title_normalized, "") + " "
        ).like(phrase_pattern, escape="\\")
        body_phrase = (
            " " + func.coalesce(Advertisement.body_normalized, "") + " "
        ).like(phrase_pattern, escape="\\")
        desc_phrase = (
            " " + func.coalesce(Advertisement.description_normalized, "") + " "
        ).like(phrase_pattern, escape="\\")
        page_phrase = (
            " " + func.coalesce(Fanpage.page_name_normalized, "") + " "
        ).like(phrase_pattern, escape="\\")

        title_bonus = 300_000 if criteria.search_mode == "product" else 220_000
        terms.extend(
            [
                func.least(400_000, cast(func.round(ad_ts_rank * 400_000), BigInteger)),
                func.least(150_000, cast(func.round(page_ts_rank * 150_000), BigInteger)),
                case((title_phrase, title_bonus), else_=0),
                case((body_phrase, 120_000), else_=0),
                case((desc_phrase, 70_000), else_=0),
                case((page_phrase, 150_000), else_=0),
            ]
        )
        variant_title = _creative_variant_match_predicate(criteria, title_only=True)
        variant_copy = _creative_variant_match_predicate(criteria)
        if variant_title is not None:
            terms.append(case((variant_title, 300_000), else_=0))
        if variant_copy is not None and not criteria.exact_match:
            terms.append(case((variant_copy, 160_000), else_=0))
        cta_phrase = (
            " "
            + _sql_folded_text(func.coalesce(Advertisement.cta, ""))
            + " "
        ).like(phrase_pattern, escape="\\")
        terms.append(case((cta_phrase, 80_000), else_=0))

    if raw_trimmed and " " not in raw_trimmed:
        terms.append(
            case(
                (
                    or_(
                        Advertisement.library_id == raw_trimmed,
                        Advertisement.page_id == raw_trimmed,
                    ),
                    400_000,
                ),
                else_=0,
            )
        )
        domain_candidate = raw_trimmed.casefold().rstrip(".")
        if "." in domain_candidate and len(domain_candidate) <= 253:
            domain_match = exists().where(
                advertisement_domains.c.advertisement_id == Advertisement.id,
                Domain.id == advertisement_domains.c.domain_id,
                Domain.verification_status == "verified",
                or_(
                    Domain.hostname == domain_candidate,
                    Domain.registrable_domain == domain_candidate,
                ),
            )
            terms.append(case((domain_match, 180_000), else_=0))

    if not terms:
        return cast(literal(0), BigInteger)

    summed = terms[0]
    for term in terms[1:]:
        summed = summed + term
    return cast(func.least(1_000_000, summed), BigInteger)


def _primary_sort_expression(
    sort_by: LocalSortField,
    *,
    running_days_expr: Any,
    relevance_expr: Any,
    duplicate_count_expr: Any = None,
    similar_creative_count_expr: Any = None,
    burst_index_expr: Any = None,
    scaling_score_expr: Any = None,
    estimated_spend_expr: Any = None,
    estimated_reach_expr: Any = None,
) -> Any:
    mapping: dict[LocalSortField, Any] = {
        "relevance": relevance_expr,
        "start_date": Advertisement.start_date,
        "running_days": running_days_expr,
        "first_seen_at": Advertisement.first_seen_at,
        "last_seen_at": Advertisement.last_seen_at,
        "duplicate_count": duplicate_count_expr,
        "similar_creative_count": similar_creative_count_expr,
        "burst_index": burst_index_expr,
        "scaling_score": scaling_score_expr,
        "estimated_spend": estimated_spend_expr,
        "estimated_reach": estimated_reach_expr,
    }
    return mapping[sort_by]


def _order_by_clauses(
    *,
    sort_by: LocalSortField,
    sort_direction: LocalSortDirection,
    primary_expr: Any,
) -> tuple[Any, ...]:
    primary_dir = (
        nullslast(primary_expr.desc())
        if sort_direction == "desc"
        else nullslast(primary_expr.asc())
    )
    if sort_by == "last_seen_at":
        return (primary_dir, Advertisement.id.desc())
    return (primary_dir, Advertisement.last_seen_at.desc(), Advertisement.id.desc())


def _keyset_cursor_predicate(
    *,
    criteria: LocalAdSearchCriteria,
    primary_expr: Any,
    cursor: LocalAdCursorKey,
) -> Any:
    if criteria.sort_by == "last_seen_at":
        tie_id = Advertisement.id < cursor.id
        assert cursor.primary_datetime is not None
        if criteria.sort_direction == "desc":
            return or_(
                Advertisement.last_seen_at < cursor.primary_datetime,
                and_(Advertisement.last_seen_at == cursor.primary_datetime, tie_id),
            )
        return or_(
            Advertisement.last_seen_at > cursor.primary_datetime,
            and_(Advertisement.last_seen_at == cursor.primary_datetime, tie_id),
        )

    tie_after = or_(
        Advertisement.last_seen_at < cursor.last_seen_at,
        and_(
            Advertisement.last_seen_at == cursor.last_seen_at,
            Advertisement.id < cursor.id,
        ),
    )

    if cursor.is_primary_null:
        return and_(primary_expr.is_(None), tie_after)

    cursor_value: Any
    if criteria.sort_by in {
        "relevance",
        "running_days",
        "duplicate_count",
        "similar_creative_count",
    }:
        cursor_value = cursor.primary_int
    elif criteria.sort_by in {"burst_index", "scaling_score"}:
        assert cursor.primary_int is not None
        cursor_value = Decimal(cursor.primary_int) / Decimal(10_000)
    elif criteria.sort_by in {"estimated_spend", "estimated_reach"}:
        assert cursor.primary_int is not None
        cursor_value = Decimal(cursor.primary_int) / Decimal(1_000_000)
    elif criteria.sort_by == "start_date":
        cursor_value = cursor.primary_date
    else:
        cursor_value = cursor.primary_datetime

    assert cursor_value is not None
    cmp_expr = (
        primary_expr < cursor_value
        if criteria.sort_direction == "desc"
        else primary_expr > cursor_value
    )
    return or_(
        primary_expr.is_(None),
        cmp_expr,
        and_(primary_expr == cursor_value, tie_after),
    )
