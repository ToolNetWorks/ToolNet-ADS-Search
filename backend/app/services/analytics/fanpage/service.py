"""Fanpage analyzer service (PostgreSQL local-only, source-policy enforced)."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.repositories.fanpages import (
    AuthorizedFanpageRow,
    FanpageObservedStatsRow,
    FanpageRepository,
)
from backend.app.services.analytics.duplicate.schemas import ALGORITHM_VERSION
from backend.app.services.analytics.fanpage.exceptions import (
    AmbiguousFanpageError,
    FanpageNotFoundError,
    InvalidFanpageQueryError,
)
from backend.app.services.analytics.fanpage.parser import parse_fanpage_lookup_input
from backend.app.services.analytics.fanpage.schemas import (
    FanpageAnalysisResult,
    FanpageSearchPage,
    FanpageSummary,
)
from backend.app.services.analytics.related import RelatedAdsService
from backend.app.services.analytics.schemas import ObservedAdStatistics, RelatedAdsPage
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    LocalSearchFilters,
    LocalSortDirection,
    LocalSortField,
)

NEW_ADS_WINDOW_DAYS = 5
SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class _EmptyCursorPayload(BaseModel):
    v: int
    scope: str
    last_seen: datetime
    platform: str
    page_id: str


class FanpageAnalyzerService:
    """Analyze authorized Fanpages by ID, Facebook URL, or Vietnamese/fuzzy name."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        session_factory: SessionFactory | None = None,
        local_search_service: LocalSearchService | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._clock = clock or _utc_now
        self._local_search_service = local_search_service or LocalSearchService(
            settings=self.settings,
            policy_registry=self.policy_registry,
            session_factory=self._session_factory,
            clock=self._clock,
        )
        self._related_ads_service = RelatedAdsService(
            settings=self.settings,
            policy_registry=self.policy_registry,
            session_factory=self._session_factory,
            local_search_service=self._local_search_service,
            clock=self._clock,
        )

    async def get_fanpage(
        self,
        page_id: str,
        *,
        platform: str = "meta",
    ) -> FanpageAnalysisResult:
        """Fetch detailed authorized analytics for a specific `(platform, page_id)` string."""

        if not isinstance(page_id, str) or not page_id.strip():
            raise InvalidFanpageQueryError()
        if not isinstance(platform, str) or not platform.strip():
            raise InvalidFanpageQueryError()

        pid = page_id.strip()
        plat = platform.strip().casefold()
        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise FanpageNotFoundError()

        now_utc = self._clock().astimezone(UTC)
        as_of_date = now_utc.date()
        cutoff_5d = as_of_date - timedelta(days=NEW_ADS_WINDOW_DAYS - 1)
        country_map = self.policy_registry.allowed_countries_by_provider()

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = FanpageRepository(session)
                    row = await repo.get_authorized_by_page_id(
                        pid,
                        platform=plat,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                    )
                    if row is None:
                        raise FanpageNotFoundError()
                    stats_map = await repo.get_fanpage_statistics_batch(
                        [(row.platform, row.page_id)],
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                        new_ads_cutoff_date=cutoff_5d,
                        as_of_date=as_of_date,
                        algorithm_version=ALGORITHM_VERSION,
                    )
        except FanpageNotFoundError:
            raise
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        stats_row = stats_map.get((row.platform, row.page_id))
        if stats_row is None or stats_row.total_observed_ads == 0:
            raise FanpageNotFoundError()

        return _build_fanpage_detail(
            row, stats_row, cutoff_5d=cutoff_5d, as_of_date=as_of_date
        )

    async def analyze_fanpage(
        self,
        query: str,
        *,
        platform: str = "meta",
    ) -> FanpageAnalysisResult:
        """Analyze one Fanpage from Page ID, Facebook URL, or unambiguous name."""

        parsed = parse_fanpage_lookup_input(query)
        plat = platform.strip().casefold()
        if not plat:
            raise InvalidFanpageQueryError()

        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise FanpageNotFoundError()

        now_utc = self._clock().astimezone(UTC)
        as_of_date = now_utc.date()
        cutoff_5d = as_of_date - timedelta(days=NEW_ADS_WINDOW_DAYS - 1)
        country_map = self.policy_registry.allowed_countries_by_provider()

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = FanpageRepository(session)
                    matched: AuthorizedFanpageRow | None = None
                    if parsed.page_id_hint is not None:
                        matched = await repo.get_authorized_by_page_id(
                            parsed.page_id_hint,
                            platform=plat,
                            permitted_providers=permitted,
                            provider_allowed_countries=country_map,
                            evaluated_at=now_utc,
                        )
                        if matched is not None:
                            stats_map = await repo.get_fanpage_statistics_batch(
                                [(matched.platform, matched.page_id)],
                                permitted_providers=permitted,
                                provider_allowed_countries=country_map,
                                evaluated_at=now_utc,
                                new_ads_cutoff_date=cutoff_5d,
                                as_of_date=as_of_date,
                                algorithm_version=ALGORITHM_VERSION,
                            )
                            stats_row = stats_map.get((matched.platform, matched.page_id))
                            if stats_row is None:
                                raise FanpageNotFoundError()
                            return _build_fanpage_detail(
                                matched,
                                stats_row,
                                cutoff_5d=cutoff_5d,
                                as_of_date=as_of_date,
                            )

                    if parsed.candidate_urls:
                        url_matches = await repo.find_authorized_by_url_candidates(
                            parsed.candidate_urls,
                            platform=plat,
                            permitted_providers=permitted,
                            provider_allowed_countries=country_map,
                            evaluated_at=now_utc,
                            limit=3,
                        )
                        if len(url_matches) == 1:
                            matched = url_matches[0]
                        elif len(url_matches) > 1:
                            raise AmbiguousFanpageError()

                    if matched is None:
                        candidates, _ = await repo.search_authorized_fanpages(
                            normalized_query=parsed.name_query_normalized,
                            page_id_hint=parsed.page_id_hint,
                            candidate_urls=parsed.candidate_urls,
                            platform=plat,
                            permitted_providers=permitted,
                            provider_allowed_countries=country_map,
                            evaluated_at=now_utc,
                            page_size=3,
                        )
                        if not candidates:
                            raise FanpageNotFoundError()
                        if len(candidates) > 1:
                            raise AmbiguousFanpageError()
                        matched = candidates[0]

                    stats_map = await repo.get_fanpage_statistics_batch(
                        [(matched.platform, matched.page_id)],
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                        new_ads_cutoff_date=cutoff_5d,
                        as_of_date=as_of_date,
                        algorithm_version=ALGORITHM_VERSION,
                    )
        except (FanpageNotFoundError, AmbiguousFanpageError):
            raise
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        stats_row = stats_map.get((matched.platform, matched.page_id))
        if stats_row is None or stats_row.total_observed_ads == 0:
            raise FanpageNotFoundError()
        return _build_fanpage_detail(
            matched, stats_row, cutoff_5d=cutoff_5d, as_of_date=as_of_date
        )

    async def search_fanpages(
        self,
        query: str | None = None,
        *,
        platform: str | None = "meta",
        page_size: int = 20,
        cursor: str | None = None,
    ) -> FanpageSearchPage:
        """Search distinct authorized Fanpages by ID, Facebook URL, or Vietnamese/fuzzy name."""

        if page_size < 1 or page_size > 100:
            raise InvalidFanpageQueryError()
        plat = platform.strip().casefold() if platform is not None else None
        if platform is not None and not plat:
            raise InvalidFanpageQueryError()

        parsed = (
            parse_fanpage_lookup_input(query) if query is not None else None
        )
        cursor_key = _decode_fanpage_cursor(cursor) if cursor is not None else None

        permitted = self.policy_registry.storable_providers()
        if not permitted:
            return FanpageSearchPage(items=[], returned_count=0, has_more=False)

        now_utc = self._clock().astimezone(UTC)
        as_of_date = now_utc.date()
        cutoff_5d = as_of_date - timedelta(days=NEW_ADS_WINDOW_DAYS - 1)
        country_map = self.policy_registry.allowed_countries_by_provider()

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = FanpageRepository(session)
                    rows, has_more = await repo.search_authorized_fanpages(
                        normalized_query=(
                            parsed.name_query_normalized if parsed is not None else ""
                        ),
                        page_id_hint=(
                            parsed.page_id_hint if parsed is not None else None
                        ),
                        candidate_urls=(
                            parsed.candidate_urls if parsed is not None else ()
                        ),
                        platform=plat,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                        page_size=page_size,
                        cursor_key=cursor_key,
                    )
                    if not rows:
                        return FanpageSearchPage(
                            items=[], returned_count=0, has_more=False
                        )
                    stats_map = await repo.get_fanpage_statistics_batch(
                        [(r.platform, r.page_id) for r in rows],
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                        new_ads_cutoff_date=cutoff_5d,
                        as_of_date=as_of_date,
                        algorithm_version=ALGORITHM_VERSION,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        items: list[FanpageSummary] = []
        last_included_row: AuthorizedFanpageRow | None = None
        for r in rows:
            srow = stats_map.get((r.platform, r.page_id))
            if srow is None:
                continue
            items.append(_build_fanpage_summary(r, srow))
            last_included_row = r

        next_cursor = (
            _encode_fanpage_cursor(last_included_row)
            if has_more and last_included_row is not None
            else None
        )
        return FanpageSearchPage(
            items=items,
            returned_count=len(items),
            has_more=has_more,
            next_cursor=next_cursor,
        )

    async def related_ads(
        self,
        *,
        page_id: str | None = None,
        platform: str = "meta",
        advertisement_id: UUID | None = None,
        exclude_advertisement_id: UUID | None = None,
        filters: LocalSearchFilters | None = None,
        sort_by: LocalSortField | None = None,
        sort_direction: LocalSortDirection = "desc",
        page_size: int = 20,
        cursor: str | None = None,
    ) -> RelatedAdsPage:
        """Query authorized local ads belonging to the same Fanpage."""

        return await self._related_ads_service.related_by_fanpage(
            page_id=page_id,
            platform=platform,
            advertisement_id=advertisement_id,
            exclude_advertisement_id=exclude_advertisement_id,
            filters=filters,
            sort_by=sort_by,
            sort_direction=sort_direction,
            page_size=page_size,
            cursor=cursor,
        )


def _build_fanpage_summary(
    row: AuthorizedFanpageRow, stats: FanpageObservedStatsRow
) -> FanpageSummary:
    return FanpageSummary(
        platform=row.platform,
        page_id=row.page_id,
        page_name=row.page_name,
        page_url=row.page_url,
        avatar_url=row.avatar_url,
        followers=row.followers,
        likes=row.likes,
        first_seen_at=stats.first_seen_at,
        last_seen_at=stats.last_seen_at,
        total_observed_ads=stats.total_observed_ads,
        active_ads=stats.active_ads,
        stopped_ads=stats.stopped_ads,
        unknown_status_ads=stats.unknown_status_ads,
        new_ads_5d=stats.new_ads_5d,
        creative_group_count=stats.creative_group_count,
        related_ad_count=stats.related_ad_count,
        verified_domains=list(stats.verified_domains),
    )


def _build_fanpage_detail(
    row: AuthorizedFanpageRow,
    stats: FanpageObservedStatsRow,
    *,
    cutoff_5d: datetime | object,
    as_of_date: datetime | object,
) -> FanpageAnalysisResult:
    summary = _build_fanpage_summary(row, stats)
    obs = ObservedAdStatistics(
        total_observed_ads=stats.total_observed_ads,
        active_ads=stats.active_ads,
        stopped_ads=stats.stopped_ads,
        unknown_status_ads=stats.unknown_status_ads,
        new_ads_5d=stats.new_ads_5d,
        ads_with_start_date_count=stats.ads_with_start_date_count,
        creative_group_count=stats.creative_group_count,
        new_ads_window_days=NEW_ADS_WINDOW_DAYS,
        new_ads_cutoff_date=cutoff_5d,  # type: ignore[arg-type]
        as_of_date_utc=as_of_date,  # type: ignore[arg-type]
        first_seen_at=stats.first_seen_at,
        last_seen_at=stats.last_seen_at,
    )
    return FanpageAnalysisResult(
        **summary.model_dump(),
        statistics=obs,
    )


def _encode_fanpage_cursor(row: AuthorizedFanpageRow) -> str:
    payload = {
        "v": 1,
        "scope": "fp_list",
        "ls": row.last_seen_at.astimezone(UTC).isoformat(),
        "pl": row.platform,
        "pid": row.page_id,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return "fp.v1." + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_fanpage_cursor(cursor: str) -> tuple[datetime, str, str]:
    if not cursor.startswith("fp.v1."):
        raise InvalidFanpageQueryError()
    token = cursor.removeprefix("fp.v1.")
    try:
        padded = token + ("=" * (-len(token) % 4))
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if (
            not isinstance(data, dict)
            or data.get("v") != 1
            or data.get("scope") != "fp_list"
        ):
            raise InvalidFanpageQueryError()
        last_seen = datetime.fromisoformat(str(data["ls"])).astimezone(UTC)
        plat = str(data["pl"]).strip().casefold()
        pid = str(data["pid"])
        if not plat or not pid:
            raise InvalidFanpageQueryError()
        return last_seen, plat, pid
    except (ValueError, TypeError, KeyError):
        raise InvalidFanpageQueryError() from None
