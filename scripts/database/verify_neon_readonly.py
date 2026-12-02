#!/usr/bin/env python3
"""Read-only verification helper for the dedicated ToolNet ADS Search Neon database.

Connects ONLY via SEARCH_DATABASE_URL (pooled) in `SET TRANSACTION READ ONLY` mode,
never writes data, and never prints secrets or connection strings.
"""

from __future__ import annotations

import asyncio
import sys

from sqlalchemy import text

from backend.app import models as _models  # noqa: F401
from backend.app.core.config import get_settings
from backend.app.db.base import Base
from backend.app.db.session import dispose_search_database, get_search_engine


async def main() -> int:
    settings = get_settings()
    if settings.search_database_url is None:
        print("ERROR: SEARCH_DATABASE_URL is not configured.", file=sys.stderr)
        return 2

    engine = get_search_engine()
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SET TRANSACTION READ ONLY"))

            db_name: str = str(
                (await conn.execute(text("SELECT current_database()"))).scalar_one()
            )
            pg_version: str = str(
                (await conn.execute(text("SHOW server_version"))).scalar_one()
            )
            alembic_rev: str = str(
                (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
            )

            expected_tables = sorted(Base.metadata.tables.keys())
            table_query = await conn.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public' AND tablename != 'alembic_version'"
                )
            )
            existing_set: set[str] = set()
            for row in table_query.fetchall():
                existing_set.add(str(row[0]))
            missing = [t for t in expected_tables if t not in existing_set]
            if missing:
                print(f"ERROR: Missing tables: {missing}", file=sys.stderr)
                return 1

            nonzero: dict[str, int] = {}
            for table in expected_tables:
                cnt: int = int(
                    (await conn.execute(text(f'SELECT COUNT(*) FROM "{table}"'))).scalar_one()
                )
                if cnt > 0:
                    nonzero[table] = cnt

            print(f"database={db_name} pg_version={pg_version} alembic_head={alembic_rev}")
            print(f"orm_tables_verified={len(expected_tables)} nonzero_tables={nonzero}")
            print(
                "live_flags="
                f"ads:{settings.ads_live_requests_enabled},"
                f"vision:{settings.vision_live_requests_enabled},"
                f"collector:{settings.collector_live_requests_enabled},"
                f"video_source:{settings.video_source_live_requests_enabled},"
                f"retention_cleanup:{settings.ads_retention_cleanup_enabled}"
            )
            return 0
    finally:
        await dispose_search_database()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
