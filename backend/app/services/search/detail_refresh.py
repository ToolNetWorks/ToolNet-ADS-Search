"""Cross-user single-flight and successful detail freshness without a new cache."""

import hashlib
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from backend.app.repositories.ad_detail import AdDetailRepository
from backend.app.services.auth.rate_limit import SessionFactory


@dataclass
class DetailRefreshLease:
    acquired: bool
    succeeded: bool = False


@asynccontextmanager
async def detail_refresh_lease(
    session_factory: SessionFactory, *, platform: str, library_id: str, ttl: int,
) -> AsyncIterator[DetailRefreshLease]:
    digest = hashlib.sha256(f"{platform}:{library_id}".encode()).hexdigest()
    key = f"ad_detail_refresh:{digest}"
    token = secrets.randbelow(2_000_000_000) + 1
    async with session_factory() as session:
        claimed = await AdDetailRepository(session).claim(key, token=token, now=datetime.now(UTC))
    if not claimed:
        yield DetailRefreshLease(acquired=False)
        return
    lease = DetailRefreshLease(acquired=True)
    try:
        yield lease
    except BaseException:
        async with session_factory() as session:
            await AdDetailRepository(session).settle(key, token=token, now=datetime.now(UTC), ttl=300)
        raise
    else:
        async with session_factory() as session:
            await AdDetailRepository(session).settle(
                key, token=token, now=datetime.now(UTC), ttl=ttl if lease.succeeded else 300,
            )
