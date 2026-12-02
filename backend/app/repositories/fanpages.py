from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, case, exists, func, or_, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.models import (
    Advertisement,
    CreativeGroupMember,
    Domain,
    Fanpage,
)
from backend.app.models.domain import advertisement_domains
from backend.app.repositories.base import BaseRepository
from backend.app.repositories.source_policy import advertisement_source_policy_predicate
from backend.app.utils.text_normalization import normalize_optional_search_text
from backend.app.utils.url_safety import public_url_for_storage


@dataclass(frozen=True)
class AuthorizedFanpageRow:
    """Authorized Fanpage metadata row gated by active local advertisement sources."""

    id: UUID
    platform: str
    page_id: str
    page_name: str
    page_url: str | None
    avatar_url: str | None
    followers: int | None
    likes: int | None
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass(frozen=True)
class FanpageObservedStatsRow:
    """Policy-scoped aggregate ad and creative-group metrics for one Fanpage."""

    platform: str
    page_id: str
    total_observed_ads: int
    active_ads: int
    stopped_ads: int
    unknown_status_ads: int
    new_ads_5d: int
    ads_with_start_date_count: int
    creative_group_count: int
    related_ad_count: int
    verified_domains: tuple[str, ...]
    first_seen_at: datetime | None
    last_seen_at: datetime | None


@dataclass(frozen=True)
class FanpageUpsert:
    """Validated fanpage payload for atomic bulk repository upserts."""

    platform: str
    page_id: str
    page_name: str
    has_source_page_name: bool
    page_url: str | None
    avatar_url: str | None
    followers: int | None
    likes: int | None
    observed_at: datetime
    allow_last_seen_advance: bool = True


class FanpageRepository(BaseRepository[Fanpage]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Fanpage)

    async def get_by_page_id(
        self, page_id: str, *, platform: str = "meta"
    ) -> Fanpage | None:
        statement = select(Fanpage).where(
            Fanpage.platform == platform, Fanpage.page_id == page_id
        )
        return await self.session.scalar(statement)

    async def upsert_many(
        self, records: Sequence[FanpageUpsert]
    ) -> dict[tuple[str, str], Fanpage]:
        """Atomically upsert fanpages in deterministic key order."""

        if not records:
            return {}

        result: dict[tuple[str, str], Fanpage] = {}
        groups = (
            (True, True),
            (True, False),
            (False, True),
            (False, False),
        )
        for has_name, allow_advance in groups:
            subset = [
                item
                for item in records
                if item.has_source_page_name is has_name
                and item.allow_last_seen_advance is allow_advance
            ]
            if not subset:
                continue

            ordered = sorted(
                subset, key=lambda item: (item.platform.strip().casefold(), item.page_id)
            )
            values = [
                {
                    "id": uuid4(),
                    "platform": item.platform.strip().casefold(),
                    "page_id": item.page_id,
                    "page_name": item.page_name,
                    "page_name_normalized": normalize_optional_search_text(
                        item.page_name
                    ),
                    "page_url": public_url_for_storage(item.page_url),
                    "avatar_url": public_url_for_storage(item.avatar_url),
                    "followers": item.followers,
                    "likes": item.likes,
                    "first_seen_at": item.observed_at,
                    "last_seen_at": item.observed_at,
                }
                for item in ordered
            ]
            insert_stmt = pg_insert(Fanpage).values(values)
            excluded = insert_stmt.excluded
            if allow_advance:
                is_not_older = excluded.last_seen_at >= Fanpage.last_seen_at
                set_clause: dict[str, Any] = {
                    "page_name": (
                        case(
                            (is_not_older, excluded.page_name),
                            else_=Fanpage.page_name,
                        )
                        if has_name
                        else Fanpage.page_name
                    ),
                    "page_name_normalized": (
                        case(
                            (is_not_older, excluded.page_name_normalized),
                            else_=Fanpage.page_name_normalized,
                        )
                        if has_name
                        else Fanpage.page_name_normalized
                    ),
                    "page_url": case(
                        (
                            is_not_older,
                            func.coalesce(excluded.page_url, Fanpage.page_url),
                        ),
                        else_=Fanpage.page_url,
                    ),
                    "avatar_url": case(
                        (
                            is_not_older,
                            func.coalesce(excluded.avatar_url, Fanpage.avatar_url),
                        ),
                        else_=Fanpage.avatar_url,
                    ),
                    "followers": case(
                        (
                            is_not_older,
                            func.coalesce(excluded.followers, Fanpage.followers),
                        ),
                        else_=Fanpage.followers,
                    ),
                    "likes": case(
                        (is_not_older, func.coalesce(excluded.likes, Fanpage.likes)),
                        else_=Fanpage.likes,
                    ),
                    "first_seen_at": Fanpage.first_seen_at,
                    "last_seen_at": func.greatest(
                        Fanpage.last_seen_at, excluded.last_seen_at
                    ),
                    "updated_at": case(
                        (is_not_older, func.now()), else_=Fanpage.updated_at
                    ),
                }
            else:
                set_clause = {
                    "page_name": Fanpage.page_name,
                    "page_name_normalized": Fanpage.page_name_normalized,
                    "page_url": func.coalesce(Fanpage.page_url, excluded.page_url),
                    "avatar_url": func.coalesce(
                        Fanpage.avatar_url, excluded.avatar_url
                    ),
                    "followers": func.coalesce(Fanpage.followers, excluded.followers),
                    "likes": func.coalesce(Fanpage.likes, excluded.likes),
                    "first_seen_at": Fanpage.first_seen_at,
                    "last_seen_at": Fanpage.last_seen_at,
                    "updated_at": Fanpage.updated_at,
                }

            statement: Any = insert_stmt.on_conflict_do_update(
                index_elements=["platform", "page_id"],
                set_=set_clause,
            ).returning(Fanpage)
            rows = (await self.session.scalars(statement)).all()
            for row in rows:
                result[(row.platform, row.page_id)] = row

        await self.session.flush()
        return result

    async def get_authorized_by_page_id(
        self,
        page_id: str,
        *,
        platform: str = "meta",
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> AuthorizedFanpageRow | None:
        """Return Fanpage only when at least one authorized local ad remains."""

        if not permitted_providers:
            return None

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        stmt = (
            select(Fanpage)
            .where(
                Fanpage.platform == platform.strip().casefold(),
                Fanpage.page_id == page_id,
                exists().where(
                    Advertisement.platform == Fanpage.platform,
                    Advertisement.page_id == Fanpage.page_id,
                    policy_pred,
                ),
            )
        )
        row = await self.session.scalar(stmt)
        return _to_authorized_fanpage_row(row) if row is not None else None

    async def find_authorized_by_url_candidates(
        self,
        candidate_urls: Sequence[str],
        *,
        platform: str = "meta",
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        limit: int = 20,
    ) -> list[AuthorizedFanpageRow]:
        """Match authorized Fanpages by exact sanitized public URL candidates."""

        if not permitted_providers or not candidate_urls:
            return []

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        stmt = (
            select(Fanpage)
            .where(
                Fanpage.platform == platform.strip().casefold(),
                Fanpage.page_url.in_(sorted(set(candidate_urls))),
                exists().where(
                    Advertisement.platform == Fanpage.platform,
                    Advertisement.page_id == Fanpage.page_id,
                    policy_pred,
                ),
            )
            .order_by(
                Fanpage.last_seen_at.desc(),
                Fanpage.platform.asc(),
                Fanpage.page_id.asc(),
            )
            .limit(limit)
        )
        rows = (await self.session.scalars(stmt)).all()
        return [_to_authorized_fanpage_row(r) for r in rows]

    async def search_authorized_fanpages(
        self,
        *,
        normalized_query: str = "",
        page_id_hint: str | None = None,
        candidate_urls: Sequence[str] = (),
        name_hint_normalized: str = "",
        platform: str | None = "meta",
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        page_size: int = 20,
        cursor_key: tuple[datetime, str, str] | None = None,
    ) -> tuple[list[AuthorizedFanpageRow], bool]:
        """Search authorized Fanpages by ID, URL, or Vietnamese/fuzzy name without merging namesakes."""

        if not permitted_providers:
            return [], False
        if page_size < 1:
            raise ValueError("page_size must be at least 1.")

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        predicates: list[Any] = [
            exists().where(
                Advertisement.platform == Fanpage.platform,
                Advertisement.page_id == Fanpage.page_id,
                policy_pred,
            )
        ]
        if platform is not None:
            predicates.append(Fanpage.platform == platform.strip().casefold())

        match_clauses: list[Any] = []
        if page_id_hint is not None:
            match_clauses.append(Fanpage.page_id == page_id_hint)
        if candidate_urls:
            match_clauses.append(Fanpage.page_url.in_(sorted(set(candidate_urls))))

        effective_norm = normalized_query or name_hint_normalized
        if effective_norm:
            tsq = func.plainto_tsquery(text("'simple'::regconfig"), effective_norm)
            fts_vec = func.to_tsvector(
                text("'simple'::regconfig"),
                func.coalesce(Fanpage.page_name_normalized, ""),
            )
            match_clauses.append(fts_vec.op("@@")(tsq))
            escaped = _escape_like(effective_norm)
            match_clauses.append(
                Fanpage.page_name_normalized.like(f"%{escaped}%", escape="\\")
            )
            if len(effective_norm) >= 4:
                match_clauses.append(
                    Fanpage.page_name_normalized.op("%")(effective_norm)
                )

        if match_clauses:
            predicates.append(or_(*match_clauses))

        if cursor_key is not None:
            c_last_seen, c_plat, c_pid = cursor_key
            predicates.append(
                or_(
                    Fanpage.last_seen_at < c_last_seen,
                    and_(
                        Fanpage.last_seen_at == c_last_seen,
                        Fanpage.platform > c_plat,
                    ),
                    and_(
                        Fanpage.last_seen_at == c_last_seen,
                        Fanpage.platform == c_plat,
                        Fanpage.page_id > c_pid,
                    ),
                )
            )

        stmt = (
            select(Fanpage)
            .where(*predicates)
            .order_by(
                Fanpage.last_seen_at.desc(),
                Fanpage.platform.asc(),
                Fanpage.page_id.asc(),
            )
            .limit(page_size + 1)
        )
        raw = list((await self.session.scalars(stmt)).all())
        has_more = len(raw) > page_size
        return [_to_authorized_fanpage_row(r) for r in raw[:page_size]], has_more

    async def get_fanpage_statistics_batch(
        self,
        page_keys: Sequence[tuple[str, str]],
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        new_ads_cutoff_date: date,
        as_of_date: date,
        algorithm_version: str = "creative-dup-v1.0",
    ) -> dict[tuple[str, str], FanpageObservedStatsRow]:
        """Compute bounded batched statistics per `(platform, page_id)` without N+1 queries."""

        unique_keys = sorted({(p.strip().casefold(), pid) for p, pid in page_keys})
        if not unique_keys or not permitted_providers:
            return {}

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        new_5d_cond = and_(
            Advertisement.start_date.is_not(None),
            Advertisement.start_date >= new_ads_cutoff_date,
            Advertisement.start_date <= as_of_date,
        )

        # 1. Core ad counts & observed window strictly by distinct Advertisement identity.
        ad_rows = (
            await self.session.execute(
                select(
                    Advertisement.platform,
                    Advertisement.page_id,
                    func.count(Advertisement.id).label("total_ads"),
                    func.count(Advertisement.id)
                    .filter(Advertisement.status == "active")
                    .label("active_ads"),
                    func.count(Advertisement.id)
                    .filter(Advertisement.status.in_(("inactive", "paused")))
                    .label("stopped_ads"),
                    func.count(Advertisement.id)
                    .filter(Advertisement.status == "unknown")
                    .label("unknown_ads"),
                    func.count(Advertisement.id).filter(new_5d_cond).label("new_ads_5d"),
                    func.count(Advertisement.id)
                    .filter(Advertisement.start_date.is_not(None))
                    .label("with_start_date"),
                    func.min(Advertisement.first_seen_at).label("min_first_seen"),
                    func.max(Advertisement.last_seen_at).label("max_last_seen"),
                )
                .where(
                    tuple_(Advertisement.platform, Advertisement.page_id).in_(
                        unique_keys
                    ),
                    policy_pred,
                )
                .group_by(Advertisement.platform, Advertisement.page_id)
            )
        ).all()

        stats_by_key: dict[tuple[str, str], Any] = {
            (r.platform, r.page_id): r for r in ad_rows if r.page_id is not None
        }
        if not stats_by_key:
            return {}

        # 2. Authorized creative groups (>= 2 valid members) touched by each Fanpage.
        sib_cgm = aliased(CreativeGroupMember)
        sib_ad = aliased(Advertisement)
        sib_policy = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
            ad_model=sib_ad,
        )
        has_valid_sibling = exists().where(
            sib_cgm.group_id == CreativeGroupMember.group_id,
            sib_cgm.advertisement_id != CreativeGroupMember.advertisement_id,
            sib_ad.id == sib_cgm.advertisement_id,
            sib_policy,
        )
        grp_rows = (
            await self.session.execute(
                select(
                    Advertisement.platform,
                    Advertisement.page_id,
                    CreativeGroupMember.group_id,
                )
                .select_from(CreativeGroupMember)
                .join(
                    Advertisement,
                    Advertisement.id == CreativeGroupMember.advertisement_id,
                )
                .where(
                    tuple_(Advertisement.platform, Advertisement.page_id).in_(
                        sorted(stats_by_key)
                    ),
                    CreativeGroupMember.algorithm_version == algorithm_version,
                    policy_pred,
                    has_valid_sibling,
                )
                .distinct()
            )
        ).all()
        groups_by_key: dict[tuple[str, str], set[UUID]] = defaultdict(set)
        all_group_ids: set[UUID] = set()
        for gr in grp_rows:
            if gr.page_id is not None:
                groups_by_key[(gr.platform, gr.page_id)].add(gr.group_id)
                all_group_ids.add(gr.group_id)

        # 3. Verified product domains per Fanpage.
        dom_rows = (
            await self.session.execute(
                select(
                    Advertisement.platform,
                    Advertisement.page_id,
                    Domain.registrable_domain,
                )
                .select_from(advertisement_domains)
                .join(
                    Advertisement,
                    Advertisement.id == advertisement_domains.c.advertisement_id,
                )
                .join(Domain, Domain.id == advertisement_domains.c.domain_id)
                .where(
                    tuple_(Advertisement.platform, Advertisement.page_id).in_(
                        sorted(stats_by_key)
                    ),
                    Domain.verification_status == "verified",
                    policy_pred,
                )
                .distinct()
            )
        ).all()
        domains_by_key: dict[tuple[str, str], set[str]] = defaultdict(set)
        all_reg_domains: set[str] = set()
        for dr in dom_rows:
            if dr.page_id is not None:
                domains_by_key[(dr.platform, dr.page_id)].add(dr.registrable_domain)
                all_reg_domains.add(dr.registrable_domain)

        # 4. External related authorized ads sharing a verified domain or creative group.
        ads_by_domain: dict[str, set[tuple[UUID, str | None, str | None]]] = defaultdict(set)
        if all_reg_domains:
            ext_dom_ads = (
                await self.session.execute(
                    select(
                        Domain.registrable_domain,
                        Advertisement.id,
                        Advertisement.platform,
                        Advertisement.page_id,
                    )
                    .select_from(advertisement_domains)
                    .join(Domain, Domain.id == advertisement_domains.c.domain_id)
                    .join(
                        Advertisement,
                        Advertisement.id == advertisement_domains.c.advertisement_id,
                    )
                    .where(
                        Domain.verification_status == "verified",
                        Domain.registrable_domain.in_(sorted(all_reg_domains)),
                        policy_pred,
                    )
                    .distinct()
                )
            ).all()
            for r in ext_dom_ads:
                ads_by_domain[r.registrable_domain].add((r.id, r.platform, r.page_id))

        ads_by_group: dict[UUID, set[tuple[UUID, str | None, str | None]]] = defaultdict(set)
        if all_group_ids:
            ext_grp_ads = (
                await self.session.execute(
                    select(
                        CreativeGroupMember.group_id,
                        Advertisement.id,
                        Advertisement.platform,
                        Advertisement.page_id,
                    )
                    .select_from(CreativeGroupMember)
                    .join(
                        Advertisement,
                        Advertisement.id == CreativeGroupMember.advertisement_id,
                    )
                    .where(
                        CreativeGroupMember.algorithm_version == algorithm_version,
                        CreativeGroupMember.group_id.in_(sorted(all_group_ids)),
                        policy_pred,
                    )
                    .distinct()
                )
            ).all()
            for grp_ad_row in ext_grp_ads:
                ads_by_group[grp_ad_row.group_id].add(
                    (grp_ad_row.id, grp_ad_row.platform, grp_ad_row.page_id)
                )

        out: dict[tuple[str, str], FanpageObservedStatsRow] = {}
        for key, row in stats_by_key.items():
            plat, pid = key
            related_ids: set[UUID] = set()
            for reg_dom in domains_by_key.get(key, set()):
                for ext_id, ext_plat, ext_pid in ads_by_domain.get(reg_dom, set()):
                    if ext_plat != plat or ext_pid != pid:
                        related_ids.add(ext_id)
            for gid in groups_by_key.get(key, set()):
                for ext_id, ext_plat, ext_pid in ads_by_group.get(gid, set()):
                    if ext_plat != plat or ext_pid != pid:
                        related_ids.add(ext_id)

            out[key] = FanpageObservedStatsRow(
                platform=plat,
                page_id=pid,
                total_observed_ads=int(row.total_ads),
                active_ads=int(row.active_ads),
                stopped_ads=int(row.stopped_ads),
                unknown_status_ads=int(row.unknown_ads),
                new_ads_5d=int(row.new_ads_5d),
                ads_with_start_date_count=int(row.with_start_date),
                creative_group_count=len(groups_by_key.get(key, set())),
                related_ad_count=len(related_ids),
                verified_domains=tuple(sorted(domains_by_key.get(key, set()))),
                first_seen_at=_ensure_utc(row.min_first_seen),
                last_seen_at=_ensure_utc(row.max_last_seen),
            )
        return out


def _to_authorized_fanpage_row(row: Fanpage) -> AuthorizedFanpageRow:
    return AuthorizedFanpageRow(
        id=row.id,
        platform=row.platform,
        page_id=row.page_id,
        page_name=row.page_name,
        page_url=row.page_url,
        avatar_url=row.avatar_url,
        followers=row.followers,
        likes=row.likes,
        first_seen_at=_ensure_utc(row.first_seen_at) or row.first_seen_at,
        last_seen_at=_ensure_utc(row.last_seen_at) or row.last_seen_at,
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
