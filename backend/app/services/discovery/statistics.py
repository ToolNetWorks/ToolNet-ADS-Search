"""ADS Library aggregate statistics service (on-demand, never on browse)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.repositories.discovery import DiscoveryRepository
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.discovery.library import NEW_ADS_WINDOW_DAYS
from backend.app.services.discovery.schemas import (
    LibraryStatistics,
    ProviderStatistic,
    StatisticsRequest,
)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AdsLibraryStatisticsService:
    """Compute bounded, source-policy-enforced local ADS repository metrics."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        session_factory: SessionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._clock = clock or _utc_now

    async def get_statistics(
        self, request: StatisticsRequest | None = None
    ) -> LibraryStatistics:
        """Compute local library summary counts explicitly on demand."""

        req = request or StatisticsRequest()
        now_utc = self._clock().astimezone(UTC)
        as_of_date = now_utc.date()
        cutoff_date = as_of_date - timedelta(days=NEW_ADS_WINDOW_DAYS - 1)
        permitted_providers = self.policy_registry.storable_providers()
        if not permitted_providers:
            return LibraryStatistics(
                computed_at=now_utc,
                scope_country=req.country,
                scope_platform=req.platform,
                permitted_providers=[],
                total_valid_ads=0,
                active_ads=0,
                stopped_ads=0,
                unknown_status_ads=0,
                new_ads_5d=0,
                new_ads_cutoff_date=cutoff_date,
                total_fanpages=0,
                total_creatives=0,
                last_observed_at=None,
                by_provider=[],
            )

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    snapshot = await DiscoveryRepository(session).get_statistics(
                        permitted_providers=permitted_providers,
                        provider_allowed_countries=(
                            self.policy_registry.allowed_countries_by_provider()
                        ),
                        evaluated_at=now_utc,
                        new_ads_cutoff_date=cutoff_date,
                        as_of_date=as_of_date,
                        country_code=req.country,
                        platform=req.platform,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        return LibraryStatistics(
            computed_at=now_utc,
            scope_country=req.country,
            scope_platform=req.platform,
            permitted_providers=sorted(permitted_providers),
            total_valid_ads=snapshot.total_valid_ads,
            active_ads=snapshot.active_ads,
            stopped_ads=snapshot.stopped_ads,
            unknown_status_ads=snapshot.unknown_status_ads,
            new_ads_5d=snapshot.new_ads_5d,
            new_ads_cutoff_date=cutoff_date,
            total_fanpages=snapshot.total_fanpages,
            total_creatives=snapshot.total_creatives,
            last_observed_at=snapshot.last_observed_at,
            by_provider=[
                ProviderStatistic(
                    provider=row.provider,
                    ad_count=row.ad_count,
                    active_count=row.active_count,
                    stopped_count=row.stopped_count,
                    unknown_count=row.unknown_count,
                    last_observed_at=row.last_observed_at,
                )
                for row in snapshot.by_provider
            ],
        )
