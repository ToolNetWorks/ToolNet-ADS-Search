"""Customer submissions with server-owned quota gates for local-first search."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.exceptions import ToolNetError
from backend.app.core.logging import get_logger
from backend.app.providers.usage import count_provider_requests
from backend.app.repositories.discovery import DiscoveryTelemetryRepository
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.analytics.history.tracking import TrackingRefreshService
from backend.app.services.auth.rate_limit import (
    PostgresRateLimiter,
    RateLimitPolicy,
)
from backend.app.services.collector.exceptions import SourceStorageDeniedError
from backend.app.services.collector.schemas import IngestAdsRequest
from backend.app.services.search.detail_refresh import detail_refresh_lease
from backend.app.services.search.enrichment import merge_official_ad, missing_groups
from backend.app.services.search.exceptions import InvalidPaginationError
from backend.app.services.search.local import load_authorized_stored_ad
from backend.app.services.search.local_schemas import (
    AdDetailEnrichmentResponse,
    LocalFirstSearchRequest,
    LocalFirstSearchResponse,
    LocalSearchAd,
    LocalSearchQuery,
    UpstreamAccessContext,
)
from backend.app.services.search.orchestration import (
    LocalFirstSearchOrchestrator,
    overlay_display_detail,
    storage_records,
)
from backend.app.services.search.parallel import ParallelSearchState
from backend.app.services.search.schemas import AdDetailsQuery, PageAdsQuery, SearchAd
from backend.app.services.subscriptions import SubscriptionService
from backend.app.services.subscriptions.exceptions import (
    UpstreamRefreshQuotaExceededError,
)

logger = get_logger(__name__)


def search_submission_identity(
    actor: AuthenticatedActor, query: LocalSearchQuery, idempotency_key: str,
) -> tuple[str, str]:
    """Identify one customer's submitted query and one specific cursor page.

    The fingerprint is cursor-free so strategy/relevance stay stable across
    pages.  The quota key includes the page cursor so Load More consumes its own
    reservation while a retry of the same page replays idempotently.
    """
    first_page = query.model_copy(update={"cursor": None})
    fingerprint = hashlib.sha256(first_page.model_dump_json().encode()).hexdigest()
    page_token = hashlib.sha256((query.cursor or "first").encode()).hexdigest()
    key = hashlib.sha256(
        f"{actor.user_id}:{idempotency_key}:{fingerprint}:{page_token}".encode()
    ).hexdigest()
    return fingerprint, key


class CustomerSearchService:
    def __init__(
        self,
        orchestrator: LocalFirstSearchOrchestrator,
        subscriptions: SubscriptionService,
        rate_limiter: PostgresRateLimiter,
        tracking: TrackingRefreshService | None = None,
        defer_telemetry: Callable | None = None,
    ) -> None:
        self.orchestrator = orchestrator
        self.subscriptions = subscriptions
        self.rate_limiter = rate_limiter
        self.tracking = tracking
        self._defer_telemetry = defer_telemetry

    async def _refresh_tracking_best_effort(self) -> None:
        if self.tracking is None:
            return
        try:
            await self.tracking.run_once()
        except (ToolNetError, SQLAlchemyError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
            logger.warning("post_ingest_tracking_refresh_failed", error=type(exc).__name__)

    async def _record_search_telemetry_best_effort(
        self,
        *,
        local_served: int = 0,
        gateway_served: int = 0,
    ) -> None:
        if self._defer_telemetry is not None:
            self._defer_telemetry(self._write_search_telemetry, local_served, gateway_served)
            return
        await self._write_search_telemetry(local_served, gateway_served)

    async def _write_search_telemetry(self, local_served: int, gateway_served: int) -> None:
        session_factory = getattr(self.orchestrator.local_service, "_session_factory", None)
        if session_factory is None:
            return
        now = datetime.now(UTC)
        try:
            async with session_factory() as session:
                await DiscoveryTelemetryRepository(session).increment_daily_counters(
                    day_utc=now.date(),
                    local_search_served=local_served,
                    gateway_search_served=gateway_served,
                    now=now,
                )
        except (SQLAlchemyError, AttributeError, TypeError, ValueError, RuntimeError, OSError) as exc:
            logger.debug("search_telemetry_record_skipped", error=type(exc).__name__)

    async def search(
        self,
        actor: AuthenticatedActor,
        query: LocalSearchQuery,
        *,
        idempotency_key: str,
        charge_search_unit: bool = True,
    ) -> LocalFirstSearchResponse:
        fingerprint, submission_key = search_submission_identity(actor, query, idempotency_key)
        charged = None
        duplicate_replayed = False
        if charge_search_unit:
            charged = await self.subscriptions.consume_customer_quota(
                actor, operation_kind="search", idempotency_key=submission_key, reserve_search=True
            )
            duplicate_replayed = bool(getattr(charged, "duplicate_replayed", False))

        token = getattr(charged, "reservation_id", None)
        success = False
        try:
            with count_provider_requests() as calls:
                result = await self._submitted_search(actor, query, submission_key, fingerprint,
                    duplicate_replayed, getattr(charged, "uses_cycle", False))
            if calls:
                result = result.model_copy(update={"meta_official_requests_made": calls["meta_official"],
                                                   "crawl_ads_requests_made": calls["crawl_ads"],
                                                   "gateway_requests_made": calls["gateway"]})

            success = not result.upstream_status.startswith("failed_") and (
                result.returned_count > 0 or result.upstream_status not in {
                    "skipped_budget_exhausted", "skipped_daily_gateway_budget",
                }
            )
            return result
        finally:
            if token is not None:
                await self.subscriptions.finish_search(token, success=success)

    @staticmethod
    def _decode_parallel_state(query: LocalSearchQuery) -> ParallelSearchState | None:
        """Decode a parallel cursor and reject malformed opaque pagination state."""
        if query.cursor is None or not query.cursor.startswith("parallel.v1."):
            return None
        state = ParallelSearchState.decode_cursor(query.cursor)
        if state is None:
            raise InvalidPaginationError()
        return state

    async def _submitted_search(
        self, actor: AuthenticatedActor, query: LocalSearchQuery, submission_key: str,
        fingerprint: str, duplicate_replayed: bool, uses_cycle: bool,
    ) -> LocalFirstSearchResponse:
        parallel_state = self._decode_parallel_state(query)
        local_query = (
            query.model_copy(update={"cursor": parallel_state.local_cursor})
            if parallel_state is not None
            else query
        )
        local = await self.orchestrator.local_service.search(local_query, execution_mode="auto")
        if duplicate_replayed and query.keyword is None:
            await self._record_search_telemetry_best_effort(local_served=1)
            return local.model_copy(update={"upstream_status": "skipped_duplicate_submission"})

        if query.keyword is None and (
            query.filters.page_id or query.filters.fanpage_name or query.filters.domain
        ):
            supplemented = await self._supplement_targeted_filter(
                actor=actor,
                query=query,
                local=local,
                submission_key=submission_key,
                fingerprint=fingerprint, uses_cycle=uses_cycle,
            )
            await self._record_search_telemetry_best_effort(
                local_served=0 if supplemented.upstream_attempted and supplemented.upstream_status == "succeeded" else 1,
                gateway_served=supplemented.gateway_requests_made,
            )
            return supplemented

        return await self._evaluate_and_supplement(
            actor=actor,
            query=query,
            local=local,
            submission_key=submission_key,
            fingerprint=fingerprint, uses_cycle=uses_cycle, cache_only=duplicate_replayed,
        )

    async def supplement_after_recognition(
        self,
        actor: AuthenticatedActor,
        *,
        query: LocalSearchQuery,
        local_response: LocalFirstSearchResponse,
        idempotency_key: str,
    ) -> LocalFirstSearchResponse:
        """Supplement insufficient Neon matches for an AI/URL-recognized product query."""
        fingerprint = hashlib.sha256(query.model_dump_json().encode()).hexdigest()
        submission_key = hashlib.sha256(
            f"recog:{actor.user_id}:{idempotency_key}:{fingerprint}".encode()
        ).hexdigest()
        return await self._evaluate_and_supplement(
            actor=actor,
            query=query,
            local=local_response,
            submission_key=submission_key,
            fingerprint=fingerprint,
        )

    async def _evaluate_and_supplement(
        self,
        *,
        actor: AuthenticatedActor,
        query: LocalSearchQuery,
        local: LocalFirstSearchResponse,
        submission_key: str,
        fingerprint: str,
        uses_cycle: bool = False,
        cache_only: bool = False,
    ) -> LocalFirstSearchResponse:
        # The parallel cursor is opaque to local search. Decode it once, keep the
        # original query for strategy evaluation, and pass explicit state onward.
        parallel_state = self._decode_parallel_state(query)
        request = LocalFirstSearchRequest(
            query=query,
            execution_mode="auto",
            idempotency_key=f"{actor.tenant_id}:{submission_key}",
            upstream_access=UpstreamAccessContext(
                authorized=True,
                remaining_customer_budget=1,
                # Gateway owns current provider quota and rejects exhausted requests.
                provider_quota_available=True,
                max_upstream_pages=1,
                actor_scope=str(actor.tenant_id),
            ),
        )
        decision = self.orchestrator.strategy.evaluate(
            request=request,
            local_response=local,
            settings=self.orchestrator.settings,
            has_search_service=self.orchestrator.search_service is not None,
            has_collector_service=self.orchestrator.collector_service is not None,
            is_parallel_page=parallel_state is not None,
        )
        if not decision.should_call_upstream:
            await self._record_search_telemetry_best_effort(local_served=1)
            return local.model_copy(update={"upstream_status": decision.block_reason})

        # Parallel pages own per-provider cursors; the Gateway cursor cache must
        # not replay an earlier page while a multi-source Load More is in flight.
        cached = (
            None
            if parallel_state is not None
            else await self.orchestrator.cached_search(request, local)
        )
        if isinstance(cached, LocalFirstSearchResponse):
            await self._record_search_telemetry_best_effort(gateway_served=cached.gateway_requests_made)
            return cached
        if cache_only:
            await self._record_search_telemetry_best_effort(local_served=1)
            return local.model_copy(update={"upstream_status": "skipped_duplicate_submission"})
        if uses_cycle:
            result = await self.orchestrator.search(
                request, local_result=local, gateway_query=cached, parallel_state=parallel_state,
            )
            await self._record_search_telemetry_best_effort(gateway_served=result.gateway_requests_made)
            return result

        # Coalesce equivalent submissions for one minute, including concurrent users
        # within the same tenant. The persistent quota reservation survives restarts.
        # Each cursor page is its own submission so Load More is never replayed.
        now = datetime.now(UTC)
        page_token = hashlib.sha256((query.cursor or "first").encode()).hexdigest()[:16]
        reservation_key = (
            f"search:{fingerprint}:{page_token}:{int(now.timestamp()) // 60}"
        )
        try:
            reservation = await self.subscriptions.consume_customer_quota(
                actor,
                operation_kind="upstream_refresh",
                idempotency_key=reservation_key,
                provider_name=query.provider,
            )
        except UpstreamRefreshQuotaExceededError:
            await self._record_search_telemetry_best_effort(local_served=1)
            return local.model_copy(update={"upstream_status": "skipped_budget_exhausted"})
        if reservation.duplicate_replayed:
            await self._record_search_telemetry_best_effort(local_served=1)
            return local.model_copy(update={"upstream_status": "skipped_duplicate_submission"})
        entitlement = await self.subscriptions.resolve_entitlements(actor.tenant_id)
        is_acceptance_admin = (
            actor.role == "admin"
            and entitlement.subscription_status == "active"
            and entitlement.plan_code == "acceptance"
        )
        if not is_acceptance_admin:
            budget = await self.rate_limiter.check_and_consume(
                policy=RateLimitPolicy(
                    scope_prefix="ads_gateway_daily",
                    limit=self.orchestrator.settings.ads_daily_request_limit,
                    window_seconds=86400,
                ),
                subject_key="all_customer_searches",
                now=now,
            )
            if not budget.allowed:
                await self._record_search_telemetry_best_effort(local_served=1)
                return local.model_copy(update={"upstream_status": "skipped_daily_gateway_budget"})
        result = await self.orchestrator.search(
            request, local_result=local, gateway_query=cached, parallel_state=parallel_state,
        )
        if result.upstream_attempted:
            await self.subscriptions.consume_customer_quota(
                actor,
                operation_kind="upstream_refresh",
                idempotency_key=f"attempt:{reservation_key}",
                units=0,
                upstream_requests_made=1,
                provider_name=query.provider,
            )
        await self._record_search_telemetry_best_effort(
            local_served=1 if not result.upstream_attempted else 0,
            gateway_served=result.gateway_requests_made,
        )
        return result

    async def _supplement_targeted_filter(
        self,
        *,
        actor: AuthenticatedActor,
        query: LocalSearchQuery,
        local: LocalFirstSearchResponse,
        submission_key: str,
        fingerprint: str,
        uses_cycle: bool = False,
    ) -> LocalFirstSearchResponse:
        """Supplement Neon via Gateway for explicit Fanpage / Domain searches without keyword."""
        settings = self.orchestrator.settings
        search_service = self.orchestrator.search_service
        collector_service = self.orchestrator.collector_service
        is_sufficient = (
            local.coverage_status == "partial_observed"
            and local.freshness_status == "fresh"
        )
        if is_sufficient:
            return local.model_copy(update={"upstream_status": "skipped_local_sufficient"})
        if (
            not settings.ads_live_requests_enabled
            or not settings.collector_enabled
            or search_service is None
            or collector_service is None
        ):
            return local.model_copy(update={"upstream_status": "skipped_upstream_disabled"})

        target_keyword = query.filters.fanpage_name or query.filters.domain
        if query.filters.page_id is None and not target_keyword:
            return local

        if not (query.filters.page_id and query.filters.page_id.isdigit()):
            derived_keyword = target_keyword or query.filters.page_id
            if not derived_keyword:
                return local
            return await self._evaluate_and_supplement(
                actor=actor, query=query.model_copy(update={"keyword": derived_keyword}),
                local=local, submission_key=submission_key, fingerprint=fingerprint, uses_cycle=uses_cycle,
            )

        page_query = PageAdsQuery(
            provider="auto", page_id=query.filters.page_id, country=query.filters.country or settings.default_country,
            page_size=min(query.page_size, 10),
        )
        try:
            cached = await search_service.cached_page(page_query)
        except ToolNetError as exc:
            return local.model_copy(update={"upstream_status": f"failed_{exc.code.lower()}", "partial_result": True})
        if cached is not None and cached.data.items:
            return await self.orchestrator.merge_page_results(
                query, local, cached, submission_key, page_id=query.filters.page_id,
            )

        now = datetime.now(UTC)
        reservation_key = f"target-filter:{fingerprint}:{int(now.timestamp()) // 60}"
        if not uses_cycle:
            try:
                reservation = await self.subscriptions.consume_customer_quota(
                    actor,
                    operation_kind="upstream_refresh",
                    idempotency_key=reservation_key,
                    provider_name=query.provider,
                )
            except UpstreamRefreshQuotaExceededError:
                return local.model_copy(update={"upstream_status": "skipped_budget_exhausted"})
            if reservation.duplicate_replayed:
                return local.model_copy(update={"upstream_status": "skipped_duplicate_submission"})

            budget = await self.rate_limiter.check_and_consume(
                policy=RateLimitPolicy(
                    scope_prefix="ads_gateway_daily",
                    limit=settings.ads_daily_request_limit,
                    window_seconds=86400,
                ),
                subject_key="all_customer_searches",
                now=now,
            )
            if not budget.allowed:
                return local.model_copy(update={"upstream_status": "skipped_daily_gateway_budget"})

        try:
            page_resp = await search_service.get_page_ads(page_query)
            result = await self.orchestrator.merge_page_results(
                query, local, page_resp, submission_key, page_id=query.filters.page_id,
            )
        except ToolNetError as exc:
            if not uses_cycle:
                await self.subscriptions.consume_customer_quota(
                    actor,
                    operation_kind="upstream_refresh",
                    idempotency_key=f"attempt:{reservation_key}",
                    units=0,
                    upstream_requests_made=1,
                    provider_name=query.provider,
                )
            return local.model_copy(
                update={
                    "upstream_attempted": True,
                    "upstream_status": f"failed_{exc.code.lower()}",
                    "partial_result": local.returned_count > 0,
                    "gateway_requests_made": 1,
                }
            )

        if not uses_cycle:
            await self.subscriptions.consume_customer_quota(
                actor,
                operation_kind="upstream_refresh",
                idempotency_key=f"attempt:{reservation_key}",
                units=0,
                upstream_requests_made=1,
                provider_name=query.provider,
            )
        return result

    async def enrich_ad_detail(
        self,
        actor: AuthenticatedActor,
        *,
        library_id: str,
        platform: str = "meta",
        source: Literal["auto", "details", "page"] = "auto",
        cache_only: bool = False,
        idempotency_key: str,
    ) -> AdDetailEnrichmentResponse:
        local = self.orchestrator.local_service
        current_ad = await load_authorized_stored_ad(
            platform=platform, library_id=library_id, policies=local.policy_registry,
            benchmarks=local.benchmarks, session_factory=local._session_factory,
            status_freshness_seconds=local.settings.local_search_freshness_seconds,
        )
        policy = local.policy_registry.get(current_ad.provider)
        if policy.allowed_countries is not None and current_ad.country_code not in policy.allowed_countries and any(
            (grant.platform, grant.library_id, grant.page_id, grant.country)
            == (platform, library_id, current_ad.page_id, current_ad.country_code) for grant in policy.published_details
        ):
            return AdDetailEnrichmentResponse(ad=current_ad, enrichment_attempted=False,
                enrichment_status="published_details", message="Đang hiển thị dữ liệu minh bạch đã công bố.")
        ttl = min(86400, self.orchestrator.settings.local_search_freshness_seconds)
        if not current_ad.page_id or not current_ad.page_id.isascii() or not current_ad.page_id.isdigit() or not library_id.isdigit():
            return AdDetailEnrichmentResponse(ad=current_ad, enrichment_attempted=False,
                enrichment_status="missing_identity", message="Đang hiển thị thông tin quảng cáo đã lưu.")
        checked_at = datetime.fromisoformat(current_ad.details_checked_at) if current_ad.details_checked_at else None
        recent = checked_at is not None and 0 <= (datetime.now(UTC) - checked_at).total_seconds() < ttl
        if not missing_groups(current_ad) or (recent and current_ad.detail_contract == "unified-ad-v2"):
            return AdDetailEnrichmentResponse(
                ad=current_ad, enrichment_attempted=False, enrichment_status="cached_details",
                message="Đang hiển thị chi tiết quảng cáo đã lưu.",
            )
        async with detail_refresh_lease(
            local._session_factory, platform=platform, library_id=library_id, ttl=ttl,
        ) as lease:
            if not lease.acquired:
                return AdDetailEnrichmentResponse(
                    ad=current_ad, enrichment_attempted=False, enrichment_status="refresh_pending_or_cooldown",
                    message="Chi tiết đang được cập nhật hoặc vừa được kiểm tra; dùng dữ liệu hiện có.",
                )
            with count_provider_requests() as calls:
                response = await self._enrich_ad_detail_once(
                    actor, current_ad=current_ad, platform=platform,
                    source=source, cache_only=cache_only, idempotency_key=idempotency_key,
                )
            response = response.model_copy(update={"gateway_requests_made": calls["gateway"],
                                                   "crawl_ads_requests_made": calls["crawl_ads"]})
            lease.succeeded = response.enrichment_status in {"succeeded_details", "no_additional_detail", "succeeded_temporary"}
            return response

    async def _enrich_ad_detail_once(
        self,
        actor: AuthenticatedActor,
        *,
        current_ad: LocalSearchAd,
        platform: str = "meta",
        source: Literal["auto", "details", "page"] = "auto",
        cache_only: bool = False,
        idempotency_key: str,
    ) -> AdDetailEnrichmentResponse:
        """Bounded single-ad Gateway Details/Page enrichment respecting quota & policies."""
        local_service = self.orchestrator.local_service
        library_id = current_ad.library_id
        search_service = self.orchestrator.search_service
        collector_service = self.orchestrator.collector_service
        settings = self.orchestrator.settings
        if (
            not settings.collector_enabled
            or search_service is None
            or collector_service is None
        ):
            return AdDetailEnrichmentResponse(
                ad=current_ad,
                enrichment_attempted=False,
                enrichment_status="skipped_upstream_disabled",
                gateway_requests_made=0,
                message="Tạm thời chưa thể cập nhật chi tiết quảng cáo.",
            )
        if current_ad.page_id is None:
            return AdDetailEnrichmentResponse(
                ad=current_ad,
                enrichment_attempted=False,
                enrichment_status="skipped_missing_page_id",
                gateway_requests_made=0,
                message="Chưa đủ thông tin để cập nhật chi tiết quảng cáo.",
            )

        submission_key = hashlib.sha256(
            f"enrich:{actor.user_id}:{idempotency_key}:{platform}:{library_id}:{source}".encode()
        ).hexdigest()
        country = current_ad.country_code or settings.default_country
        provider = "toolzerhub" if ("meta_official" in current_ad.providers or current_ad.provider == "meta_official"
                                    or "meta_official" in current_ad.field_sources.values()) else "auto"
        details_query = AdDetailsQuery(provider=provider, library_id=library_id, page_id=current_ad.page_id, country=country)
        page_query = PageAdsQuery(provider=provider, page_id=current_ad.page_id, country=country, page_size=10)
        calls = 1
        fresh_request = False
        try:
            if source == "page":
                page = await search_service.cached_page(page_query)
                detail = None
            else:
                detail = await search_service.cached_details(details_query)
                page = None
            if detail is None and page is None:
                if cache_only:
                    return AdDetailEnrichmentResponse(
                        ad=current_ad, enrichment_attempted=True, gateway_requests_made=calls,
                        enrichment_status="cache_miss", message="Đang hiển thị dữ liệu quảng cáo đã lưu.",
                    )
                if not settings.ads_live_requests_enabled:
                    return AdDetailEnrichmentResponse(ad=current_ad, enrichment_attempted=True,
                        gateway_requests_made=calls, enrichment_status="skipped_upstream_disabled",
                        message="Đang hiển thị dữ liệu quảng cáo đã lưu.")
                grant = local_service.policy_registry.get(provider)
                if provider != "auto" and (
                    not (grant.allow_display or grant.storage_right == "storable")
                    or grant.permission_status.casefold() in {"denied", "revoked", "expired", "unverified", "unknown", "suspended"}
                    or (grant.allowed_countries is not None and country not in grant.allowed_countries)
                ):
                    return AdDetailEnrichmentResponse(ad=current_ad, enrichment_attempted=True,
                        gateway_requests_made=calls, enrichment_status="skipped_source_permission",
                        message="Đang hiển thị dữ liệu quảng cáo đã lưu.")
                if not await self._detail_refresh_allowed(actor, submission_key, provider):
                    return AdDetailEnrichmentResponse(ad=current_ad, enrichment_attempted=True,
                        gateway_requests_made=calls, enrichment_status="skipped_budget_exhausted",
                        message="Đang hiển thị thông tin quảng cáo đã lưu.")
                fresh_request = True
                calls += 1
                if source == "page":
                    page = await search_service.get_page_ads(page_query)
                else:
                    detail = await search_service.get_ad_details(details_query)
            page_items = page.data.items if page else []
            items = [SearchAd.model_validate(detail.data.model_dump())] if detail else page_items
            matched = next((ad for ad in items if ad.library_id == library_id and ad.page_id == current_ad.page_id), None)
            if matched is None:
                return AdDetailEnrichmentResponse(ad=current_ad, enrichment_attempted=True, gateway_requests_made=calls,
                    enrichment_status="no_matching_detail", message="Đang hiển thị thông tin quảng cáo đã lưu.")
            incoming_sources = set(matched.data_sources) or {matched.provider}
            if (provider != "auto" or "crawl_ads" in incoming_sources
                    or "crawl_ads" in current_ad.providers or current_ad.provider == "crawl_ads"):
                # Only persist fields the supplemental source actually adds.
                # Existing Meta facts keep their original owner and expiry.
                matched = SearchAd.model_validate(merge_official_ad(current_ad, matched).model_dump())
            policy = local_service.policy_registry
            cache = detail.cache if detail else page.cache if page else None
            saved = False
            for part in storage_records(matched, policy.storable_providers()):
                if part.provider not in incoming_sources:
                    continue
                if provider != "auto" and part.provider != provider:
                    continue
                try:
                    policy.require_storable(part.provider, country_code=country)
                except SourceStorageDeniedError:
                    continue
                result = await collector_service.ingest_ads(IngestAdsRequest(
                    ads=[part], provider=part.provider, platform=platform, operation="ad_details_enrichment",
                    country_code=current_ad.country_code, cache_state=cache,
                    idempotency_key=f"enrich:{submission_key}:{part.provider}",
                ))
                saved = saved or not result.counts.records_failed
            temporary = []
            for part in storage_records(matched, policy.displayable_providers() - policy.storable_providers()):
                if provider != "auto" and part.provider != provider:
                    continue
                grant = policy.get(part.provider)
                if grant.allowed_countries is None or country in grant.allowed_countries:
                    temporary.append((part, grant))
            if not saved and not temporary:
                return AdDetailEnrichmentResponse(ad=current_ad, enrichment_attempted=True, gateway_requests_made=calls,
                    enrichment_status="no_additional_detail" if matched.provider != provider and provider != "auto" else "no_storable_detail",
                    message="Đang hiển thị thông tin quảng cáo đã lưu.")
        except ToolNetError as exc:
            return AdDetailEnrichmentResponse(ad=current_ad, enrichment_attempted=True, gateway_requests_made=calls,
                enrichment_status=f"failed_{exc.code.lower()}", message="Chưa thể bổ sung chi tiết quảng cáo.")
        finally:
            if fresh_request:
                await self.subscriptions.consume_customer_quota(actor, operation_kind="upstream_refresh",
                    idempotency_key=f"attempt:{submission_key}", units=0, upstream_requests_made=1,
                    provider_name="gateway")
        refreshed = current_ad
        if saved:
            refreshed = await load_authorized_stored_ad(platform=platform, library_id=library_id,
                policies=policy, benchmarks=local_service.benchmarks, session_factory=local_service._session_factory,
                status_freshness_seconds=local_service.settings.local_search_freshness_seconds)
        for part, grant in temporary:
            refreshed = overlay_display_detail(refreshed, part, grant)
        return AdDetailEnrichmentResponse(ad=refreshed, enrichment_attempted=True,
            enrichment_status="succeeded_temporary" if temporary else "succeeded_details", gateway_requests_made=calls, message="Đã cập nhật chi tiết quảng cáo.")

    async def _detail_refresh_allowed(self, actor: AuthenticatedActor, submission_key: str, provider: str) -> bool:
        try:
            reservation = await self.subscriptions.consume_customer_quota(
                actor, operation_kind="upstream_refresh", idempotency_key=submission_key, provider_name=provider,
            )
        except UpstreamRefreshQuotaExceededError:
            return False
        if reservation.duplicate_replayed:
            return False
        budget = await self.rate_limiter.check_and_consume(
            policy=RateLimitPolicy(scope_prefix="ads_gateway_daily", limit=self.orchestrator.settings.ads_daily_request_limit, window_seconds=86400),
            subject_key="all_customer_searches", now=datetime.now(UTC),
        )
        return budget.allowed
