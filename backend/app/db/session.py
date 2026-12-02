from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.app.core.config import Settings, get_settings

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _create_search_engine(settings: Settings) -> AsyncEngine:
    database_url = settings.search_database_url
    if database_url is None:
        raise RuntimeError("The ADS Search database is not configured.")

    # AsyncPG does not implement libpq's channel_binding URL argument. Enforce
    # SSL independently and disable driver prepared-statement caches for Neon.
    url = (
        make_url(database_url.get_secret_value())
        .set(drivername="postgresql+asyncpg")
        .difference_update_query(
            ["channel_binding", "sslmode", "ssl", "prepared_statement_cache_size"]
        )
        .update_query_dict({"prepared_statement_cache_size": "0"})
    )

    return create_async_engine(
        url,
        echo=False,
        hide_parameters=True,
        pool_pre_ping=True,
        pool_size=settings.search_db_pool_size,
        max_overflow=settings.search_db_max_overflow,
        pool_timeout=settings.search_db_pool_timeout,
        pool_recycle=settings.search_db_pool_recycle,
        connect_args={
            "ssl": True,
            "command_timeout": settings.search_db_query_timeout,
            "statement_cache_size": 0,
        },
    )


def get_search_engine() -> AsyncEngine:
    """Lazily construct a pooled engine; constructing it never connects."""

    global _engine
    if _engine is None:
        _engine = _create_search_engine(get_settings())
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the lazily initialized application session factory."""

    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            get_search_engine(), expire_on_commit=False, autoflush=False
        )
    return _session_factory


@asynccontextmanager
async def session_transaction() -> AsyncIterator[AsyncSession]:
    """Own one atomic transaction; commit once or roll back the entire batch."""

    factory = get_session_factory()
    async with factory.begin() as session:
        yield session


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """Yield an application session without silently committing its work."""

    factory = get_session_factory()
    async with factory() as session:
        yield session


async def dispose_search_database() -> None:
    """Dispose an initialized engine; safe when the application stayed offline."""

    global _engine, _session_factory
    engine, _engine, _session_factory = _engine, None, None
    if engine is not None:
        await engine.dispose()
