"""Decision strategy for LOCAL_ONLY, AUTO, and REFRESH local-first search."""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.core.config import Settings
from backend.app.core.exceptions import (
    ConfigurationError,
    InsufficientCreditsError,
    LiveRequestsDisabledError,
    PermissionDeniedError,
    RateLimitError,
    ToolNetError,
)
from backend.app.services.collector.exceptions import (
    CollectorDisabledError,
    CollectorInputError,
    SourceStorageDeniedError,
)
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.search.exceptions import (
    InvalidPaginationError,
    UnsupportedFilterError,
)
from backend.app.services.search.local_schemas import (
    LocalFirstSearchRequest,
    LocalFirstSearchResponse,
    SearchExecutionMode,
)


@dataclass(frozen=True)
class StrategyDecision:
    """Explicit upstream execution or block outcome from strategy evaluation."""

    execution_mode: SearchExecutionMode
    should_call_upstream: bool
    block_reason: str
    local_sufficient: bool
    allowed_upstream_pages: int
    exception: ToolNetError | None = None


class LocalFirstStrategy:
    """Fail-closed strategy deciding whether local results may trigger Gateway."""

    def evaluate(
        self,
        *,
        request: LocalFirstSearchRequest,
        local_response: LocalFirstSearchResponse,
        settings: Settings,
        policy_registry: SourcePolicyRegistry,
        has_search_service: bool,
        has_collector_service: bool,
    ) -> StrategyDecision:
        mode = request.execution_mode or settings.local_search_default_mode
        is_sufficient = (
            local_response.coverage_status == "partial_observed"
            and local_response.freshness_status == "fresh"
        )
        allowed_pages = min(
            settings.local_search_max_upstream_pages,
            settings.collector_max_pages_per_job,
            settings.ads_max_requests_per_job,
        )

        if mode == "local_only":
            return StrategyDecision(
                execution_mode=mode,
                should_call_upstream=False,
                block_reason="not_attempted",
                local_sufficient=is_sufficient,
                allowed_upstream_pages=0,
            )

        if request.query.keyword is None:
            return self._blocked(
                mode=mode,
                reason="skipped_browse_mode",
                local_sufficient=is_sufficient,
                exc=UnsupportedFilterError("keyword"),
            )

        if request.query.cursor is not None:
            return self._blocked(
                mode=mode,
                reason="skipped_cursor_pagination",
                local_sufficient=is_sufficient,
                exc=InvalidPaginationError(),
            )

        if mode == "auto" and is_sufficient:
            return StrategyDecision(
                execution_mode=mode,
                should_call_upstream=False,
                block_reason="skipped_local_sufficient",
                local_sufficient=True,
                allowed_upstream_pages=0,
            )

        if request.upstream_access.max_upstream_pages > allowed_pages:
            return StrategyDecision(
                execution_mode=mode,
                should_call_upstream=False,
                block_reason="skipped_upstream_pages_exceeded",
                local_sufficient=is_sufficient,
                allowed_upstream_pages=allowed_pages,
                exception=CollectorInputError(),
            )

        gate_decision = self._evaluate_upstream_gates(
            mode=mode,
            request=request,
            settings=settings,
            policy_registry=policy_registry,
            has_search_service=has_search_service,
            has_collector_service=has_collector_service,
            local_sufficient=is_sufficient,
        )
        if gate_decision is not None:
            return gate_decision

        reason = (
            "allowed_explicit_refresh"
            if mode == "refresh"
            else "allowed_auto_supplement"
        )
        return StrategyDecision(
            execution_mode=mode,
            should_call_upstream=True,
            block_reason=reason,
            local_sufficient=is_sufficient,
            allowed_upstream_pages=min(
                request.upstream_access.max_upstream_pages, allowed_pages
            ),
        )

    def _evaluate_upstream_gates(
        self,
        *,
        mode: SearchExecutionMode,
        request: LocalFirstSearchRequest,
        settings: Settings,
        policy_registry: SourcePolicyRegistry,
        has_search_service: bool,
        has_collector_service: bool,
        local_sufficient: bool,
    ) -> StrategyDecision | None:
        if not settings.ads_live_requests_enabled:
            return self._blocked(
                mode=mode,
                reason="skipped_live_requests_disabled",
                local_sufficient=local_sufficient,
                exc=LiveRequestsDisabledError(),
            )

        if not request.upstream_access.authorized:
            return self._blocked(
                mode=mode,
                reason="skipped_unauthorized",
                local_sufficient=local_sufficient,
                exc=PermissionDeniedError(),
            )

        if request.upstream_access.remaining_customer_budget < 1:
            return self._blocked(
                mode=mode,
                reason="skipped_budget_exhausted",
                local_sufficient=local_sufficient,
                exc=InsufficientCreditsError(),
            )

        if not request.upstream_access.provider_quota_available:
            return self._blocked(
                mode=mode,
                reason="skipped_provider_quota_exhausted",
                local_sufficient=local_sufficient,
                exc=RateLimitError(),
            )

        if not settings.collector_enabled:
            return self._blocked(
                mode=mode,
                reason="skipped_collector_disabled",
                local_sufficient=local_sufficient,
                exc=CollectorDisabledError(),
            )

        if not has_search_service or not has_collector_service:
            return self._blocked(
                mode=mode,
                reason="skipped_gateway_unconfigured",
                local_sufficient=local_sufficient,
                exc=ConfigurationError(),
            )

        raw_country = request.query.filters.country or settings.default_country
        country_hint: str | None = None if raw_country == "ALL" else raw_country
        try:
            policy_registry.require_storable(
                request.query.provider,
                country_code=country_hint,
            )
        except SourceStorageDeniedError as exc:
            return self._blocked(
                mode=mode,
                reason="skipped_source_policy_denied",
                local_sufficient=local_sufficient,
                exc=exc,
            )

        return None

    @staticmethod
    def _blocked(
        *,
        mode: SearchExecutionMode,
        reason: str,
        local_sufficient: bool,
        exc: ToolNetError,
    ) -> StrategyDecision:
        return StrategyDecision(
            execution_mode=mode,
            should_call_upstream=False,
            block_reason=reason,
            local_sufficient=local_sufficient,
            allowed_upstream_pages=0,
            exception=exc if mode == "refresh" else None,
        )
