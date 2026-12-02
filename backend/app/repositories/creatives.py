from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import and_, case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import Creative
from backend.app.models._types import require_provider, require_sha256
from backend.app.repositories.base import BaseRepository
from backend.app.utils.perceptual_bands import compute_dhash64_bands
from backend.app.utils.url_safety import (
    cdn_media_url_for_storage,
    is_approved_cdn_media_url,
    public_url_for_storage,
)


@dataclass(frozen=True)
class CreativeUpsert:
    """Validated creative metadata payload for atomic bulk repository upserts."""

    advertisement_id: UUID
    source_provider: str
    provider_creative_id: str
    media_type: str
    media_url: str | None
    media_url_kind: str
    thumbnail_url: str | None
    width: int | None
    height: int | None
    duration_seconds: float | None
    sha256: str | None
    perceptual_hash: str | None
    perceptual_hash_algorithm: str | None
    observed_at: datetime
    allow_last_seen_advance: bool = True


class CreativeRepository(BaseRepository[Creative]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Creative)

    async def get_by_sha256(self, sha256: str) -> list[Creative]:
        return list(
            await self.session.scalars(
                select(Creative)
                .where(Creative.sha256 == sha256)
                .order_by(Creative.id)
                .limit(100)
            )
        )

    async def upsert_many(self, records: Sequence[CreativeUpsert]) -> int:
        """Atomically upsert creatives keyed by ad, provider, and creative ID."""

        if not records:
            return 0

        total = 0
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
                key=lambda item: (
                    item.advertisement_id,
                    item.source_provider,
                    item.provider_creative_id,
                ),
            )
            values = [self._to_row(item) for item in ordered]
            insert_stmt = pg_insert(Creative).values(values)
            excluded = insert_stmt.excluded
            is_not_older = excluded.last_seen_at >= Creative.last_seen_at
            last_seen_expr = (
                func.greatest(Creative.last_seen_at, excluded.last_seen_at)
                if allow_advance
                else Creative.last_seen_at
            )
            storable_media = and_(
                is_not_older,
                excluded.media_url_kind.in_(("public", "cdn_signed")),
                excluded.media_url.is_not(None),
            )
            has_phash = and_(is_not_older, excluded.perceptual_hash.is_not(None))
            set_clause = (
                {
                    "media_type": case(
                        (
                            and_(is_not_older, excluded.media_type != "unknown"),
                            excluded.media_type,
                        ),
                        else_=Creative.media_type,
                    ),
                    "media_url": case(
                        (storable_media, excluded.media_url),
                        else_=Creative.media_url,
                    ),
                    "media_url_kind": case(
                        (storable_media, excluded.media_url_kind),
                        else_=Creative.media_url_kind,
                    ),
                    "thumbnail_url": case(
                        (
                            is_not_older,
                            func.coalesce(
                                excluded.thumbnail_url, Creative.thumbnail_url
                            ),
                        ),
                        else_=Creative.thumbnail_url,
                    ),
                    "width": case(
                        (is_not_older, func.coalesce(excluded.width, Creative.width)),
                        else_=Creative.width,
                    ),
                    "height": case(
                        (
                            is_not_older,
                            func.coalesce(excluded.height, Creative.height),
                        ),
                        else_=Creative.height,
                    ),
                    "duration_seconds": case(
                        (
                            is_not_older,
                            func.coalesce(
                                excluded.duration_seconds, Creative.duration_seconds
                            ),
                        ),
                        else_=Creative.duration_seconds,
                    ),
                    "sha256": case(
                        (
                            is_not_older,
                            func.coalesce(excluded.sha256, Creative.sha256),
                        ),
                        else_=Creative.sha256,
                    ),
                    "perceptual_hash": case(
                        (has_phash, excluded.perceptual_hash),
                        else_=Creative.perceptual_hash,
                    ),
                    "perceptual_hash_algorithm": case(
                        (has_phash, excluded.perceptual_hash_algorithm),
                        else_=Creative.perceptual_hash_algorithm,
                    ),
                    "phash_bands": case(
                        (has_phash, excluded.phash_bands),
                        else_=Creative.phash_bands,
                    ),
                    "first_seen_at": Creative.first_seen_at,
                    "last_seen_at": last_seen_expr,
                }
                if allow_advance
                else {
                    "media_type": case(
                        (Creative.media_type == "unknown", excluded.media_type),
                        else_=Creative.media_type,
                    ),
                    "media_url": case(
                        (
                            and_(
                                Creative.media_url.is_(None),
                                excluded.media_url_kind.in_(("public", "cdn_signed")),
                                excluded.media_url.is_not(None),
                            ),
                            excluded.media_url,
                        ),
                        else_=Creative.media_url,
                    ),
                    "media_url_kind": case(
                        (
                            and_(
                                Creative.media_url.is_(None),
                                excluded.media_url_kind.in_(("public", "cdn_signed")),
                                excluded.media_url.is_not(None),
                            ),
                            excluded.media_url_kind,
                        ),
                        else_=Creative.media_url_kind,
                    ),
                    "thumbnail_url": func.coalesce(
                        Creative.thumbnail_url, excluded.thumbnail_url
                    ),
                    "width": func.coalesce(Creative.width, excluded.width),
                    "height": func.coalesce(Creative.height, excluded.height),
                    "duration_seconds": func.coalesce(
                        Creative.duration_seconds, excluded.duration_seconds
                    ),
                    "sha256": func.coalesce(Creative.sha256, excluded.sha256),
                    "perceptual_hash": func.coalesce(
                        Creative.perceptual_hash, excluded.perceptual_hash
                    ),
                    "perceptual_hash_algorithm": func.coalesce(
                        Creative.perceptual_hash_algorithm,
                        excluded.perceptual_hash_algorithm,
                    ),
                    "phash_bands": case(
                        (Creative.perceptual_hash.is_(None), excluded.phash_bands),
                        else_=Creative.phash_bands,
                    ),
                    "first_seen_at": Creative.first_seen_at,
                    "last_seen_at": last_seen_expr,
                }
            )
            statement = insert_stmt.on_conflict_do_update(
                index_elements=[
                    "advertisement_id",
                    "source_provider",
                    "provider_creative_id",
                ],
                set_=set_clause,
            ).returning(Creative.id)
            rows = (await self.session.scalars(statement)).all()
            total += len(rows)

        await self.session.flush()
        return total

    @staticmethod
    def _to_row(item: CreativeUpsert) -> dict[str, object]:
        safe_media_url: str | None = None
        if item.media_url is not None:
            if item.media_url_kind == "cdn_signed":
                safe_media_url = cdn_media_url_for_storage(item.media_url)
            elif item.media_url_kind == "public":
                safe_media_url = public_url_for_storage(item.media_url)
            else:
                raise ValueError(
                    "Temporary or unclassified media URLs cannot be stored."
                )

        safe_thumb: str | None = None
        if item.thumbnail_url is not None:
            safe_thumb = (
                cdn_media_url_for_storage(item.thumbnail_url)
                if is_approved_cdn_media_url(item.thumbnail_url)
                else public_url_for_storage(item.thumbnail_url)
            )

        normalized_phash = item.perceptual_hash.lower() if item.perceptual_hash else None
        return {
            "id": uuid4(),
            "advertisement_id": item.advertisement_id,
            "source_provider": require_provider(item.source_provider),
            "provider_creative_id": item.provider_creative_id,
            "media_type": item.media_type,
            "media_url": safe_media_url,
            "media_url_kind": item.media_url_kind,
            "thumbnail_url": safe_thumb,
            "width": item.width,
            "height": item.height,
            "duration_seconds": item.duration_seconds,
            "sha256": require_sha256(item.sha256),
            "perceptual_hash": normalized_phash,
            "perceptual_hash_algorithm": item.perceptual_hash_algorithm,
            "phash_bands": compute_dhash64_bands(
                normalized_phash, item.perceptual_hash_algorithm
            ),
            "first_seen_at": item.observed_at,
            "last_seen_at": item.observed_at,
        }
