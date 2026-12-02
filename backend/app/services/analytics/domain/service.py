"""Verified product domain analyzer service (local PostgreSQL, policy-enforced)."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.repositories.domains import (
    AuthorizedDomainAnalyticsRow,
    DomainRepository,
)
from backend.app.services.analytics.domain.exceptions import (
    DomainNotFoundError,
    ExcludedDomainError,
    InvalidDomainInputError,
)
from backend.app.services.analytics.domain.schemas import (
    DomainAnalysisResult,
    DomainFanpageLink,
    DomainSearchPage,
    DomainSummary,
)
from backend.app.services.analytics.duplicate.schemas import ALGORITHM_VERSION
from backend.app.services.analytics.related import RelatedAdsService
from backend.app.services.analytics.schemas import ObservedAdStatistics, RelatedAdsPage
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    LocalSearchFilters,
    LocalSortDirection,
    LocalSortField,
)
from backend.app.utils.domain_normalization import (
    inspect_domain_or_url_input,
    normalize_domain_search_fragment,
)

NEW_ADS_WINDOW_DAYS = 5
SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DomainAnalyzerService:
    """Analyze verified product domains without network requests, Gateway, or AI."""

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

    async def analyze_domain(
        self,
        domain_or_url: str,
        *,
        scope: Literal["registrable", "hostname"] = "registrable",
    ) -> DomainAnalysisResult:
        """Analyze one verified product domain, subdomain, landing URL, or website URL."""

        parsed, reason = inspect_domain_or_url_input(domain_or_url)
        if parsed is None:
            if reason == "excluded_domain":
                raise ExcludedDomainError()
            raise InvalidDomainInputError()

        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise DomainNotFoundError()

        now_utc = self._clock().astimezone(UTC)
        as_of_date = now_utc.date()
        cutoff_5d = as_of_date - timedelta(days=NEW_ADS_WINDOW_DAYS - 1)
        country_map = self.policy_registry.allowed_countries_by_provider()

        host_filter = (
            [parsed.hostname, parsed.canonical_hostname]
            if scope == "hostname" and parsed.is_subdomain
            else ()
        )

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    rows, _ = await DomainRepository(session).search_authorized_domains(
                        exact_registrable_domain=parsed.registrable_domain,
                        exact_hostnames=host_filter,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                        new_ads_cutoff_date=cutoff_5d,
                        as_of_date=as_of_date,
                        algorithm_version=ALGORITHM_VERSION,
                        page_size=1,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        if not rows or rows[0].total_observed_ads == 0:
            raise DomainNotFoundError()

        row = rows[0]
        summary = _to_domain_summary(row)
        stats = ObservedAdStatistics(
            total_observed_ads=row.total_observed_ads,
            active_ads=row.active_ads,
            stopped_ads=row.stopped_ads,
            unknown_status_ads=row.unknown_status_ads,
            new_ads_5d=row.new_ads_5d,
            ads_with_start_date_count=row.ads_with_start_date_count,
            creative_group_count=row.creative_group_count,
            new_ads_window_days=NEW_ADS_WINDOW_DAYS,
            new_ads_cutoff_date=cutoff_5d,
            as_of_date_utc=as_of_date,
            first_seen_at=row.first_seen_at,
            last_seen_at=row.last_seen_at,
        )
        matched_host = (
            parsed.canonical_hostname
            if parsed.canonical_hostname in row.observed_hostnames
            else (parsed.hostname if parsed.hostname in row.observed_hostnames else None)
        )
        return DomainAnalysisResult(
            **summary.model_dump(),
            matched_hostname=matched_host,
            statistics=stats,
        )

    async def search_domains(
        self,
        query: str | None = None,
        *,
        match_mode: Literal["exact", "fuzzy"] = "exact",
        page_size: int = 20,
        cursor: str | None = None,
    ) -> DomainSearchPage:
        """Search verified authorized product domains in exact or fuzzy mode."""

        if page_size < 1 or page_size > 100:
            raise InvalidDomainInputError()

        exact_reg: str | None = None
        exact_hosts: tuple[str, ...] = ()
        fuzzy_frag: str | None = None

        if query is not None:
            if match_mode == "exact":
                parsed, reason = inspect_domain_or_url_input(query)
                if parsed is None:
                    if reason == "excluded_domain":
                        raise ExcludedDomainError()
                    raise InvalidDomainInputError()
                exact_reg = parsed.registrable_domain
                if parsed.is_subdomain:
                    exact_hosts = (parsed.hostname, parsed.canonical_hostname)
            else:
                fuzzy_frag = normalize_domain_search_fragment(query)
                if fuzzy_frag is None:
                    raise InvalidDomainInputError()

        cursor_key = _decode_domain_cursor(cursor) if cursor is not None else None
        permitted = self.policy_registry.storable_providers()
        if not permitted:
            return DomainSearchPage(
                items=[], returned_count=0, has_more=False, match_mode=match_mode
            )

        now_utc = self._clock().astimezone(UTC)
        as_of_date = now_utc.date()
        cutoff_5d = as_of_date - timedelta(days=NEW_ADS_WINDOW_DAYS - 1)
        country_map = self.policy_registry.allowed_countries_by_provider()

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    rows, has_more = await DomainRepository(
                        session
                    ).search_authorized_domains(
                        exact_registrable_domain=exact_reg,
                        exact_hostnames=exact_hosts,
                        fuzzy_fragment=fuzzy_frag,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                        new_ads_cutoff_date=cutoff_5d,
                        as_of_date=as_of_date,
                        algorithm_version=ALGORITHM_VERSION,
                        page_size=page_size,
                        cursor_key=cursor_key,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        items = [_to_domain_summary(row) for row in rows]
        next_cursor = (
            _encode_domain_cursor(rows[-1]) if has_more and rows else None
        )
        return DomainSearchPage(
            items=items,
            returned_count=len(items),
            has_more=has_more,
            next_cursor=next_cursor,
            match_mode=match_mode,
        )

    async def related_ads(
        self,
        *,
        domain: str | None = None,
        advertisement_id: UUID | None = None,
        exclude_advertisement_id: UUID | None = None,
        scope: Literal["registrable", "hostname"] = "registrable",
        filters: LocalSearchFilters | None = None,
        sort_by: LocalSortField | None = None,
        sort_direction: LocalSortDirection = "desc",
        page_size: int = 20,
        cursor: str | None = None,
    ) -> RelatedAdsPage:
        """Query authorized local ads linked to this verified product domain."""

        return await self._related_ads_service.related_by_domain(
            domain=domain,
            advertisement_id=advertisement_id,
            exclude_advertisement_id=exclude_advertisement_id,
            scope=scope,
            filters=filters,
            sort_by=sort_by,
            sort_direction=sort_direction,
            page_size=page_size,
            cursor=cursor,
        )


def _to_domain_summary(row: AuthorizedDomainAnalyticsRow) -> DomainSummary:
    return DomainSummary(
        registrable_domain=row.registrable_domain,
        observed_hostnames=list(row.observed_hostnames),
        valid_landing_urls=list(row.valid_landing_urls),
        total_observed_ads=row.total_observed_ads,
        active_ads=row.active_ads,
        stopped_ads=row.stopped_ads,
        unknown_status_ads=row.unknown_status_ads,
        new_ads_5d=row.new_ads_5d,
        creative_group_count=row.creative_group_count,
        linked_fanpages=[
            DomainFanpageLink(
                platform=fp.platform,
                page_id=fp.page_id,
                page_name=fp.page_name,
                page_url=fp.page_url,
                observed_ads=fp.observed_ads,
                active_ads=fp.active_ads,
                first_seen_at=fp.first_seen_at,
                last_seen_at=fp.last_seen_at,
            )
            for fp in row.linked_fanpages
        ],
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
    )


def _encode_domain_cursor(row: AuthorizedDomainAnalyticsRow) -> str:
    last_seen = row.last_seen_at or datetime.now(UTC)
    payload = {
        "v": 1,
        "scope": "dom_list",
        "c": row.total_observed_ads,
        "ls": last_seen.astimezone(UTC).isoformat(),
        "reg": row.registrable_domain,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return "dom.v1." + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_domain_cursor(cursor: str) -> tuple[int, datetime, str]:
    if not cursor.startswith("dom.v1."):
        raise InvalidDomainInputError()
    token = cursor.removeprefix("dom.v1.")
    try:
        padded = token + ("=" * (-len(token) % 4))
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if (
            not isinstance(data, dict)
            or data.get("v") != 1
            or data.get("scope") != "dom_list"
        ):
            raise InvalidDomainInputError()
        count = int(data["c"])
        last_seen = datetime.fromisoformat(str(data["ls"])).astimezone(UTC)
        reg = str(data["reg"]).strip().casefold()
        if count < 0 or not reg:
            raise InvalidDomainInputError()
        return count, last_seen, reg
    except (ValueError, TypeError, KeyError):
        raise InvalidDomainInputError() from None
