"""Related advertisement query service across Fanpage, verified domain, and creative group."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.repositories.advertisements import AdvertisementRepository
from backend.app.repositories.domains import DomainRepository
from backend.app.repositories.duplicates import DuplicateRepository
from backend.app.services.analytics.duplicate.exceptions import DuplicateInputError
from backend.app.services.analytics.duplicate.schemas import ALGORITHM_VERSION
from backend.app.services.analytics.exceptions import (
    ExcludedDomainError,
    InvalidDomainInputError,
    InvalidFanpageQueryError,
)
from backend.app.services.analytics.schemas import (
    RelatedAdItem,
    RelatedAdsPage,
    RelationReason,
)
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    LocalSearchFilters,
    LocalSearchQuery,
    LocalSortDirection,
    LocalSortField,
)
from backend.app.utils.domain_normalization import inspect_domain_or_url_input

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RelatedAdsService:
    """Query authorized related local ads without Gateway, AI, or URL fetches."""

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

    async def related_by_fanpage(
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
        """List authorized local ads published by the target Fanpage."""

        if page_id is None and advertisement_id is None:
            raise InvalidFanpageQueryError()
        if page_id is not None and not page_id.strip():
            raise InvalidFanpageQueryError()

        resolved_plat = platform.strip().casefold()
        resolved_pid = page_id.strip() if page_id is not None else None
        effective_exclude = (
            exclude_advertisement_id
            if exclude_advertisement_id is not None
            else advertisement_id
        )

        if resolved_pid is None:
            assert advertisement_id is not None
            permitted = self.policy_registry.storable_providers()
            if not permitted:
                return _empty_related_page(
                    "same_fanpage",
                    str(advertisement_id),
                    page_size=page_size,
                )
            identity = await self._resolve_ad_page(advertisement_id, permitted)
            if identity is None:
                return _empty_related_page(
                    "same_fanpage",
                    str(advertisement_id),
                    page_size=page_size,
                )
            resolved_plat, resolved_pid = identity

        base = filters or LocalSearchFilters()
        if base.page_id is not None and base.page_id != resolved_pid:
            raise InvalidFanpageQueryError()
        if base.platform is not None and base.platform != resolved_plat:
            raise InvalidFanpageQueryError()

        merged_filters = base.model_copy(
            update={
                "page_id": resolved_pid,
                "platform": resolved_plat,
                "exclude_advertisement_id": effective_exclude,
            }
        )
        reference = f"{resolved_plat}:{resolved_pid}"
        return await self._execute_related_search(
            reason="same_fanpage",
            reference=reference,
            note=f"Same authorized Fanpage ({reference})",
            filters=merged_filters,
            sort_by=sort_by,
            sort_direction=sort_direction,
            page_size=page_size,
            cursor=cursor,
        )

    async def related_by_domain(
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
        """List authorized local ads sharing a verified product domain or URL."""

        if domain is None and advertisement_id is None:
            raise InvalidDomainInputError()

        effective_exclude = (
            exclude_advertisement_id
            if exclude_advertisement_id is not None
            else advertisement_id
        )
        base = filters or LocalSearchFilters()
        if (
            base.domain is not None
            or base.verified_domain is not None
            or base.verified_domains_any is not None
        ):
            raise InvalidDomainInputError()

        if domain is not None:
            parsed, reason = inspect_domain_or_url_input(domain)
            if parsed is None:
                if reason == "excluded_domain":
                    raise ExcludedDomainError()
                raise InvalidDomainInputError()
            target_domain = (
                parsed.canonical_hostname
                if scope == "hostname" and parsed.is_subdomain
                else parsed.registrable_domain
            )
            merged_filters = base.model_copy(
                update={
                    "domain": target_domain,
                    "domain_match_mode": "exact",
                    "exclude_advertisement_id": effective_exclude,
                }
            )
            return await self._execute_related_search(
                reason="same_verified_domain",
                reference=target_domain,
                note=f"Same verified product domain ({target_domain})",
                filters=merged_filters,
                sort_by=sort_by,
                sort_direction=sort_direction,
                page_size=page_size,
                cursor=cursor,
            )

        assert advertisement_id is not None
        permitted = self.policy_registry.storable_providers()
        if not permitted:
            return _empty_related_page(
                "same_verified_domain",
                str(advertisement_id),
                page_size=page_size,
            )
        domains = await self._resolve_ad_domains(advertisement_id, permitted)
        if not domains:
            return _empty_related_page(
                "same_verified_domain",
                str(advertisement_id),
                page_size=page_size,
            )

        reference = ",".join(domains)
        if len(domains) == 1:
            merged_filters = base.model_copy(
                update={
                    "domain": domains[0],
                    "domain_match_mode": "exact",
                    "exclude_advertisement_id": effective_exclude,
                }
            )
        else:
            merged_filters = base.model_copy(
                update={
                    "verified_domains_any": list(domains),
                    "exclude_advertisement_id": effective_exclude,
                }
            )
        return await self._execute_related_search(
            reason="same_verified_domain",
            reference=reference,
            note=f"Shared verified domain(s): {reference}",
            filters=merged_filters,
            sort_by=sort_by,
            sort_direction=sort_direction,
            page_size=page_size,
            cursor=cursor,
        )

    async def related_by_creative_group(
        self,
        *,
        creative_group_id: UUID | None = None,
        advertisement_id: UUID | None = None,
        exclude_advertisement_id: UUID | None = None,
        filters: LocalSearchFilters | None = None,
        sort_by: LocalSortField | None = None,
        sort_direction: LocalSortDirection = "desc",
        page_size: int = 20,
        cursor: str | None = None,
    ) -> RelatedAdsPage:
        """List authorized local ads belonging to the same creative duplicate group."""

        if creative_group_id is None and advertisement_id is None:
            raise DuplicateInputError()

        effective_exclude = (
            exclude_advertisement_id
            if exclude_advertisement_id is not None
            else advertisement_id
        )
        resolved_group_id = creative_group_id
        if resolved_group_id is None:
            assert advertisement_id is not None
            permitted = self.policy_registry.storable_providers()
            if not permitted:
                return _empty_related_page(
                    "same_creative_group",
                    str(advertisement_id),
                    page_size=page_size,
                )
            resolved_group_id = await self._resolve_ad_group(advertisement_id, permitted)
            if resolved_group_id is None:
                return _empty_related_page(
                    "same_creative_group",
                    str(advertisement_id),
                    page_size=page_size,
                )

        base = filters or LocalSearchFilters()
        if (
            base.creative_group_id is not None
            and base.creative_group_id != resolved_group_id
        ):
            raise DuplicateInputError()

        merged_filters = base.model_copy(
            update={
                "creative_group_id": resolved_group_id,
                "exclude_advertisement_id": effective_exclude,
            }
        )
        return await self._execute_related_search(
            reason="same_creative_group",
            reference=str(resolved_group_id),
            note=f"Same authorized creative group ({resolved_group_id})",
            filters=merged_filters,
            sort_by=sort_by,
            sort_direction=sort_direction,
            page_size=page_size,
            cursor=cursor,
        )

    async def _execute_related_search(
        self,
        *,
        reason: RelationReason,
        reference: str,
        note: str,
        filters: LocalSearchFilters,
        sort_by: LocalSortField | None,
        sort_direction: LocalSortDirection,
        page_size: int,
        cursor: str | None,
    ) -> RelatedAdsPage:
        local_query = LocalSearchQuery(
            filters=filters,
            sort_by=sort_by,
            sort_direction=sort_direction,
            page_size=page_size,
            cursor=cursor,
        )
        resp = await self._local_search_service.search(
            local_query, execution_mode="local_only"
        )
        return RelatedAdsPage(
            relation_reason=reason,
            relation_reference=reference,
            items=[
                RelatedAdItem(
                    ad=ad,
                    relation_reason=reason,
                    relation_reference=reference,
                    relation_note=note,
                )
                for ad in resp.items
            ],
            returned_count=resp.returned_count,
            has_more=resp.has_more,
            next_cursor=resp.next_cursor,
            query_fingerprint=resp.query_fingerprint,
            upstream_attempted=resp.upstream_attempted,
            gateway_requests_made=resp.gateway_requests_made,
        )

    async def _resolve_ad_page(
        self, ad_id: UUID, permitted: frozenset[str]
    ) -> tuple[str, str] | None:
        now_utc = self._clock().astimezone(UTC)
        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    return await AdvertisementRepository(
                        session
                    ).get_authorized_page_identity(
                        ad_id,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

    async def _resolve_ad_domains(
        self, ad_id: UUID, permitted: frozenset[str]
    ) -> tuple[str, ...]:
        now_utc = self._clock().astimezone(UTC)
        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    return await DomainRepository(
                        session
                    ).get_authorized_registrable_domains_for_advertisement(
                        ad_id,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

    async def _resolve_ad_group(
        self, ad_id: UUID, permitted: frozenset[str]
    ) -> UUID | None:
        now_utc = self._clock().astimezone(UTC)
        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    return await DuplicateRepository(
                        session
                    ).get_authorized_group_id_for_advertisement(
                        ad_id,
                        algorithm_version=ALGORITHM_VERSION,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None


def _empty_related_page(
    reason: RelationReason, reference: str, *, page_size: int
) -> RelatedAdsPage:
    fp = hashlib.sha256(f"{reason}:{reference}:{page_size}".encode()).hexdigest()
    return RelatedAdsPage(
        relation_reason=reason,
        relation_reference=reference,
        items=[],
        returned_count=0,
        has_more=False,
        next_cursor=None,
        query_fingerprint=fp,
    )
