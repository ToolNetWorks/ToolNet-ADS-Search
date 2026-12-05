"""Single-ad detail leases reuse the existing durable request-bucket table."""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import (
    Advertisement,
    AdvertisementObservation,
    AdvertisementSource,
)
from backend.app.models.user import ApiRateLimitBucket
from backend.app.repositories.source_policy import (
    observation_within_retention,
    valid_source_row_predicate,
)

LEASE_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class AdDetailRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def published_observation(
        self, *, platform: str, library_id: str, page_id: str, country: str,
        provider: str, observation_id: UUID, now: datetime,
    ) -> AdvertisementObservation | None:
        """Read only the approved snapshot while its underlying source grant is valid."""
        obs = AdvertisementObservation
        query = select(obs).join(Advertisement, Advertisement.id == obs.advertisement_id).join(
            AdvertisementSource, (AdvertisementSource.advertisement_id == obs.advertisement_id)
            & (AdvertisementSource.provider == obs.provider),
        ).where(
            observation_within_retention(now), obs.id == observation_id, obs.provider == provider, Advertisement.platform == platform,
            Advertisement.library_id == library_id, Advertisement.page_id == page_id,
            Advertisement.country_code == country, valid_source_row_predicate(
                permitted_providers=frozenset({provider}), evaluated_at=now,
                provider_allowed_countries={provider: frozenset({country})},
            ),
        )
        return await self.session.scalar(query)

    async def claim(self, key: str, *, token: int, now: datetime) -> bool:
        statement = (
            insert(ApiRateLimitBucket)
            .values(scope_key=key, window_seconds=1, window_start=LEASE_EPOCH,
                    request_count=token, expires_at=now + timedelta(seconds=240))
            .on_conflict_do_update(
                constraint="uq_api_rate_limit_buckets_rate_limit_bucket_identity",
                set_={"request_count": token, "expires_at": now + timedelta(seconds=240)},
                where=ApiRateLimitBucket.expires_at <= now,
            )
            .returning(ApiRateLimitBucket.id)
        )
        return await self.session.scalar(statement) is not None

    async def settle(self, key: str, *, token: int, now: datetime, ttl: int) -> None:
        await self.session.execute(
            update(ApiRateLimitBucket)
            .where(ApiRateLimitBucket.scope_key == key, ApiRateLimitBucket.window_seconds == 1,
                   ApiRateLimitBucket.window_start == LEASE_EPOCH, ApiRateLimitBucket.request_count == token)
            .values(expires_at=now + timedelta(seconds=ttl))
        )

    async def reach_history(
        self, ad_id: UUID, *, providers: frozenset[str], now: datetime,
        countries: Mapping[str, frozenset[str] | None],
    ) -> list[dict[str, Any]]:
        rows = await self.session.execute(
            select(AdvertisementObservation.provider, AdvertisementObservation.observed_at,
                   AdvertisementObservation.source_metadata)
            .join(Advertisement, Advertisement.id == AdvertisementObservation.advertisement_id)
            .join(AdvertisementSource, (AdvertisementSource.advertisement_id == Advertisement.id)
                  & (AdvertisementSource.provider == AdvertisementObservation.provider))
            .where(observation_within_retention(now), valid_source_row_predicate(permitted_providers=providers, evaluated_at=now,
                                              provider_allowed_countries=countries),
                   AdvertisementObservation.advertisement_id == ad_id,
                   AdvertisementObservation.provider.in_(providers),
                   AdvertisementObservation.is_verified_observation.is_(True))
            .order_by(AdvertisementObservation.observed_at.desc()).limit(60)
        )
        result = []
        for row in rows:
            facts = (row.source_metadata or {}).get("ad_transparency", {})
            value = facts.get("eu_total_reach")
            if type(value) is not int or value < 0:
                continue
            result.append({"observed_at": row.observed_at.isoformat(), "provider": row.provider,
                           "scope": "EU", "reach": value})
        return list(reversed(result))
