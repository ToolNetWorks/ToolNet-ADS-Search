"""Bounded aggregate statistics repository for ADS Library discovery."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import and_, case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import (
    Advertisement,
    AdvertisementSource,
    Creative,
    DiscoveryTelemetryDailyRow,
)
from backend.app.repositories.source_policy import advertisement_source_policy_predicate


@dataclass(frozen=True)
class ProviderStatisticsRow:
    provider: str
    ad_count: int
    active_count: int
    stopped_count: int
    unknown_count: int
    last_observed_at: datetime | None


@dataclass(frozen=True)
class LibraryStatisticsSnapshot:
    total_valid_ads: int
    active_ads: int
    stopped_ads: int
    unknown_status_ads: int
    new_ads_5d: int
    total_fanpages: int
    total_creatives: int
    last_observed_at: datetime | None
    by_provider: tuple[ProviderStatisticsRow, ...]


class DiscoveryRepository:
    """Aggregate read-only ADS Library statistics enforced by source policy."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_statistics(
        self,
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        new_ads_cutoff_date: date,
        as_of_date: date,
        country_code: str | None = None,
        platform: str | None = None,
    ) -> LibraryStatisticsSnapshot:
        """Compute bounded aggregate metrics over authorized displayable ads."""

        if not permitted_providers:
            return LibraryStatisticsSnapshot(
                total_valid_ads=0,
                active_ads=0,
                stopped_ads=0,
                unknown_status_ads=0,
                new_ads_5d=0,
                total_fanpages=0,
                total_creatives=0,
                last_observed_at=None,
                by_provider=(),
            )

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        scope_predicates = [policy_pred]
        if country_code is not None:
            scope_predicates.append(Advertisement.country_code == country_code)
        if platform is not None:
            scope_predicates.append(Advertisement.platform == platform.casefold())

        new_5d_cond = and_(
            Advertisement.start_date.is_not(None),
            Advertisement.start_date >= new_ads_cutoff_date,
            Advertisement.start_date <= as_of_date,
        )
        fanpage_key = case(
            (
                Advertisement.page_id.is_not(None),
                Advertisement.platform + ":" + Advertisement.page_id,
            ),
            else_=None,
        )

        summary_stmt = select(
            func.count(Advertisement.id).label("total_valid_ads"),
            func.count(Advertisement.id)
            .filter(Advertisement.status == "active")
            .label("active_ads"),
            func.count(Advertisement.id)
            .filter(Advertisement.status.in_(("inactive", "paused")))
            .label("stopped_ads"),
            func.count(Advertisement.id)
            .filter(Advertisement.status == "unknown")
            .label("unknown_status_ads"),
            func.count(Advertisement.id).filter(new_5d_cond).label("new_ads_5d"),
            func.count(func.distinct(fanpage_key)).label("total_fanpages"),
            func.max(Advertisement.last_seen_at).label("last_observed_at"),
        ).where(*scope_predicates)

        summary_row = (await self.session.execute(summary_stmt)).one()

        creatives_stmt = (
            select(func.count(Creative.id))
            .select_from(Creative)
            .join(Advertisement, Advertisement.id == Creative.advertisement_id)
            .where(
                *scope_predicates,
                Creative.source_provider.in_(sorted(permitted_providers)),
            )
        )
        total_creatives = int((await self.session.scalar(creatives_stmt)) or 0)

        provider_stmt = (
            select(
                AdvertisementSource.provider,
                func.count(Advertisement.id).label("ad_count"),
                func.count(Advertisement.id)
                .filter(Advertisement.status == "active")
                .label("active_count"),
                func.count(Advertisement.id)
                .filter(Advertisement.status.in_(("inactive", "paused")))
                .label("stopped_count"),
                func.count(Advertisement.id)
                .filter(Advertisement.status == "unknown")
                .label("unknown_count"),
                func.max(Advertisement.last_seen_at).label("last_observed_at"),
            )
            .select_from(Advertisement)
            .join(
                AdvertisementSource,
                AdvertisementSource.advertisement_id == Advertisement.id,
            )
            .where(*scope_predicates)
            .group_by(AdvertisementSource.provider)
            .order_by(AdvertisementSource.provider.asc())
        )
        provider_rows = tuple(
            ProviderStatisticsRow(
                provider=row.provider,
                ad_count=int(row.ad_count),
                active_count=int(row.active_count),
                stopped_count=int(row.stopped_count),
                unknown_count=int(row.unknown_count),
                last_observed_at=row.last_observed_at,
            )
            for row in (await self.session.execute(provider_stmt)).all()
        )

        return LibraryStatisticsSnapshot(
            total_valid_ads=int(summary_row.total_valid_ads or 0),
            active_ads=int(summary_row.active_ads or 0),
            stopped_ads=int(summary_row.stopped_ads or 0),
            unknown_status_ads=int(summary_row.unknown_status_ads or 0),
            new_ads_5d=int(summary_row.new_ads_5d or 0),
            total_fanpages=int(summary_row.total_fanpages or 0),
            total_creatives=total_creatives,
            last_observed_at=summary_row.last_observed_at,
            by_provider=provider_rows,
        )


class DiscoveryTelemetryRepository:
    """Atomic UTC daily counters tracking Discovery Feed serves and search provenance."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def increment_daily_counters(
        self,
        *,
        day_utc: date,
        discovery_feed_serves: int = 0,
        local_search_served: int = 0,
        gateway_search_served: int = 0,
        now: datetime | None = None,
    ) -> None:
        if (
            discovery_feed_serves <= 0
            and local_search_served <= 0
            and gateway_search_served <= 0
        ):
            return
        timestamp = (now or datetime.now(UTC)).astimezone(UTC)
        stmt = (
            pg_insert(DiscoveryTelemetryDailyRow)
            .values(
                telemetry_day_utc=day_utc,
                discovery_feed_serves=max(0, discovery_feed_serves),
                local_search_served=max(0, local_search_served),
                gateway_search_served=max(0, gateway_search_served),
                updated_at=timestamp,
            )
            .on_conflict_do_update(
                index_elements=[DiscoveryTelemetryDailyRow.telemetry_day_utc],
                set_={
                    "discovery_feed_serves": DiscoveryTelemetryDailyRow.discovery_feed_serves
                    + max(0, discovery_feed_serves),
                    "local_search_served": DiscoveryTelemetryDailyRow.local_search_served
                    + max(0, local_search_served),
                    "gateway_search_served": DiscoveryTelemetryDailyRow.gateway_search_served
                    + max(0, gateway_search_served),
                    "updated_at": timestamp,
                },
            )
        )
        await self.session.execute(stmt)
