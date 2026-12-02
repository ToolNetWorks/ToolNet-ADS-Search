from __future__ import annotations

import asyncio
import ipaddress
import os
from logging.config import fileConfig
from typing import cast

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import async_engine_from_config

from backend.app.core.config import get_settings
from backend.app.db.base import Base
from backend.app.models import (  # noqa: F401 — register the complete schema.
    AdminAuditLogRow,
    AdminPolicyConfigRow,
    AdTrackingSnapshot,
    Advertisement,
    AdvertisementAnalytics,
    AdvertisementMetricEstimate,
    AdvertisementMetricEvidence,
    AdvertisementObservation,
    AdvertisementProductEvidence,
    AdvertisementScore,
    AdvertisementSource,
    ApiRateLimitBucket,
    BenchmarkRecordRow,
    CampaignDraftRow,
    CollectorJob,
    Creative,
    CreativeGroup,
    CreativeGroupMember,
    CreativeGroupSnapshotMember,
    CreativeGroupSnapshotRecord,
    DiscoveryTelemetryDailyRow,
    Domain,
    Fanpage,
    FanpageTrackingSnapshot,
    FavoriteAdvertisementRow,
    FavoriteCollectionItemRow,
    FavoriteCollectionRow,
    IngestionBatch,
    MediaDownloadLedgerRow,
    PaymentTransactionRow,
    PaymentWebhookEventRow,
    SearchHistoryRow,
    SubscriptionPlanRow,
    Tenant,
    TenantSubscriptionRow,
    UsageDailyCounterRow,
    UsageLedgerEntryRow,
    User,
    UserSession,
    ad_snapshot_domains,
)

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _test_database_url() -> URL:
    """Allow test migrations only against the specifically named local database."""

    raw_url = os.environ.get("TASK_06_1_TEST_DATABASE_URL")
    if not raw_url:
        raise RuntimeError(
            "APP_ENV=testing requires an explicit, isolated PostgreSQL test database."
        )

    try:
        url = make_url(raw_url)
        address = ipaddress.ip_address(url.host or "")
    except ValueError:
        raise RuntimeError(
            "The explicit PostgreSQL test database must use a literal loopback IP."
        ) from None

    if (
        not address.is_loopback
        or url.drivername not in {"postgresql", "postgresql+asyncpg"}
        or url.database
        not in {"toolnet_ads_search_test", "toolnet_ads_search_migration_test"}
        or url.username != "toolnet_search_test"
    ):
        raise RuntimeError(
            "Test migrations are restricted to the isolated loopback PostgreSQL test database."
        )
    return (
        url.set(drivername="postgresql+asyncpg")
        .difference_update_query(
            ["ssl", "sslmode", "channel_binding", "prepared_statement_cache_size"]
        )
        .update_query_dict({"prepared_statement_cache_size": "0"})
    )


def _migration_database_url() -> URL:
    settings = get_settings()
    if settings.app_env == "testing":
        return _test_database_url()

    secret = settings.search_direct_database_url
    if secret is None:
        raise RuntimeError(
            "Alembic requires the verified direct ADS Search Neon connection."
        )

    source_url = make_url(secret.get_secret_value())
    source_host = (source_url.host or "").casefold()
    if (
        not source_host.startswith("ep-")
        or not source_host.endswith(".neon.tech")
        or source_host.split(".", 1)[0].endswith("-pooler")
        or (source_url.database or "").casefold().replace("_", "-")
        != "toolnet-ads-search"
    ):
        raise RuntimeError(
            "Alembic requires the direct endpoint for the dedicated ADS Search Neon database."
        )

    return (
        source_url.set(drivername="postgresql+asyncpg")
        .difference_update_query(
            ["sslmode", "channel_binding", "ssl", "prepared_statement_cache_size"]
        )
        .update_query_dict({"prepared_statement_cache_size": "0"})
    )


def _migration_connect_args(settings) -> dict[str, object]:
    if settings.app_env == "testing":
        return {
            "command_timeout": settings.search_db_query_timeout,
            "statement_cache_size": 0,
        }
    return {
        "ssl": True,
        "command_timeout": settings.search_db_query_timeout,
        "statement_cache_size": 0,
    }


def run_migrations_offline() -> None:
    url = _migration_database_url().render_as_string(hide_password=True)
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_schemas=False,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        render_item=_render_migration_item,
        include_schemas=False,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _render_migration_item(item_type, item, autogen_context):
    """Keep UTC runtime validation while generating ordinary portable SQL types."""

    from backend.app.db.base import UTCDateTime

    if item_type == "type" and isinstance(item, UTCDateTime):
        return "sa.DateTime(timezone=True)"
    return False


async def run_migrations_online() -> None:
    settings = get_settings()
    url = _migration_database_url()
    # Store the URL only in Alembic's in-memory configuration; never print it.
    config.set_main_option(
        "sqlalchemy.url",
        url.render_as_string(hide_password=False).replace("%", "%%"),
    )
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=_migration_connect_args(settings),
        echo=False,
        hide_parameters=True,
    )

    try:
        async with connectable.connect() as connection:
            if settings.app_env != "testing":
                identity = await connection.exec_driver_sql(
                    "SELECT current_database(), current_user, "
                    "current_setting('server_version_num'), "
                    "current_setting('transaction_read_only')"
                )
                database_identity = cast(tuple[str, str, str, str], identity.one())
                database_name = database_identity[0]
                database_user = database_identity[1]
                pg_version = database_identity[2]
                read_only = database_identity[3]
                expected = (url.database or "").replace("_", "-").casefold()
                actual = database_name.replace("_", "-").casefold()
                expected_user = url.username or ""
                if (
                    actual != "toolnet-ads-search"
                    or actual != expected
                    or database_user != expected_user
                ):
                    raise RuntimeError(
                        "Refusing migration: the connected database is not the configured "
                        "dedicated ADS Search database."
                    )
                if read_only == "on":
                    raise RuntimeError(
                        "Refusing migration: the ADS Search database is read-only."
                    )
                if not database_user or int(pg_version) < 140000:
                    raise RuntimeError(
                        "Refusing migration: the ADS Search PostgreSQL server is unsupported."
                    )

                migration_table = await connection.exec_driver_sql(
                    "SELECT to_regclass(format('%I.alembic_version', current_schema()))"
                )
                has_migration_history = migration_table.scalar_one() is not None

                if not has_migration_history:
                    existing_tables = await connection.exec_driver_sql(
                        "SELECT count(*) FROM information_schema.tables "
                        "WHERE table_schema = current_schema() "
                        "AND table_type = 'BASE TABLE' "
                        "AND table_name <> 'alembic_version'"
                    )
                    if existing_tables.scalar_one() != 0:
                        raise RuntimeError(
                            "Refusing first migration: the target schema is not empty."
                        )

            # The target checks above autobegin a read-only transaction. Finish
            # it before Alembic creates and owns the migration transaction.
            await connection.commit()
            await connection.run_sync(_run_migrations)
    finally:
        await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
