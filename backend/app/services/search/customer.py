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
        fingerprint = hashlib.sha256(query.model_dump_json().encode()).hexdigest()
        submission_key = hashlib.sha256(
            f"{actor.user_id}:{idempotency_key}:{fingerprint}".encode()
        ).hexdigest()
        duplicate_replayed = False
        if charge_search_unit:
            charged = await self.subscriptions.consume_customer_quota(
                actor, operation_kind="search", idempotency_key=submission_key
            )
            duplicate_replayed = bool(getattr(charged, "duplicate_replayed", False))

        local = await self.orchestrator.local_service.search(query, execution_mode="auto")
        if duplicate_replayed:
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
                fingerprint=fingerprint,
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
            fingerprint=fingerprint,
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
        result = await self.orchestrator.search(request)
        if result.upstream_attempted:
            await self.subscriptions.consume_customer_quota(
                actor,
                operation_kind="upstream_refresh",
                idempotency_key=f"attempt:{reservation_key}",
                units=0,
                upstream_requests_made=1,
                provider_name=query.provider,
            )
            if result.upstream_status == "succeeded_temporary":
                return result
            if result.upstream_status == "succeeded":
                await self._refresh_tracking_best_effort()
                gateway_result = result
                result = await self.orchestrator.local_service.search(query, execution_mode="auto")
                gateway_count = gateway_result.gateway_requests_made
                await self._record_search_telemetry_best_effort(
                    local_served=0,
                    gateway_served=gateway_count,
                )
                return result.model_copy(
                    update={
                        "data_source": gateway_result.data_source,
                        "upstream_attempted": True,
                        "upstream_status": "succeeded",
                        "partial_result": False,
                        "gateway_requests_made": gateway_count,
                        "gateway_cache_state": gateway_result.gateway_cache_state,
                        "upstream_scope_note": gateway_result.upstream_scope_note,
                    }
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

        now = datetime.now(UTC)
        reservation_key = f"target-filter:{fingerprint}:{int(now.timestamp()) // 60}"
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
            numeric_page_id = (
                query.filters.page_id
                if query.filters.page_id is not None and query.filters.page_id.isdigit()
                else None
            )
            if numeric_page_id is not None:
                page_resp = await search_service.get_page_ads(
                    PageAdsQuery(
                        provider="auto",
                        page_id=numeric_page_id,
                        country=query.filters.country or settings.default_country,
                        page_size=min(query.page_size, 25),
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
            else:
                derived_keyword = target_keyword or query.filters.page_id
                if not derived_keyword:
                    return local
                derived_query = query.model_copy(
                    update={"keyword": derived_keyword, "cursor": None}
                )
                await self.orchestrator.search(
                    LocalFirstSearchRequest(
                        query=derived_query,
                        execution_mode="auto",
                        idempotency_key=f"{actor.tenant_id}:{submission_key}",
                        upstream_access=UpstreamAccessContext(
                            authorized=True,
                            remaining_customer_budget=1,
                            provider_quota_available=True,
                            max_upstream_pages=1,
                            actor_scope=str(actor.tenant_id),
                        ),
                    )
                )
        except ToolNetError as exc:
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

        await self.subscriptions.consume_customer_quota(
            actor,
            operation_kind="upstream_refresh",
            idempotency_key=f"attempt:{reservation_key}",
            units=0,
            upstream_requests_made=1,
            provider_name=query.provider,
        )
        await self._refresh_tracking_best_effort()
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
                    message="Chi tiết đã được thu thập và còn hiệu lực trong kho Neon.",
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
                message="Chức năng cập nhật trực tiếp từ Gateway hiện đang tắt.",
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
                message="Quảng cáo thiếu Fanpage ID nên chưa thể truy vấn chi tiết từ Gateway.",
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
                message="Gói sử dụng đã hết hạn mức làm mới dữ liệu từ Gateway.",
            )
        if reservation.duplicate_replayed:
            return AdDetailEnrichmentResponse(
                ad=current_ad,
                enrichment_attempted=False,
                enrichment_status="skipped_duplicate_submission",
                gateway_requests_made=0,
                message="Yêu cầu làm mới trùng Idempotency-Key; giữ nguyên dữ liệu hiện có.",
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
                message="Hệ thống đã chạm giới hạn truy vấn Gateway trong ngày.",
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
                message=f"Gateway không trả về dữ liệu chi tiết ({exc.code}); dữ liệu trong kho vẫn được giữ nguyên.",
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
            message="Đã đồng bộ thêm dữ liệu từ Gateway và lưu vào kho Neon.",
        )
