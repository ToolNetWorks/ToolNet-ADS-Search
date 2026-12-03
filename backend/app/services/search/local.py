"""Local PostgreSQL advertisement search service with retention-aware reads."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, cast

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError, NotFoundError
from backend.app.db.session import session_transaction
from backend.app.models.duplicate import DUPLICATE_ALGORITHM_VERSION
from backend.app.repositories.ad_detail import AdDetailRepository
from backend.app.repositories.ad_search import (
    AdSearchRepository,
    LocalAdCursorKey,
    LocalAdSearchCriteria,
    LocalAdSearchPage,
    LocalAdSearchRow,
)
from backend.app.repositories.discovery_scores import DiscoveryScoreRequirements
from backend.app.repositories.history_favorites import FavoriteAdHydrationRepository
from backend.app.schemas.ads import (
    AdMedia,
    MessageDestinationApp,
    MessagingDestination,
    MetricRange,
    NormalizedAd,
)
from backend.app.schemas.analytics import (
    AdAnalytics,
    AnalyticsMetric,
    CostMetrics,
    DuplicateStatistics,
    EstimatedMetrics,
    PerformanceMetrics,
    exact_metric,
)
from backend.app.schemas.metrics import metric_fingerprint
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.search.exceptions import (
    LocalSearchDisabledError,
    LocalSearchTimeoutError,
    UnsupportedFilterError,
)
from backend.app.services.search.freshness import evaluate_freshness_and_coverage
from backend.app.services.search.local_schemas import (
    LocalAdStatus,
    LocalFirstSearchResponse,
    LocalSearchAd,
    LocalSearchQuery,
    SearchExecutionMode,
)
from backend.app.services.search.pagination import (
    decode_and_validate_local_cursor,
    encode_local_cursor,
    local_query_fingerprint,
)
from backend.app.services.search.relevance import matches_product, score_ad
from backend.app.services.search.schemas import RelevanceScore
from backend.app.utils.text_normalization import (
    normalize_search_text,
    product_noun_queries,
)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]

if TYPE_CHECKING:
    from backend.app.services.analytics.scoring.schemas import ScoringAlgorithmConfig


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _default_scoring_config() -> ScoringAlgorithmConfig:
    from backend.app.services.analytics.scoring.schemas import ScoringAlgorithmConfig

    return ScoringAlgorithmConfig()


class LocalSearchService:
    """Query local Neon/PostgreSQL advertisements with provenance and cursor safety."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        session_factory: SessionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
        query_timeout_ms: int | None = None,
        benchmarks: BenchmarkRegistry | None = None,
        scoring_config: ScoringAlgorithmConfig | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._clock = clock or _utc_now
        self._query_timeout_ms = query_timeout_ms
        self.benchmarks = benchmarks or BenchmarkRegistry()
        self.scoring_config = scoring_config or _default_scoring_config()

    async def search(
        self,
        query: LocalSearchQuery,
        *,
        execution_mode: SearchExecutionMode = "local_only",
        session: AsyncSession | None = None,
    ) -> LocalFirstSearchResponse:
        """Execute bounded local PostgreSQL search and evaluate freshness/coverage."""

        if not self.settings.local_search_enabled:
            raise LocalSearchDisabledError()
        if query.page_size > self.settings.local_search_max_page_size:
            raise UnsupportedFilterError("page_size")

        fingerprint = self.query_fingerprint(query)
        sort_by = query.resolved_sort_by
        cursor_key: LocalAdCursorKey | None = None
        if query.cursor is not None:
            cursor_key = decode_and_validate_local_cursor(
                query.cursor,
                expected_fingerprint=fingerprint,
                sort_by=sort_by,
                sort_direction=query.sort_direction,
            )

        evaluated_at = self._clock().astimezone(UTC)
        permitted_providers = self.policy_registry.displayable_providers()
        if not permitted_providers:
            freshness, coverage = evaluate_freshness_and_coverage(
                items=[],
                has_more=False,
                query=query,
                min_results=self.settings.local_search_min_results,
                freshness_seconds=self.settings.local_search_freshness_seconds,
                evaluated_at=evaluated_at,
            )
            return LocalFirstSearchResponse(
                items=[],
                returned_count=0,
                has_more=False,
                next_cursor=None,
                search_mode=execution_mode,
                data_source="local",
                freshness_status=freshness.status,
                coverage_status=coverage.status,
                last_observed_at=None,
                upstream_attempted=False,
                upstream_status="not_attempted",
                partial_result=False,
                query_fingerprint=fingerprint,
                oldest_observed_at=None,
                latest_source_updated_at=None,
                freshness=freshness,
                coverage=coverage,
                gateway_requests_made=0,
                gateway_cache_state=None,
            )

        criteria = self._build_criteria(
            query=query,
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            cursor_key=cursor_key,
        )
        page = await self._execute_search_transaction(criteria, session=session)

        items = [self._to_local_search_ad(row, query=query) for row in page.rows]
        if query.keyword and not (query.keyword.isdecimal() or "." in query.keyword):
            keyword_terms = set(normalize_search_text(query.keyword).split())
            allow_page_name = not product_noun_queries(query.keyword)
            items = [
                item
                for item in items
                if query.keyword in (item.library_id, item.page_id)
                or (
                    allow_page_name and keyword_terms
                    and keyword_terms.issubset(normalize_search_text(item.page_name).split())
                )
                or matches_product(item, query.keyword)
            ]
        next_cursor = (
            encode_local_cursor(
                page.rows[-1],
                fingerprint=fingerprint,
                sort_by=sort_by,
                sort_direction=query.sort_direction,
            )
            if page.has_more and page.rows
            else None
        )
        freshness, coverage = evaluate_freshness_and_coverage(
            items=items,
            has_more=page.has_more and len(items) == len(page.rows),
            query=query,
            min_results=self.settings.local_search_min_results,
            freshness_seconds=self.settings.local_search_freshness_seconds,
            evaluated_at=evaluated_at,
        )
        return LocalFirstSearchResponse(
            items=items,
            returned_count=len(items),
            has_more=page.has_more,
            next_cursor=next_cursor,
            search_mode=execution_mode,
            data_source="local",
            freshness_status=freshness.status,
            coverage_status=coverage.status,
            last_observed_at=freshness.last_observed_at,
            upstream_attempted=False,
            upstream_status="not_attempted",
            partial_result=False,
            query_fingerprint=fingerprint,
            oldest_observed_at=freshness.oldest_observed_at,
            latest_source_updated_at=freshness.latest_source_updated_at,
            freshness=freshness,
            coverage=coverage,
            gateway_requests_made=0,
            gateway_cache_state=None,
        )

    def _build_criteria(
        self,
        *,
        query: LocalSearchQuery,
        permitted_providers: frozenset[str],
        evaluated_at: datetime,
        cursor_key: LocalAdCursorKey | None,
    ) -> LocalAdSearchCriteria:
        f = query.filters
        country_code = None if f.country in (None, "ALL") else f.country
        statuses: frozenset[str] | None = None
        if f.statuses is not None:
            statuses = frozenset(f.statuses)
        elif f.active_status == "inactive":
            statuses = frozenset({"inactive", "paused"})
        elif f.active_status != "all":
            statuses = frozenset({f.active_status})

        timeout_ms = (
            self._query_timeout_ms
            if self._query_timeout_ms is not None
            else self.settings.search_db_query_timeout * 1000
        )
        return LocalAdSearchCriteria(
            permitted_providers=permitted_providers,
            provider_allowed_countries=self.policy_registry.allowed_countries_by_provider(),
            evaluated_at=evaluated_at,
            keyword=query.keyword,
            normalized_keyword=normalize_search_text(query.keyword),
            exact_match=query.exact_match,
            search_mode=query.mode,
            country_code=country_code,
            language=f.language,
            platform=f.platform,
            publisher_platforms=tuple(f.publisher_platforms),
            publisher_platform_match_all=f.publisher_platform_match_all,
            media_type=f.media_type,
            statuses=statuses,
            page_id=f.page_id,
            fanpage_name=f.fanpage_name or f.page_name,
            verified_domain=f.verified_domain,
            domain=f.domain,
            domain_match_mode=f.domain_match_mode,
            verified_domains_any=(
                tuple(f.verified_domains_any)
                if f.verified_domains_any is not None
                else ()
            ),
            category=f.category,
            exclude_advertisement_ids=(
                (f.exclude_advertisement_id,)
                if f.exclude_advertisement_id is not None
                else ()
            ),
            start_date_from=f.start_date_from,
            start_date_to=f.start_date_to,
            end_date_from=f.end_date_from,
            end_date_to=f.end_date_to,
            min_running_days=f.min_running_days,
            max_running_days=f.max_running_days,
            duplicate_count_min=f.duplicate_count_min,
            duplicate_count_max=f.duplicate_count_max,
            similar_creative_count_min=f.similar_creative_count_min,
            similar_creative_count_max=f.similar_creative_count_max,
            creative_group_id=f.creative_group_id,
            duplicate_algorithm_version=DUPLICATE_ALGORITHM_VERSION,
            burst_index_min=f.burst_index_min,
            burst_index_max=f.burst_index_max,
            scaling_score_min=f.scaling_score_min,
            scaling_score_max=f.scaling_score_max,
            ready_to_scale_only=query.discovery_tab == "ready_to_scale",
            weekly_breakout_only=query.discovery_tab == "weekly_breakout",
            scoring_algorithm_version=self.scoring_config.algorithm_version,
            scoring_config_version=self.scoring_config.config_version,
            discovery_score_requirements=self.discovery_score_requirements()
            if query.discovery_tab in {"ready_to_scale", "weekly_breakout"} else None,
            require_verified_start_date=query.discovery_tab == "new_5d",
            estimation_context=f.estimation_context,
            analytics_benchmark_fingerprint=self.benchmarks.fingerprint,
            estimated_spend_min=f.estimated_spend_min,
            estimated_spend_max=f.estimated_spend_max,
            estimated_reach_min=f.estimated_reach_min,
            estimated_reach_max=f.estimated_reach_max,
            sort_by=query.resolved_sort_by,
            sort_direction=query.sort_direction,
            page_size=query.page_size,
            cursor_key=cursor_key,
            query_timeout_ms=timeout_ms,
        )

    def query_fingerprint(self, query: LocalSearchQuery) -> str:
        """Preserve legacy cursors; bind discovery cursors to tab and scoring config."""
        original = local_query_fingerprint(query)
        if query.discovery_tab is None:
            return original
        return metric_fingerprint({"query": original, "scoring": self.scoring_config.model_dump(mode="json")})

    def discovery_score_requirements(self) -> DiscoveryScoreRequirements:
        config = self.scoring_config
        return DiscoveryScoreRequirements(min_baseline_days=config.min_baseline_observed_days,
            min_current_days=config.min_current_observed_days, min_coverage_ratio=config.min_total_coverage_ratio,
            max_staleness_hours=config.max_staleness_hours, ready_min_score=config.ready_to_scale_min_score,
            breakout_min_score=config.weekly_breakout_min_score)

    async def _execute_search_transaction(
        self, criteria: LocalAdSearchCriteria, *, session: AsyncSession | None = None,
    ) -> LocalAdSearchPage:
        timeout_seconds = max(
            0.05,
            (criteria.query_timeout_ms or 30_000) / 1000.0 + 1.0,
        )
        try:
            async with asyncio.timeout(timeout_seconds):
                transaction = nullcontext(session) if session is not None else self._session_factory()
                async with transaction as active:
                    return await AdSearchRepository(active).search(criteria)
        except TimeoutError:
            raise LocalSearchTimeoutError() from None
        except SQLAlchemyError as exc:
            if _is_timeout_db_error(exc):
                raise LocalSearchTimeoutError() from None
            raise DatabaseError() from None

    def _to_local_search_ad(
        self, row: LocalAdSearchRow, *, query: LocalSearchQuery
    ) -> LocalSearchAd:
        return row_to_local_search_ad(
            row,
            policy_registry=self.policy_registry,
            query=query,
            benchmarks=self.benchmarks,
        )


def row_to_local_search_ad(
    row: LocalAdSearchRow,
    *,
    policy_registry: SourcePolicyRegistry,
    query: LocalSearchQuery,
    benchmarks: BenchmarkRegistry | None = None,
) -> LocalSearchAd:
    providers = sorted({source.provider for source in row.sources})
    primary_provider = providers[0] if providers else "unknown"

    permitted_media: list[AdMedia] = []
    creative_media_types: set[str] = set()
    for creative in row.creatives:
        if creative.media_type in {"image", "video"}:
            creative_media_types.add(creative.media_type)
        policy = policy_registry.get(creative.source_provider)
        if (
            policy.allow_creative_urls
            and (creative.media_url_kind != "cdn_signed" or policy.allow_cdn_media_urls)
            and creative.media_url_kind in {"public", "cdn_signed"}
            and creative.media_url is not None
            and creative.media_type in {"image", "video"}
        ):
            media_type = cast("str", creative.media_type)
            permitted_media.append(
                AdMedia(
                    type=media_type,  # type: ignore[arg-type]
                    url=creative.media_url,
                    thumbnail_url=creative.thumbnail_url,
                )
            )

    impressions = (
        MetricRange(lower=row.impressions_min, upper=row.impressions_max)
        if row.impressions_min is not None or row.impressions_max is not None
        else None
    )
    is_active: bool | None
    if row.status == "active":
        is_active = True
    elif row.status == "inactive":
        is_active = False
    else:
        is_active = None

    relevance: RelevanceScore | None = None
    if query.keyword is not None:
        relevance = _build_relevance_score(
            row=row, primary_provider=primary_provider, query=query
        )

    facts = dict(row.latest_observation.ad_transparency) if row.latest_observation else {}
    copy_fields = {key: facts.pop(key, None) for key in ("title", "body", "description", "cta_text", "page_name")}
    return LocalSearchAd(
        **facts,
        details_checked_at=(row.latest_observation.details_checked_at if row.latest_observation else None),
        analytics=_row_analytics(row, benchmarks=benchmarks),
        advertisement_id=row.id,
        provider=primary_provider,
        library_id=row.library_id,
        page_id=row.page_id,
        page_name=copy_fields["page_name"] or row.page_name,
        page_url=row.page_url,
        title=copy_fields["title"] or row.title,
        body=copy_fields["body"] or row.body,
        description=copy_fields["description"] or row.description,
        cta_text=copy_fields["cta_text"] or row.cta,
        message_destination_app=(
            cast(MessageDestinationApp, row.latest_observation.message_destination_app)
            if row.latest_observation is not None
            and row.latest_observation.message_destination_app is not None
            else None
        ),
        # New: messaging_destinations from observation metadata
        messaging_destinations=(
            [cast(MessagingDestination, d) for d in row.latest_observation.messaging_destinations]
            if row.latest_observation is not None
            and row.latest_observation.messaging_destinations
            else []
        ),
        landing_url=row.landing_url,
        start_date=row.start_date.isoformat() if row.start_date else None,
        end_date=row.end_date.isoformat() if row.end_date else None,
        is_active=is_active,
        # Use publisher_platforms (new field name matching ADS API contract)
        publisher_platforms=list(row.publisher_platforms),
        media=permitted_media,
        impressions=impressions,
        relevance=relevance,
        platform=row.platform,
        status=cast(LocalAdStatus, row.status),
        country_code=row.country_code,
        language=row.language,
        category=row.category,
        verified_domains=list(row.verified_domains),
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
        source_updated_at=(
            row.latest_observation.source_updated_at
            if row.latest_observation is not None
            else None
        ),
        running_days=row.running_days,
        running_days_basis=row.running_days_basis,
        running_days_cutoff=row.running_days_cutoff,
        providers=providers,
        observed_scope=(
            row.latest_observation.observed_scope
            if row.latest_observation is not None
            else None
        ),
        creative_media_types=sorted(creative_media_types),
        creative_group_id=row.creative_group_id,
        duplicate_count=row.duplicate_count,
        similar_creative_count=row.similar_creative_count,
        duplicate_classification=row.duplicate_classification,
        duplicate_scope_note=(
            "Chỉ đếm trong phạm vi các quảng cáo hợp lệ đã lưu trong kho nội bộ."
            if row.duplicate_count is not None
            else "Chưa đủ bằng chứng trùng lặp hoặc chưa quét nhóm creative trong kho."
        ),
        estimated_spend_min=row.estimated_spend_min,
        estimated_spend_max=row.estimated_spend_max,
        estimated_reach_min=row.estimated_reach_min,
        estimated_reach_max=row.estimated_reach_max,
        estimation_context=query.filters.estimation_context,
        metric_estimates=row.metric_estimates,
        burst_index=row.burst_index,
        scaling_score=row.scaling_score,
        scoring_status=row.scoring_status,
        scoring_algorithm_version=row.scoring_algorithm_version,
        scoring_config_version=row.scoring_config_version,
        ready_to_scale_eligible=row.ready_to_scale_eligible,
        weekly_breakout_eligible=row.weekly_breakout_eligible,
        scoring_scope_note=(
            "Chỉ số Burst/Scaling được tính trực tiếp từ lịch sử snapshot hợp lệ trong kho."
            if row.burst_index is not None and row.scaling_score is not None
            else "Chưa đủ lịch sử nhiều ngày hoặc dữ liệu chưa đủ điều kiện để tính Burst/Scaling."
        ),
    )


def _with_unavailable_reasons(
    metric: AnalyticsMetric, reasons: tuple[str, ...]
) -> AnalyticsMetric:
    if metric.status == "AVAILABLE" or not reasons:
        return metric
    return metric.model_copy(update={"reason_codes": reasons})


def _missing_benchmark_reason(
    kind: str,
    *,
    row: LocalAdSearchRow,
    benchmarks: BenchmarkRegistry | None,
    now: datetime,
) -> str | None:
    if not row.country_code:
        return "missing_country_scope"
    if benchmarks is None:
        return None
    geo = f"country:{row.country_code}"
    matched = [
        item
        for item in benchmarks.benchmarks
        if (
            item.kind == kind
            and item.verified
            and item.geographic_scope == geo
            and item.platform == row.platform
            and item.valid_from <= now < item.valid_until
        )
    ]
    return None if matched else f"missing_verified_{kind}_benchmark"


def _metric_reasons_for_kind(
    *benchmark_kinds: str,
    row: LocalAdSearchRow,
    has_impressions: bool,
    benchmarks: BenchmarkRegistry | None,
    now: datetime,
) -> tuple[str, ...]:
    reasons: list[str] = []
    if not has_impressions:
        reasons.append("missing_impressions_evidence")
    for kind in benchmark_kinds:
        missing = _missing_benchmark_reason(kind, row=row, benchmarks=benchmarks, now=now)
        if missing and missing not in reasons:
            reasons.append(missing)
    if not reasons:
        reasons.append("analytics_not_yet_computed")
    return tuple(reasons)


def _row_analytics(
    row: LocalAdSearchRow,
    *,
    benchmarks: BenchmarkRegistry | None = None,
) -> AdAnalytics:
    analytics = (
        AdAnalytics.model_validate(row.analytics_payload)
        if row.analytics_payload is not None
        else AdAnalytics()
    )
    now = _utc_now()
    has_impressions = (
        row.impressions_min is not None or row.impressions_max is not None
    )
    updates: dict[str, object] = {}

    if row.analytics_payload is None:
        spend_reasons = _metric_reasons_for_kind(
            "cpm", row=row, has_impressions=has_impressions, benchmarks=benchmarks, now=now
        )
        reach_reasons = _metric_reasons_for_kind(
            "frequency", row=row, has_impressions=has_impressions, benchmarks=benchmarks, now=now
        )
        imp_reasons = (
            ("analytics_not_yet_computed",)
            if has_impressions
            else ("missing_impressions_evidence",)
        )
        updates["estimated_metrics"] = EstimatedMetrics(
            estimated_total_spend=_with_unavailable_reasons(
                analytics.estimated_metrics.estimated_total_spend, spend_reasons
            ),
            estimated_daily_spend=_with_unavailable_reasons(
                analytics.estimated_metrics.estimated_daily_spend, spend_reasons
            ),
            estimated_impressions=_with_unavailable_reasons(
                analytics.estimated_metrics.estimated_impressions, imp_reasons
            ),
            estimated_reach=_with_unavailable_reasons(
                analytics.estimated_metrics.estimated_reach, reach_reasons
            ),
            estimated_frequency=_with_unavailable_reasons(
                analytics.estimated_metrics.estimated_frequency, reach_reasons
            ),
        )
        cost_reach_reasons = _metric_reasons_for_kind(
            "cpm", "frequency", row=row, has_impressions=has_impressions, benchmarks=benchmarks, now=now
        )
        cpc_reasons = _metric_reasons_for_kind(
            "cpm", "ctr", row=row, has_impressions=has_impressions, benchmarks=benchmarks, now=now
        )
        cp_conv_reasons = _metric_reasons_for_kind(
            "cpm",
            "frequency",
            "conversation_rate",
            row=row,
            has_impressions=has_impressions,
            benchmarks=benchmarks,
            now=now,
        )
        updates["cost_metrics"] = CostMetrics(
            estimated_cpm=_with_unavailable_reasons(
                analytics.cost_metrics.estimated_cpm, spend_reasons
            ),
            estimated_cost_per_reach=_with_unavailable_reasons(
                analytics.cost_metrics.estimated_cost_per_reach, cost_reach_reasons
            ),
            estimated_cost_per_1000_reach=_with_unavailable_reasons(
                analytics.cost_metrics.estimated_cost_per_1000_reach, cost_reach_reasons
            ),
            estimated_cpc=_with_unavailable_reasons(
                analytics.cost_metrics.estimated_cpc, cpc_reasons
            ),
            estimated_cost_per_conversation=_with_unavailable_reasons(
                analytics.cost_metrics.estimated_cost_per_conversation, cp_conv_reasons
            ),
        )
        ctr_reasons = _metric_reasons_for_kind(
            "ctr", row=row, has_impressions=has_impressions, benchmarks=benchmarks, now=now
        )
        conv_reasons = _metric_reasons_for_kind(
            "frequency",
            "conversation_rate",
            row=row,
            has_impressions=has_impressions,
            benchmarks=benchmarks,
            now=now,
        )
        updates["performance_metrics"] = PerformanceMetrics(
            estimated_ctr=_with_unavailable_reasons(
                analytics.performance_metrics.estimated_ctr, ctr_reasons
            ),
            estimated_clicks=_with_unavailable_reasons(
                analytics.performance_metrics.estimated_clicks, ctr_reasons
            ),
            estimated_conversations=_with_unavailable_reasons(
                analytics.performance_metrics.estimated_conversations, conv_reasons
            ),
            estimated_conversation_rate=_with_unavailable_reasons(
                analytics.performance_metrics.estimated_conversation_rate, conv_reasons
            ),
        )

    for name in ("burst_index", "scaling_score"):
        value = getattr(row, name)
        if value is not None:
            updates[name] = exact_metric(
                Decimal(str(value)),
                unit="score_0_100",
                reference=f"authorized_score:{row.id}:{row.scoring_algorithm_version}:{row.scoring_config_version}",
                methodology="Persisted valid TASK 10 score from authorized history; not advertising ROI.",
            )
        elif row.score_eligibility_reasons:
            updates[name] = _with_unavailable_reasons(
                getattr(analytics, name),
                tuple(row.score_eligibility_reasons),
            )

    updates["duplicate_statistics"] = DuplicateStatistics(
        duplicate_count=row.duplicate_count,
        similar_creative_count=row.similar_creative_count,
        classification=row.duplicate_classification,
        status="AVAILABLE" if row.duplicate_count is not None else "INSUFFICIENT_DATA",
        reason_codes=()
        if row.duplicate_count is not None
        else ("missing_duplicate_evidence",),
    )
    if (
        row.analytics_payload is None
        and (row.burst_index is not None or row.scaling_score is not None)
    ):
        updates["data_quality"] = "PARTIAL"
    return analytics.model_copy(update=updates)


async def load_authorized_stored_ad(
    *,
    platform: str,
    library_id: str,
    policies: SourcePolicyRegistry,
    benchmarks: BenchmarkRegistry,
    session_factory: SessionFactory = session_transaction,
) -> LocalSearchAd:
    """Hydrate one display-authorized local ad with unified 15-metric analytics."""
    permitted = policies.displayable_providers()
    if not permitted:
        raise NotFoundError()
    now = _utc_now()
    scoring = _default_scoring_config()
    async with session_factory() as session:
        rows = await FavoriteAdHydrationRepository(session).hydrate_authorized_ads(
            platform_library_pairs=[(platform, library_id)],
            permitted_providers=permitted,
            provider_allowed_countries=policies.allowed_countries_by_provider(),
            evaluated_at=now,
            analytics_benchmark_fingerprint=benchmarks.fingerprint,
            scoring_algorithm_version=scoring.algorithm_version,
            scoring_config_version=scoring.config_version,
        )
        if not rows:
            return await _load_publication(session, platform, library_id, policies, now)
        reach_history = (
            await AdDetailRepository(session).reach_history(rows[0].id, providers=permitted)
            if rows else []
        )
    ad = row_to_local_search_ad(
        rows[0],
        policy_registry=policies,
        query=LocalSearchQuery(page_size=1),
        benchmarks=benchmarks,
    )
    return ad.model_copy(update={"reach_history": reach_history})


async def _load_publication(
    session: AsyncSession, platform: str, library_id: str, policies: SourcePolicyRegistry, now: datetime,
) -> LocalSearchAd:
    publications = (
        (provider, grant) for provider in policies.displayable_providers()
        for grant in policies.get(provider).published_details
        if (grant.platform, grant.library_id) == (platform, library_id)
    )
    for provider, grant in publications:
        observation = await AdDetailRepository(session).published_observation(
            provider=provider, now=now, **grant.model_dump(),
        )
        if observation is None:
            continue
        metadata = observation.source_metadata or {}
        facts = metadata.get("ad_transparency")
        if not facts or not metadata.get("details_checked_at"):
            continue
        return LocalSearchAd.model_validate({
            **facts, "platform": platform, "library_id": library_id, "page_id": grant.page_id,
            "provider": provider, "providers": [provider], "advertisement_id": observation.advertisement_id,
            "country_code": grant.country, "first_seen_at": observation.observed_at,
            "last_seen_at": observation.observed_at, "status": "unknown",
            "details_checked_at": metadata["details_checked_at"],
        })
    raise NotFoundError()


def _build_relevance_score(
    *, row: LocalAdSearchRow, primary_provider: str, query: LocalSearchQuery
) -> RelevanceScore:
    assert query.keyword is not None
    normalized_ad = NormalizedAd(
        provider=primary_provider,
        library_id=row.library_id,
        page_id=row.page_id,
        page_name=row.page_name,
        title=row.title,
        body=row.body,
        description=row.description,
    )
    text_score = score_ad(normalized_ad, query.keyword, query.mode)
    return text_score


def _is_timeout_db_error(exc: SQLAlchemyError) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate == "57014":  # PostgreSQL query_canceled (statement_timeout)
        return True
    name = type(orig).__name__ if orig is not None else type(exc).__name__
    return "QueryCanceled" in name or "Timeout" in name
