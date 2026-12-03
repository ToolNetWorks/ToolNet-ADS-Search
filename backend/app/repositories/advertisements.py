from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, case, func, literal_column, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import Advertisement, AdvertisementSource
from backend.app.repositories.base import BaseRepository
from backend.app.repositories.source_policy import (
    advertisement_source_policy_predicate,
    valid_source_row_predicate,
)
from backend.app.utils.text_normalization import normalize_optional_search_text
from backend.app.utils.url_safety import public_url_for_storage


@dataclass(frozen=True)
class AdvertisementUpsert:
    """Validated advertisement payload for atomic bulk repository upserts."""

    platform: str
    library_id: str
    page_id: str | None
    title: str | None
    body: str | None
    description: str | None
    cta: str | None
    landing_url: str | None
    status: str
    start_date: date | None
    end_date: date | None
    publisher_platforms: list[str]
    country_code: str | None
    language: str | None
    category: str | None
    impressions_min: int | None
    impressions_max: int | None
    observed_at: datetime
    allow_last_seen_advance: bool = True


@dataclass(frozen=True)
class AdvertisementUpsertResult:
    """Per-advertisement atomic upsert outcome for batch counting."""

    id: UUID
    platform: str
    library_id: str
    last_seen_at: datetime
    was_inserted: bool
    was_updated: bool


@dataclass(frozen=True)
class TrackingPageTarget:
    """One authorized Page scope that can refresh many known ads at once."""

    platform: str
    page_id: str
    provider: str
    country_code: str | None
    oldest_ad_last_seen_at: datetime


class AdvertisementRepository(BaseRepository[Advertisement]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Advertisement)

    async def get_by_library_id(
        self, library_id: str, *, platform: str = "meta"
    ) -> Advertisement | None:
        statement = select(Advertisement).where(
            Advertisement.platform == platform,
            Advertisement.library_id == library_id,
        )
        return await self.session.scalar(statement)

    async def get_many_by_library_ids(
        self, keys: Sequence[tuple[str, str]]
    ) -> dict[tuple[str, str], Advertisement]:
        """Fetch existing ads matching `(platform, library_id)` in one query."""

        unique_keys = sorted(
            {(platform.strip().casefold(), library_id) for platform, library_id in keys}
        )
        if not unique_keys:
            return {}

        statement = select(Advertisement).where(
            tuple_(Advertisement.platform, Advertisement.library_id).in_(unique_keys)
        )
        rows = (await self.session.scalars(statement)).all()
        return {(row.platform, row.library_id): row for row in rows}

    async def list_due_tracking_page_targets(
        self,
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        stale_before: datetime,
        limit: int,
    ) -> list[TrackingPageTarget]:
        """Return stale authorized Page scopes for bounded worker refreshes."""

        if not permitted_providers or limit < 1:
            return []

        source_policy = valid_source_row_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        oldest_seen = func.min(Advertisement.last_seen_at).label("oldest_seen")
        statement = (
            select(
                Advertisement.platform,
                Advertisement.page_id,
                AdvertisementSource.provider,
                Advertisement.country_code,
                oldest_seen,
            )
            .join(
                AdvertisementSource,
                AdvertisementSource.advertisement_id == Advertisement.id,
            )
            .where(
                Advertisement.page_id.is_not(None),
                Advertisement.last_seen_at <= stale_before,
                source_policy,
            )
            .group_by(
                Advertisement.platform,
                Advertisement.page_id,
                AdvertisementSource.provider,
                Advertisement.country_code,
            )
            .order_by(oldest_seen.asc())
            .limit(limit)
        )
        rows = (await self.session.execute(statement)).all()
        return [
            TrackingPageTarget(
                platform=row.platform,
                page_id=row.page_id,
                provider=row.provider,
                country_code=row.country_code,
                oldest_ad_last_seen_at=row.oldest_seen,
            )
            for row in rows
            if row.page_id is not None and row.oldest_seen is not None
        ]

    async def upsert_many(
        self, records: Sequence[AdvertisementUpsert]
    ) -> list[AdvertisementUpsertResult]:
        """Atomically insert or conditionally update ads without N+1 queries."""

        if not records:
            return []

        existing_map = await self.get_many_by_library_ids(
            [(item.platform, item.library_id) for item in records]
        )
        results: list[AdvertisementUpsertResult] = []
        for allow_advance in (True, False):
            subset = [
                item
                for item in records
                if item.allow_last_seen_advance is allow_advance
            ]
            if not subset:
                continue
            ordered = sorted(
                subset,
                key=lambda item: (item.platform.strip().casefold(), item.library_id),
            )
            results.extend(
                await self._execute_upsert_group(
                    ordered,
                    allow_advance=allow_advance,
                    existing_map=existing_map,
                )
            )
        await self.session.flush()
        return results

    async def _execute_upsert_group(
        self,
        records: Sequence[AdvertisementUpsert],
        *,
        allow_advance: bool,
        existing_map: dict[tuple[str, str], Advertisement],
    ) -> list[AdvertisementUpsertResult]:
        values = [
            {
                "id": uuid4(),
                "platform": item.platform.strip().casefold(),
                "library_id": item.library_id,
                "page_id": item.page_id,
                "title": item.title,
                "body": item.body,
                "description": item.description,
                "title_normalized": normalize_optional_search_text(item.title),
                "body_normalized": normalize_optional_search_text(item.body),
                "description_normalized": normalize_optional_search_text(
                    item.description
                ),
                "cta": item.cta,
                "landing_url": public_url_for_storage(item.landing_url),
                "status": item.status,
                "start_date": item.start_date,
                "end_date": item.end_date,
                "publisher_platforms": sorted(
                    {
                        p.strip().casefold()
                        for p in item.publisher_platforms
                        if p.strip()
                    }
                ),
                "country_code": (
                    item.country_code.upper() if item.country_code else None
                ),
                "language": item.language,
                "category": item.category,
                "impressions_min": item.impressions_min,
                "impressions_max": item.impressions_max,
                "first_seen_at": item.observed_at,
                "last_seen_at": item.observed_at,
            }
            for item in records
        ]
        insert_stmt = pg_insert(Advertisement).values(values)
        excluded = insert_stmt.excluded
        set_clause = (
            self._fresh_update_clause(excluded)
            if allow_advance
            else self._cache_fill_clause(excluded)
        )
        statement: Any = insert_stmt.on_conflict_do_update(
            index_elements=["platform", "library_id"],
            set_=set_clause,
            where=or_(Advertisement.page_id.is_(None), excluded.page_id.is_(None),
                      Advertisement.page_id == excluded.page_id),
        ).returning(
            Advertisement.id,
            Advertisement.platform,
            Advertisement.library_id,
            Advertisement.last_seen_at,
            literal_column("xmax = 0").label("was_inserted"),
        )
        rows = (await self.session.execute(statement)).all()
        by_key = {
            (item.platform.strip().casefold(), item.library_id): item
            for item in records
        }
        outcomes: list[AdvertisementUpsertResult] = []
        for row in rows:
            was_inserted = bool(row.was_inserted)
            item = by_key[(row.platform, row.library_id)]
            existing = existing_map.get((row.platform, row.library_id))
            was_updated = _determine_was_updated(
                was_inserted=was_inserted,
                allow_advance=allow_advance,
                item=item,
                existing=existing,
            )
            outcomes.append(
                AdvertisementUpsertResult(
                    id=row.id,
                    platform=row.platform,
                    library_id=row.library_id,
                    last_seen_at=row.last_seen_at,
                    was_inserted=was_inserted,
                    was_updated=was_updated,
                )
            )
        return outcomes

    @staticmethod
    def _fresh_update_clause(excluded: Any) -> dict[str, Any]:
        is_not_older = excluded.last_seen_at >= Advertisement.last_seen_at
        has_impressions = or_(
            excluded.impressions_min.is_not(None),
            excluded.impressions_max.is_not(None),
        )
        has_platforms = func.jsonb_array_length(excluded.publisher_platforms) > 0

        def keep_newer_or_fill(column):
            return case(
                (
                    is_not_older,
                    func.coalesce(column, getattr(Advertisement, column.name)),
                ),
                else_=getattr(Advertisement, column.name),
            )

        start_date_expr = keep_newer_or_fill(excluded.start_date)
        end_date_expr = case(
            (
                and_(is_not_older, excluded.end_date.is_not(None)),
                case(
                    (
                        or_(
                            start_date_expr.is_(None),
                            excluded.end_date >= start_date_expr,
                        ),
                        excluded.end_date,
                    ),
                    else_=Advertisement.end_date,
                ),
            ),
            (
                and_(
                    is_not_older,
                    Advertisement.end_date.is_not(None),
                    start_date_expr.is_not(None),
                    Advertisement.end_date < start_date_expr,
                ),
                None,
            ),
            else_=Advertisement.end_date,
        )
        return {
            "page_id": keep_newer_or_fill(excluded.page_id),
            "title": keep_newer_or_fill(excluded.title),
            "body": keep_newer_or_fill(excluded.body),
            "description": keep_newer_or_fill(excluded.description),
            "title_normalized": case(
                (
                    is_not_older,
                    case(
                        (excluded.title.is_not(None), excluded.title_normalized),
                        else_=Advertisement.title_normalized,
                    ),
                ),
                else_=Advertisement.title_normalized,
            ),
            "body_normalized": case(
                (
                    is_not_older,
                    case(
                        (excluded.body.is_not(None), excluded.body_normalized),
                        else_=Advertisement.body_normalized,
                    ),
                ),
                else_=Advertisement.body_normalized,
            ),
            "description_normalized": case(
                (
                    is_not_older,
                    case(
                        (
                            excluded.description.is_not(None),
                            excluded.description_normalized,
                        ),
                        else_=Advertisement.description_normalized,
                    ),
                ),
                else_=Advertisement.description_normalized,
            ),
            "cta": keep_newer_or_fill(excluded.cta),
            "landing_url": keep_newer_or_fill(excluded.landing_url),
            "status": case(
                (and_(is_not_older, excluded.status != "unknown"), excluded.status),
                else_=Advertisement.status,
            ),
            "start_date": start_date_expr,
            "end_date": end_date_expr,
            "publisher_platforms": case(
                (and_(is_not_older, has_platforms), excluded.publisher_platforms),
                else_=Advertisement.publisher_platforms,
            ),
            "country_code": keep_newer_or_fill(excluded.country_code),
            "language": keep_newer_or_fill(excluded.language),
            "category": keep_newer_or_fill(excluded.category),
            "impressions_min": case(
                (and_(is_not_older, has_impressions), excluded.impressions_min),
                else_=Advertisement.impressions_min,
            ),
            "impressions_max": case(
                (and_(is_not_older, has_impressions), excluded.impressions_max),
                else_=Advertisement.impressions_max,
            ),
            "first_seen_at": Advertisement.first_seen_at,
            "last_seen_at": func.greatest(
                Advertisement.last_seen_at, excluded.last_seen_at
            ),
            "updated_at": case(
                (is_not_older, func.now()), else_=Advertisement.updated_at
            ),
        }

    @staticmethod
    def _cache_fill_clause(excluded: Any) -> dict[str, Any]:
        # Re-reading a cache hit without source timestamp fills NULL fields only
        # and never advances last_seen_at or overwrites existing non-null fields.
        no_existing_impressions = and_(
            Advertisement.impressions_min.is_(None),
            Advertisement.impressions_max.is_(None),
        )
        start_date_expr = func.coalesce(Advertisement.start_date, excluded.start_date)
        end_date_expr = case(
            (
                and_(
                    Advertisement.end_date.is_(None),
                    excluded.end_date.is_not(None),
                    or_(
                        start_date_expr.is_(None),
                        excluded.end_date >= start_date_expr,
                    ),
                ),
                excluded.end_date,
            ),
            else_=Advertisement.end_date,
        )
        return {
            "page_id": func.coalesce(Advertisement.page_id, excluded.page_id),
            "title": func.coalesce(Advertisement.title, excluded.title),
            "body": func.coalesce(Advertisement.body, excluded.body),
            "description": func.coalesce(
                Advertisement.description, excluded.description
            ),
            "title_normalized": case(
                (Advertisement.title.is_(None), excluded.title_normalized),
                else_=Advertisement.title_normalized,
            ),
            "body_normalized": case(
                (Advertisement.body.is_(None), excluded.body_normalized),
                else_=Advertisement.body_normalized,
            ),
            "description_normalized": case(
                (Advertisement.description.is_(None), excluded.description_normalized),
                else_=Advertisement.description_normalized,
            ),
            "cta": func.coalesce(Advertisement.cta, excluded.cta),
            "landing_url": func.coalesce(
                Advertisement.landing_url, excluded.landing_url
            ),
            "status": case(
                (Advertisement.status == "unknown", excluded.status),
                else_=Advertisement.status,
            ),
            "start_date": start_date_expr,
            "end_date": end_date_expr,
            "publisher_platforms": case(
                (
                    func.jsonb_array_length(Advertisement.publisher_platforms) == 0,
                    excluded.publisher_platforms,
                ),
                else_=Advertisement.publisher_platforms,
            ),
            "country_code": func.coalesce(
                Advertisement.country_code, excluded.country_code
            ),
            "language": func.coalesce(Advertisement.language, excluded.language),
            "category": func.coalesce(Advertisement.category, excluded.category),
            "impressions_min": case(
                (no_existing_impressions, excluded.impressions_min),
                else_=Advertisement.impressions_min,
            ),
            "impressions_max": case(
                (no_existing_impressions, excluded.impressions_max),
                else_=Advertisement.impressions_max,
            ),
            "first_seen_at": Advertisement.first_seen_at,
            "last_seen_at": Advertisement.last_seen_at,
            "updated_at": Advertisement.updated_at,
        }

    async def get_authorized_page_identity(
        self,
        advertisement_id: UUID,
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> tuple[str, str] | None:
        """Return `(platform, page_id)` only if advertisement passes source policy."""

        if not permitted_providers:
            return None

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        row = (
            await self.session.execute(
                select(Advertisement.platform, Advertisement.page_id).where(
                    Advertisement.id == advertisement_id,
                    Advertisement.page_id.is_not(None),
                    policy_pred,
                )
            )
        ).first()
        if row is None or row.page_id is None:
            return None
        return str(row.platform), str(row.page_id)


def _determine_was_updated(
    *,
    was_inserted: bool,
    allow_advance: bool,
    item: AdvertisementUpsert,
    existing: Advertisement | None,
) -> bool:
    if was_inserted:
        return False
    if existing is None:
        return True
    if allow_advance:
        return item.observed_at >= existing.last_seen_at

    # Cache hit/stale re-read without source timestamp only counts as updated
    # if it populated previously missing fields on the advertisement.
    filled_scalar = any(
        getattr(existing, field) is None and getattr(item, field) is not None
        for field in (
            "page_id",
            "title",
            "body",
            "description",
            "cta",
            "landing_url",
            "start_date",
            "end_date",
            "country_code",
            "language",
            "category",
        )
    )
    filled_status = existing.status == "unknown" and item.status != "unknown"
    filled_platforms = not existing.publisher_platforms and bool(
        item.publisher_platforms
    )
    filled_impressions = (
        existing.impressions_min is None
        and existing.impressions_max is None
        and (item.impressions_min is not None or item.impressions_max is not None)
    )
    return filled_scalar or filled_status or filled_platforms or filled_impressions
