"""Single-ad detail leases reuse the existing durable request-bucket table."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import AdvertisementObservation
from backend.app.models.user import ApiRateLimitBucket

LEASE_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class AdDetailRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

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

    async def reach_history(self, ad_id: UUID, *, providers: frozenset[str]) -> list[dict[str, Any]]:
        rows = await self.session.execute(
            select(AdvertisementObservation.provider, AdvertisementObservation.observed_at,
                   AdvertisementObservation.source_metadata)
            .where(AdvertisementObservation.advertisement_id == ad_id,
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
