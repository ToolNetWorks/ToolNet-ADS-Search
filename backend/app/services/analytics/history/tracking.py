"""Bounded tracking maintenance over real persisted observations; no invented scans."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from backend.app.core.exceptions import ToolNetError
from backend.app.core.logging import get_logger
from backend.app.db.health import check_search_database
from backend.app.db.session import session_transaction
from backend.app.repositories.advertisements import AdvertisementRepository
from backend.app.repositories.duplicates import DuplicateRepository
from backend.app.repositories.ingestion import CollectorJobRepository
from backend.app.repositories.scoring import ScoringRepository
from backend.app.services.analytics.duplicate.service import DuplicateDetectionService
from backend.app.services.analytics.scoring.service import AdScoringService
from backend.app.services.auth.rate_limit import PostgresRateLimiter, RateLimitPolicy
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.collector.synchronization import (
    AdsSynchronizationService,
    SyncRequest,
)
from backend.app.services.search.local_schemas import UpstreamAccessContext

logger = get_logger(__name__)

# Tracking is a worker-owned operation, not a customer request.  This minimal
# actor is intentionally not used for entitlement metering; the Gateway and
# worker budget guards remain authoritative for upstream quota.


class TrackingRefreshService:
    def __init__(
        self,
        policies: SourcePolicyRegistry,
        scoring: AdScoringService,
        duplicate_service: DuplicateDetectionService | None = None,
        synchronization: AdsSynchronizationService | None = None,
    ) -> None:
        self.policies = policies
        self.scoring = scoring
        self.duplicate_service = duplicate_service or DuplicateDetectionService(
            settings=scoring.settings,
            policy_registry=policies,
            session_factory=session_transaction,
        )
        self.synchronization = synchronization
        self.rate_limiter = PostgresRateLimiter(session_factory=session_transaction)

    async def _refresh_due_pages(self, now: datetime) -> dict[str, int | str]:
        """Refresh stale known Pages only when automatic sync is explicitly enabled."""

        settings = self.scoring.settings
        if self.synchronization is None:
            return {
                "refresh_status": "not_configured",
                "refresh_requests": 0,
                "tracked_ads": 0,
            }
        if not settings.ads_sync_enabled or not settings.ads_sync_auto_enabled:
            return {
                "refresh_status": "disabled",
                "refresh_requests": 0,
                "tracked_ads": 0,
            }
        if (
            not settings.ads_live_requests_enabled
            or not settings.collector_live_requests_enabled
        ):
            return {
                "refresh_status": "live_requests_disabled",
                "refresh_requests": 0,
                "tracked_ads": 0,
            }

        # Direct archive records are reused until expiry; this Gateway-only
        # worker must never refetch Meta Official through a second transport.
        permitted = self.policies.storable_providers() - {"meta_official", "crawl_ads"}
        if not permitted:
            return {
                "refresh_status": "blocked_source_policy",
                "refresh_requests": 0,
                "tracked_ads": 0,
            }

        stale_before = now - timedelta(
            seconds=settings.tracking_refresh_interval_seconds
        )
        async with session_transaction() as session:
            targets = await AdvertisementRepository(
                session
            ).list_due_tracking_page_targets(
                permitted_providers=permitted,
                provider_allowed_countries=self.policies.allowed_countries_by_provider(),
                evaluated_at=now,
                stale_before=stale_before,
                limit=settings.ads_max_requests_per_job,
            )
        if not targets:
            return {
                "refresh_status": "up_to_date",
                "refresh_requests": 0,
                "tracked_ads": 0,
            }

        refreshed = 0
        tracked_ads = 0
        failures = 0
        quota_remaining = settings.ads_daily_request_limit
        interval_bucket = (
            int(now.timestamp()) // settings.tracking_refresh_interval_seconds
        )
        for target in targets:
            idempotency_key = (
                f"tracking:{target.provider}:{target.platform}:{target.page_id}:"
                f"{interval_bucket}"
            )
            async with session_transaction() as session:
                existing_job = await CollectorJobRepository(
                    session
                ).get_by_idempotency_key(idempotency_key)
            if existing_job is not None and existing_job.status in {
                "succeeded",
                "partial",
            }:
                continue

            budget = await self.rate_limiter.check_and_consume(
                policy=RateLimitPolicy(
                    scope_prefix="ads_gateway_daily",
                    limit=settings.ads_daily_request_limit,
                    window_seconds=86_400,
                ),
                subject_key="tracking_worker",
                now=now,
            )
            quota_remaining = budget.remaining
            if not budget.allowed:
                return {
                    "refresh_status": "quota_exhausted",
                    "refresh_requests": refreshed,
                    "tracked_ads": tracked_ads,
                    "quota_remaining": quota_remaining,
                }

            request = SyncRequest(
                operation="sync_fanpage",
                provider=target.provider,
                platform=target.platform,
                country=target.country_code or settings.default_country,
                page_id=target.page_id,
                # Keep the worker inside the smallest verified Gateway page
                # contract; a Page refresh is still one bounded request.
                page_size=min(
                    settings.collector_batch_size, settings.toolzerhub_page_size
                ),
                page_budget=1,
                is_automatic=True,
                idempotency_key=idempotency_key,
                upstream_access=UpstreamAccessContext(
                    authorized=True,
                    remaining_customer_budget=1,
                    provider_quota_available=True,
                    max_upstream_pages=1,
                    actor_scope="tracking-worker",
                ),
            )
            try:
                result = await self.synchronization.synchronize(request)
            except (
                ToolNetError,
                TimeoutError,
                ValueError,
                RuntimeError,
                OSError,
            ) as exc:
                # A failed interval is retried only by the next configured
                # interval.  No tight HTTP retry loop is allowed in the worker.
                failures += 1
                logger.warning(
                    "tracking_page_refresh_failed",
                    provider=target.provider,
                    platform=target.platform,
                    page_id=target.page_id,
                    error=type(exc).__name__,
                )
                continue
            refreshed += result.gateway_requests_made
            tracked_ads += (
                result.counts.records_inserted + result.counts.records_updated
            )

        if failures and refreshed == 0:
            return {
                "refresh_status": "failed",
                "refresh_requests": refreshed,
                "tracked_ads": tracked_ads,
                "quota_remaining": quota_remaining,
            }
        return {
            "refresh_status": "completed",
            "refresh_requests": refreshed,
            "tracked_ads": tracked_ads,
            "quota_remaining": quota_remaining,
        }

    async def run_once(self) -> dict[str, str | int]:
        now = datetime.now(UTC)
        refresh = await self._refresh_due_pages(now)
        permitted = self.policies.storable_providers()
        countries = self.policies.allowed_countries_by_provider()
        async with session_transaction() as session:
            await check_search_database(session)
            due_dup_ids = await DuplicateRepository(session).list_due_duplicate_ids(
                permitted_providers=permitted,
                provider_allowed_countries=countries,
                evaluated_at=now,
                limit=25,
            )
        if not permitted:
            return {"status": "blocked_source_policy", "processed": 0, **refresh}

        dup_analyzed = 0
        groups_persisted = 0
        if due_dup_ids:
            dup_result = await self.duplicate_service.analyze_advertisement_batch(
                advertisement_ids=due_dup_ids,
                batch_size=len(due_dup_ids),
            )
            dup_analyzed = dup_result.analyzed_ad_count
            groups_persisted = dup_result.groups_persisted

        async with session_transaction() as session:
            score_ids = await ScoringRepository(session).list_due_tracking_ids(
                permitted_providers=permitted,
                provider_allowed_countries=countries,
                evaluated_at=now,
                limit=25,
            )
        if not score_ids and dup_analyzed == 0:
            return {"status": "idle", "processed": 0, **refresh}

        evaluated_count = 0
        if score_ids:
            result = await self.scoring.score_advertisement_batch(
                advertisement_ids=score_ids, limit=25, persist=True, as_of=now
            )
            evaluated_count = result.evaluated_count

        return {
            "status": "completed",
            "processed": max(evaluated_count, dup_analyzed),
            "scored": evaluated_count,
            "duplicate_analyzed": dup_analyzed,
            "groups_persisted": groups_persisted,
            **refresh,
        }
