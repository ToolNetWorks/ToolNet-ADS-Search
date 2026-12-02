"""Customer submissions with server-owned quota gates for local-first search."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.auth.rate_limit import (
    PostgresRateLimiter,
    RateLimitPolicy,
)
from backend.app.services.search.local_schemas import (
    LocalFirstSearchRequest,
    LocalFirstSearchResponse,
    LocalSearchQuery,
    UpstreamAccessContext,
)
from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
from backend.app.services.subscriptions import SubscriptionService
from backend.app.services.subscriptions.exceptions import (
    UpstreamRefreshQuotaExceededError,
)


class CustomerSearchService:
    def __init__(
        self,
        orchestrator: LocalFirstSearchOrchestrator,
        subscriptions: SubscriptionService,
        rate_limiter: PostgresRateLimiter,
    ) -> None:
        self.orchestrator = orchestrator
        self.subscriptions = subscriptions
        self.rate_limiter = rate_limiter

    async def search(
        self, actor: AuthenticatedActor, query: LocalSearchQuery, *, idempotency_key: str
    ) -> LocalFirstSearchResponse:
        fingerprint = hashlib.sha256(query.model_dump_json().encode()).hexdigest()
        submission_key = hashlib.sha256(
            f"{actor.user_id}:{idempotency_key}:{fingerprint}".encode()
        ).hexdigest()
        charged = await self.subscriptions.consume_customer_quota(
            actor, operation_kind="search", idempotency_key=submission_key
        )
        local = await self.orchestrator.local_service.search(query, execution_mode="auto")
        if charged.duplicate_replayed:
            return local.model_copy(update={"upstream_status": "skipped_duplicate_submission"})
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
            policy_registry=self.orchestrator.local_service.policy_registry,
            has_search_service=self.orchestrator.search_service is not None,
            has_collector_service=self.orchestrator.collector_service is not None,
        )
        if not decision.should_call_upstream:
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
            return local.model_copy(update={"upstream_status": "skipped_budget_exhausted"})
        if reservation.duplicate_replayed:
            return local.model_copy(update={"upstream_status": "skipped_duplicate_submission"})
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
        return result
