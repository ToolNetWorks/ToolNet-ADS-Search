from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import monotonic

from sqlalchemy import event, exc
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

    # Pass TLS directly to asyncpg. Neon poolers support protocol-level prepares.
    url = (
        make_url(database_url.get_secret_value())
        .set(drivername="postgresql+asyncpg")
        .difference_update_query(
            ["channel_binding", "sslmode", "ssl", "prepared_statement_cache_size"]
        )
    )

    host = url.host or ""
    connect_args = {"ssl": True, "command_timeout": settings.search_db_query_timeout}
    neon_pool = host.endswith(".neon.tech") and host.split(".")[0].endswith("-pooler")
    if not neon_pool:
        url = url.update_query_dict({"prepared_statement_cache_size": "0"})
        connect_args["statement_cache_size"] = 0

    engine = create_async_engine(
        url,
        echo=False,
        hide_parameters=True,
        pool_pre_ping=not neon_pool,
        pool_size=settings.search_db_pool_size,
        max_overflow=settings.search_db_max_overflow,
        pool_timeout=settings.search_db_pool_timeout,
        pool_recycle=settings.search_db_pool_recycle,
        connect_args=connect_args,
    )

    if neon_pool:
        @event.listens_for(engine.sync_engine, "checkin")
        def mark_last_use(connection, record):
            if connection is not None:
                record.info["last_use"] = monotonic()

        @event.listens_for(engine.sync_engine, "checkout")
        def ping_idle_driver(connection, record, proxy):
            driver = connection.driver_connection
            if driver.is_closed():
                raise exc.DisconnectionError()
            # Sequential reads in the same second have already exercised this socket.
            if monotonic() - record.info.get("last_use", 0) < 1:
                return
            try:
                connection.run_async(lambda active: active.fetchval("SELECT 1"))
            except Exception as error:
                if driver.is_closed() or isinstance(error, (OSError, TimeoutError)):
                    raise exc.DisconnectionError() from error
                if engine.dialect.is_disconnect(error, connection, None):
                    raise exc.DisconnectionError() from error
                raise
    return engine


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
async def single_statement_read() -> AsyncIterator[AsyncSession]:
    """Execute an independent SELECT without a separate transaction round trip."""
    engine = get_search_engine().execution_options(isolation_level="AUTOCOMMIT")
    async with AsyncSession(engine) as session:
        yield session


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
