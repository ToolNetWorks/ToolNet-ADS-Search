"""Customer submissions with server-owned quota gates for local-first search."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.exceptions import ToolNetError
from backend.app.core.logging import get_logger
from backend.app.repositories.discovery import DiscoveryTelemetryRepository
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.analytics.history.tracking import TrackingRefreshService
from backend.app.services.auth.rate_limit import (
    PostgresRateLimiter,
    RateLimitPolicy,
)
from backend.app.services.collector.exceptions import SourceStorageDeniedError
from backend.app.services.collector.schemas import IngestAdsRequest, IngestSearchRequest
from backend.app.services.search.detail_refresh import detail_refresh_lease
from backend.app.services.search.local import load_authorized_stored_ad
from backend.app.services.search.local_schemas import (
    AdDetailEnrichmentResponse,
    LocalFirstSearchRequest,
    LocalFirstSearchResponse,
    LocalSearchQuery,
    UpstreamAccessContext,
)
from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
from backend.app.services.search.schemas import AdDetailsQuery, PageAdsQuery
from backend.app.services.subscriptions import SubscriptionService
from backend.app.services.subscriptions.exceptions import (
    UpstreamRefreshQuotaExceededError,
)

logger = get_logger(__name__)


def search_submission_identity(
    actor: AuthenticatedActor, query: LocalSearchQuery, idempotency_key: str,
) -> tuple[str, str]:
    """Identify one customer's submitted query across retries and cursor pages."""
    first_page = query.model_copy(update={"cursor": None})
    fingerprint = hashlib.sha256(first_page.model_dump_json().encode()).hexdigest()
    key = hashlib.sha256(f"{actor.user_id}:{idempotency_key}:{fingerprint}".encode()).hexdigest()
    return fingerprint, key


class CustomerSearchService:
    def __init__(
        self,
        orchestrator: LocalFirstSearchOrchestrator,
        subscriptions: SubscriptionService,
        rate_limiter: PostgresRateLimiter,
        tracking: TrackingRefreshService | None = None,
    ) -> None:
        self.orchestrator = orchestrator
        self.subscriptions = subscriptions
        self.rate_limiter = rate_limiter
        self.tracking = tracking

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
            result = await self._submitted_search(actor, query, submission_key, fingerprint,
                duplicate_replayed, getattr(charged, "uses_cycle", False))
            success = not result.upstream_status.startswith("failed_") and (
                result.returned_count > 0 or result.upstream_status not in {
                    "skipped_budget_exhausted", "skipped_daily_gateway_budget",
                }
            )
            return result
        finally:
            if token is not None:
                await self.subscriptions.finish_search(token, success=success)

    async def _submitted_search(
        self, actor: AuthenticatedActor, query: LocalSearchQuery, submission_key: str,
        fingerprint: str, duplicate_replayed: bool, uses_cycle: bool,
    ) -> LocalFirstSearchResponse:
        local = await self.orchestrator.local_service.search(query, execution_mode="auto")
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
        )
        if not decision.should_call_upstream:
            await self._record_search_telemetry_best_effort(local_served=1)
            return local.model_copy(update={"upstream_status": decision.block_reason})

        cached = await self.orchestrator.cached_search(request, local)
        if cached is not None and (cached.returned_count or cached.upstream_status.startswith("failed_")):
            await self._record_search_telemetry_best_effort(gateway_served=cached.gateway_requests_made)
            return cached
        if cache_only:
            await self._record_search_telemetry_best_effort(local_served=1)
            return local.model_copy(update={"upstream_status": "skipped_duplicate_submission"})
        if uses_cycle:
            result = await self.orchestrator.search(request, local_result=local)
            await self._record_search_telemetry_best_effort(gateway_served=result.gateway_requests_made)
            return result

        # Coalesce equivalent submissions for one minute, including concurrent users
        # within the same tenant. The persistent quota reservation survives restarts.
        now = datetime.now(UTC)
        reservation_key = f"search:{fingerprint}:{int(now.timestamp()) // 60}"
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
        result = await self.orchestrator.search(request, local_result=local)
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
            page_resp = await search_service.get_page_ads(
                PageAdsQuery(
                    provider="auto",
                    page_id=query.filters.page_id,
                    country=query.filters.country or settings.default_country,
                    page_size=min(query.page_size, 10),
                )
            )
            await collector_service.ingest_search_response(
                IngestSearchRequest(
                    response=page_resp,
                    platform=query.filters.platform or "meta",
                    operation="targeted_fanpage_search",
                    idempotency_key=f"target:{actor.tenant_id}:{submission_key}",
                )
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
        refreshed = await self.orchestrator.local_service.search(query, execution_mode="auto")
        return refreshed.model_copy(
            update={
                "data_source": "hybrid" if local.returned_count > 0 else "gateway",
                "upstream_attempted": True,
                "upstream_status": "succeeded",
                "partial_result": False,
                "gateway_requests_made": 1,
            }
        )

    async def enrich_ad_detail(
        self,
        actor: AuthenticatedActor,
        *,
        library_id: str,
        platform: str = "meta",
        source: Literal["auto", "details", "page"] = "auto",
        idempotency_key: str,
    ) -> AdDetailEnrichmentResponse:
        local = self.orchestrator.local_service
        current_ad = await load_authorized_stored_ad(
            platform=platform, library_id=library_id, policies=local.policy_registry,
            benchmarks=local.benchmarks, session_factory=local._session_factory,
        )
        ttl = min(86400, self.orchestrator.settings.local_search_freshness_seconds)
        if current_ad.details_checked_at:
            checked_at = datetime.fromisoformat(current_ad.details_checked_at)
            if 0 <= (datetime.now(UTC) - checked_at).total_seconds() < ttl:
                return AdDetailEnrichmentResponse(
                    ad=current_ad, enrichment_attempted=False, enrichment_status="cached_details",
                    message="Chi tiết quảng cáo đã được cập nhật gần đây.",
                )
        async with detail_refresh_lease(
            local._session_factory, platform=platform, library_id=library_id, ttl=ttl,
        ) as lease:
            if not lease.acquired:
                return AdDetailEnrichmentResponse(
                    ad=current_ad, enrichment_attempted=False, enrichment_status="refresh_pending_or_cooldown",
                    message="Chi tiết đang được cập nhật hoặc vừa được kiểm tra; dùng dữ liệu hiện có.",
                )
            response = await self._enrich_ad_detail_once(
                actor, library_id=library_id, platform=platform,
                source=source, idempotency_key=idempotency_key,
            )
            lease.succeeded = response.enrichment_status.startswith("succeeded")
            return response

    async def _enrich_ad_detail_once(
        self,
        actor: AuthenticatedActor,
        *,
        library_id: str,
        platform: str = "meta",
        source: Literal["auto", "details", "page"] = "auto",
        idempotency_key: str,
    ) -> AdDetailEnrichmentResponse:
        """Bounded single-ad Gateway Details/Page enrichment respecting quota & policies."""
        local_service = self.orchestrator.local_service
        current_ad = await load_authorized_stored_ad(
            platform=platform,
            library_id=library_id,
            policies=local_service.policy_registry,
            benchmarks=local_service.benchmarks,
            session_factory=local_service._session_factory,
        )
        search_service = self.orchestrator.search_service
        collector_service = self.orchestrator.collector_service
        settings = self.orchestrator.settings
        if (
            not settings.ads_live_requests_enabled
            or not settings.collector_enabled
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
        try:
            local_service.policy_registry.require_storable(
                current_ad.provider, country_code=current_ad.country_code
            )
        except SourceStorageDeniedError:
            return AdDetailEnrichmentResponse(
                ad=current_ad,
                enrichment_attempted=False,
                enrichment_status="skipped_source_policy",
                gateway_requests_made=0,
                message="Chính sách nguồn hiện tại không cho phép lưu dữ liệu bổ sung.",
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
        try:
            reservation = await self.subscriptions.consume_customer_quota(
                actor,
                operation_kind="upstream_refresh",
                idempotency_key=submission_key,
                provider_name=current_ad.provider,
            )
        except UpstreamRefreshQuotaExceededError:
            return AdDetailEnrichmentResponse(
                ad=current_ad,
                enrichment_attempted=False,
                enrichment_status="skipped_budget_exhausted",
                gateway_requests_made=0,
                message="Còn 0 lượt cập nhật chi tiết theo hạn mức hôm nay.",
            )
        if reservation.duplicate_replayed:
            return AdDetailEnrichmentResponse(
                ad=current_ad,
                enrichment_attempted=False,
                enrichment_status="skipped_duplicate_submission",
                gateway_requests_made=0,
                message="Chi tiết quảng cáo vừa được kiểm tra.",
            )

        now = datetime.now(UTC)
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
            return AdDetailEnrichmentResponse(
                ad=current_ad,
                enrichment_attempted=False,
                enrichment_status="skipped_daily_gateway_budget",
                gateway_requests_made=0,
                message="Dịch vụ tìm kiếm dữ liệu mới đang tạm gián đoạn.",
            )

        gateway_requests_made = 0
        try:
            if source == "page":
                page_resp = await search_service.get_page_ads(
                    PageAdsQuery(
                        # Let the ADS Gateway select the configured source; the
                        # collector validates the returned provider before storage.
                        provider="auto",
                        page_id=current_ad.page_id,
                        country=current_ad.country_code or settings.default_country,
                        page_size=10,
                    )
                )
                gateway_requests_made = 1
                await collector_service.ingest_search_response(
                    IngestSearchRequest(
                        response=page_resp,
                        platform=platform,
                        operation="page_ads_enrichment",
                        idempotency_key=f"enrich-page:{actor.tenant_id}:{submission_key}",
                    )
                )
                status = "succeeded_page"
            else:
                detail_resp = await search_service.get_ad_details(
                    AdDetailsQuery(
                        provider="auto",
                        library_id=library_id,
                        page_id=current_ad.page_id,
                        country=current_ad.country_code or settings.default_country,
                    )
                )
                gateway_requests_made = 1
                detail_ad = detail_resp.data
                if detail_ad.provider == current_ad.provider:
                    # Details can contain only transparency; retain already-known creative facts.
                    changes = {
                        key: value for key, value in detail_ad.model_dump(exclude_none=True).items()
                        if value != [] and value != {} and key != "analytics"
                    }
                    detail_ad = detail_ad.model_validate({**current_ad.model_dump(), **changes})
                await collector_service.ingest_ads(
                    IngestAdsRequest(
                        ads=[detail_ad],
                        provider=detail_resp.data.provider,
                        platform=platform,
                        operation="ad_details_enrichment",
                        cache_state=detail_resp.cache,
                        country_code=current_ad.country_code,
                        idempotency_key=f"enrich-details:{actor.tenant_id}:{submission_key}",
                    )
                )
                status = "succeeded_details"
        except ToolNetError as exc:
            await self.subscriptions.consume_customer_quota(
                actor,
                operation_kind="upstream_refresh",
                idempotency_key=f"attempt:{submission_key}",
                units=0,
                upstream_requests_made=1,
                provider_name=current_ad.provider,
            )
            return AdDetailEnrichmentResponse(
                ad=current_ad,
                enrichment_attempted=True,
                enrichment_status=f"failed_{exc.code.lower()}",
                gateway_requests_made=1,
                message="Chưa thể cập nhật chi tiết quảng cáo.",
            )

        await self.subscriptions.consume_customer_quota(
            actor,
            operation_kind="upstream_refresh",
            idempotency_key=f"attempt:{submission_key}",
            units=0,
            upstream_requests_made=gateway_requests_made,
            provider_name=current_ad.provider,
        )
        await self._refresh_tracking_best_effort()
        refreshed_ad = await load_authorized_stored_ad(
            platform=platform,
            library_id=library_id,
            policies=local_service.policy_registry,
            benchmarks=local_service.benchmarks,
            session_factory=local_service._session_factory,
        )
        return AdDetailEnrichmentResponse(
            ad=refreshed_ad,
            enrichment_attempted=True,
            enrichment_status=status,
            gateway_requests_made=gateway_requests_made,
            message="Đã cập nhật chi tiết quảng cáo.",
        )
