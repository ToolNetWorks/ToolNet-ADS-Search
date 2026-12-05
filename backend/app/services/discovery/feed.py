"""Smart Randomization & Diversity Discovery Feed service over shared Neon."""

from __future__ import annotations

import asyncio
import base64
import json
import secrets
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.repositories.admin import AdminPolicyRepository
from backend.app.repositories.discovery import DiscoveryTelemetryRepository
from backend.app.repositories.discovery_feed import (
    DiscoveryFeedCursorKey,
    DiscoveryFeedPage,
    DiscoveryFeedPolicy,
    DiscoveryFeedRepository,
)
from backend.app.schemas.metrics import metric_fingerprint
from backend.app.services.discovery.library import resolve_discovery_tab_filters
from backend.app.services.discovery.schemas import (
    DiscoveryFeedQuery,
    DiscoveryFeedResponse,
)
from backend.app.services.search.exceptions import (
    InvalidPaginationError,
    LocalSearchDisabledError,
    LocalSearchTimeoutError,
)
from backend.app.services.search.freshness import evaluate_freshness_and_coverage
from backend.app.services.search.local import (
    LocalSearchService,
    row_to_local_search_ad,
)
from backend.app.services.search.local_schemas import LocalSearchQuery

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]
FEED_CURSOR_PREFIX = "feed.v1."


def _utc_now() -> datetime:
    return datetime.now(UTC)


def generate_discovery_seed() -> str:
    """Create a URL-safe cryptographic seed for one Discovery Feed session."""
    return secrets.token_urlsafe(12).rstrip("=")


def feed_query_fingerprint(
    *,
    request: DiscoveryFeedQuery,
    seed: str,
    page_size: int,
    policy: DiscoveryFeedPolicy,
    scoring_config: dict[str, Any],
) -> str:
    """Bind Discovery Feed cursors strictly to session seed, filters, excludes & policy."""
    return metric_fingerprint(
        {
            "v": 1,
            "seed": seed,
            "tab": request.tab,
            "provider": request.provider,
            "filters": request.filters.model_dump(mode="json"),
            "exclude_library_ids": list(request.exclude_library_ids),
            "page_size": page_size,
            "policy": {
                "active": policy.prioritize_active,
                "media": policy.prioritize_media,
                "recent": policy.prioritize_recent,
                "scored": policy.prioritize_scored,
                "diversity": policy.diversity_enabled,
            },
            "scoring": scoring_config,
        }
    )


def encode_discovery_cursor(
    entry: DiscoveryFeedCursorKey,
    *,
    fingerprint: str,
) -> str:
    payload = {
        "v": 1,
        "fp": fingerprint,
        "st": entry.seen_tier,
        "fs": entry.final_score,
        "id": str(entry.ad_id),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return FEED_CURSOR_PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_and_validate_discovery_cursor(
    cursor: str,
    *,
    expected_fingerprint: str,
) -> DiscoveryFeedCursorKey:
    if not cursor.startswith(FEED_CURSOR_PREFIX):
        raise InvalidPaginationError()
    token = cursor.removeprefix(FEED_CURSOR_PREFIX)
    try:
        padded = token + ("=" * (-len(token) % 4))
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if (
            not isinstance(data, dict)
            or data.get("v") != 1
            or data.get("fp") != expected_fingerprint
        ):
            raise InvalidPaginationError()
        seen_tier = int(data["st"])
        final_score = int(data["fs"])
        ad_id = UUID(str(data["id"]))
        if seen_tier not in {0, 1}:
            raise InvalidPaginationError()
        return DiscoveryFeedCursorKey(
            seen_tier=seen_tier,
            final_score=final_score,
            ad_id=ad_id,
        )
    except (ValueError, TypeError, KeyError):
        raise InvalidPaginationError() from None


class DiscoveryFeedService:
    """Serve randomized, diverse public ADS pages from Neon with zero Gateway/AI cost."""

    def __init__(
        self,
        *,
        local_search_service: LocalSearchService,
        settings: Settings | None = None,
        session_factory: SessionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.local_search_service = local_search_service
        self.settings = settings or local_search_service.settings or get_settings()
        self._session_factory: SessionFactory = (
            session_factory
            if session_factory is not None
            else local_search_service._session_factory
        )
        self._clock = clock or _utc_now

    async def get_feed(
        self,
        query: DiscoveryFeedQuery | None = None,
        *,
        record_telemetry: bool = True,
    ) -> DiscoveryFeedResponse:
        """Fetch one diversified Smart Randomization page from shared public ads."""
        if not self.settings.local_search_enabled:
            raise LocalSearchDisabledError()

        request = query or DiscoveryFeedQuery()
        seed = request.seed or generate_discovery_seed()
        now_utc = self._clock().astimezone(UTC)
        as_of_date = now_utc.date()

        resolved_filters, cutoff_5d, window_days = resolve_discovery_tab_filters(
            tab=request.tab,
            filters=request.filters,
            as_of_date=as_of_date,
        )

        permitted = self.local_search_service.policy_registry.storable_providers()
        policy, effective_page_size = await self._load_runtime_policy_and_page_size(
            requested_page_size=request.page_size
        )

        scoring_cfg_dump = self.local_search_service.scoring_config.model_dump(mode="json")
        fingerprint = feed_query_fingerprint(
            request=request,
            seed=seed,
            page_size=effective_page_size,
            policy=policy,
            scoring_config=scoring_cfg_dump,
        )
        cursor_key = (
            decode_and_validate_discovery_cursor(
                request.cursor, expected_fingerprint=fingerprint
            )
            if request.cursor is not None
            else None
        )

        local_query = LocalSearchQuery(
            keyword=None,
            mode="keyword",
            exact_match=False,
            provider=request.provider,
            filters=resolved_filters,
            sort_by="last_seen_at",
            sort_direction="desc",
            page_size=effective_page_size,
            cursor=None,
            discovery_tab=request.tab,
        )

        if not permitted:
            freshness, coverage = evaluate_freshness_and_coverage(
                items=(),
                has_more=False,
                query=local_query,
                min_results=self.settings.local_search_min_results,
                freshness_seconds=self.settings.local_search_freshness_seconds,
                evaluated_at=now_utc,
            )
            return DiscoveryFeedResponse(
                tab=request.tab,
                seed=seed,
                items=[],
                returned_count=0,
                page_size=effective_page_size,
                has_more=False,
                next_cursor=None,
                freshness_status=freshness.status,
                coverage_status=coverage.status,
                last_observed_at=None,
                oldest_observed_at=None,
                latest_source_updated_at=None,
                freshness=freshness,
                coverage=coverage,
                query_fingerprint=fingerprint,
                excluded_count=len(request.exclude_library_ids),
                diversity_enabled=policy.diversity_enabled,
                new_ads_window_days=window_days,
                new_ads_cutoff_date=cutoff_5d,
                as_of_date_utc=as_of_date,
                growth_window_days=(
                    7 if request.tab in {"ready_to_scale", "weekly_breakout"} else None
                ),
            )

        criteria = self.local_search_service._build_criteria(
            query=local_query,
            permitted_providers=permitted,
            evaluated_at=now_utc,
            cursor_key=None,
        )
        page = await self._execute_feed_transaction(
            criteria=criteria,
            seed=seed,
            exclude_library_ids=tuple(request.exclude_library_ids),
            policy=policy,
            cursor_key=cursor_key,
            record_telemetry=record_telemetry,
            day_utc=as_of_date,
            is_initial_serve=(request.cursor is None),
            now_utc=now_utc,
        )

        items = [
            row_to_local_search_ad(
                row,
                policy_registry=self.local_search_service.policy_registry,
                query=local_query,
                benchmarks=self.local_search_service.benchmarks,
                status_freshness_seconds=self.settings.local_search_freshness_seconds,
            )
            for row in page.rows
        ]
        next_cursor = (
            encode_discovery_cursor(page.last_entry, fingerprint=fingerprint)
            if page.has_more and page.last_entry is not None
            else None
        )
        freshness, coverage = evaluate_freshness_and_coverage(
            items=items,
            has_more=page.has_more,
            query=local_query,
            min_results=self.settings.local_search_min_results,
            freshness_seconds=self.settings.local_search_freshness_seconds,
            evaluated_at=now_utc,
        )
        return DiscoveryFeedResponse(
            tab=request.tab,
            seed=seed,
            items=items,
            returned_count=len(items),
            page_size=effective_page_size,
            has_more=page.has_more,
            next_cursor=next_cursor,
            freshness_status=freshness.status,
            coverage_status=coverage.status,
            last_observed_at=freshness.last_observed_at,
            oldest_observed_at=freshness.oldest_observed_at,
            latest_source_updated_at=freshness.latest_source_updated_at,
            freshness=freshness,
            coverage=coverage,
            query_fingerprint=fingerprint,
            excluded_count=len(request.exclude_library_ids),
            diversity_enabled=policy.diversity_enabled,
            new_ads_window_days=window_days,
            new_ads_cutoff_date=cutoff_5d,
            as_of_date_utc=as_of_date,
            growth_window_days=(
                7 if request.tab in {"ready_to_scale", "weekly_breakout"} else None
            ),
        )

    async def _load_runtime_policy_and_page_size(
        self, *, requested_page_size: int | None
    ) -> tuple[DiscoveryFeedPolicy, int]:
        default_page_size = 20
        try:
            async with self._session_factory() as session:
                row = await AdminPolicyRepository(session).get_policy("default")
        except (SQLAlchemyError, AttributeError, TypeError):
            row = None

        if row is None:
            resolved_size = (
                min(50, max(1, requested_page_size))
                if requested_page_size is not None
                else default_page_size
            )
            return DiscoveryFeedPolicy(), resolved_size

        policy = DiscoveryFeedPolicy(
            prioritize_active=bool(getattr(row, "discovery_prioritize_active", True)),
            prioritize_media=bool(getattr(row, "discovery_prioritize_media", True)),
            prioritize_recent=bool(getattr(row, "discovery_prioritize_recent", True)),
            prioritize_scored=bool(getattr(row, "discovery_prioritize_scored", True)),
            diversity_enabled=bool(getattr(row, "discovery_diversity_enabled", True)),
        )
        configured_size = int(getattr(row, "discovery_feed_page_size", default_page_size) or default_page_size)
        configured_size = min(50, max(5, configured_size))
        resolved_size = (
            min(50, max(1, requested_page_size))
            if requested_page_size is not None
            else configured_size
        )
        return policy, resolved_size

    async def _execute_feed_transaction(
        self,
        *,
        criteria: Any,
        seed: str,
        exclude_library_ids: tuple[str, ...],
        policy: DiscoveryFeedPolicy,
        cursor_key: DiscoveryFeedCursorKey | None,
        record_telemetry: bool,
        day_utc: Any,
        is_initial_serve: bool,
        now_utc: datetime,
    ) -> DiscoveryFeedPage:
        timeout_seconds = max(
            0.05,
            (criteria.query_timeout_ms or 30_000) / 1000.0 + 1.0,
        )
        try:
            async with asyncio.timeout(timeout_seconds):
                async with self._session_factory() as session:
                    page = await DiscoveryFeedRepository(session).fetch_feed(
                        criteria=criteria,
                        seed=seed,
                        exclude_library_ids=exclude_library_ids,
                        policy=policy,
                        cursor_key=cursor_key,
                    )
                    if record_telemetry:
                        await DiscoveryTelemetryRepository(session).increment_daily_counters(
                            day_utc=day_utc,
                            discovery_feed_serves=1 if is_initial_serve else 0,
                            local_search_served=1,
                            now=now_utc,
                        )
                    return page
        except TimeoutError:
            raise LocalSearchTimeoutError() from None
        except SQLAlchemyError:
            raise DatabaseError() from None
