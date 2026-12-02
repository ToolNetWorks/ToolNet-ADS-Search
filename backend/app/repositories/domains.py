from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, case, exists, func, or_, select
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
from backend.app.utils.domain_normalization import parse_domain_or_url_input
from backend.app.utils.url_safety import public_url_for_storage


@dataclass(frozen=True)
class DomainUpsert:
    """Validated domain payload for atomic bulk repository upserts."""

    hostname: str
    registrable_domain: str
    verification_status: str
    verification_provider: str | None
    verification_reference: str | None
    observed_at: datetime
    allow_last_seen_advance: bool = True


@dataclass(frozen=True)
class DomainFanpageStatsRow:
    """Authorized Fanpage summary linked to one verified registrable domain."""

    platform: str
    page_id: str
    page_name: str | None
    page_url: str | None
    observed_ads: int
    active_ads: int
    first_seen_at: datetime | None
    last_seen_at: datetime | None


@dataclass(frozen=True)
class AuthorizedDomainAnalyticsRow:
    """Aggregated policy-scoped analytics for one verified registrable domain."""

    registrable_domain: str
    observed_hostnames: tuple[str, ...]
    valid_landing_urls: tuple[str, ...]
    total_observed_ads: int
    active_ads: int
    stopped_ads: int
    unknown_status_ads: int
    new_ads_5d: int
    ads_with_start_date_count: int
    creative_group_count: int
    linked_fanpages: tuple[DomainFanpageStatsRow, ...]
    first_seen_at: datetime | None
    last_seen_at: datetime | None


class DomainRepository(BaseRepository[Domain]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Domain)

    async def get_by_hostname(self, hostname: str) -> Domain | None:
        statement = select(Domain).where(
            Domain.hostname == hostname.casefold().rstrip(".")
        )
        return await self.session.scalar(statement)

    async def upsert_many(
        self, records: Sequence[DomainUpsert]
    ) -> dict[str, Domain]:
        """Atomically upsert normalized domains while preserving verified state."""

        if not records:
            return {}

        result: dict[str, Domain] = {}
        for allow_advance in (True, False):
            subset = [
                item
                for item in records
                if item.allow_last_seen_advance is allow_advance
            ]
            if not subset:
                continue
            ordered = sorted(subset, key=lambda item: item.hostname.casefold())
            values = [
                {
                    "id": uuid4(),
                    "hostname": item.hostname.casefold().rstrip("."),
                    "registrable_domain": item.registrable_domain.casefold().rstrip(
                        "."
                    ),
                    "verification_status": item.verification_status,
                    "verification_provider": item.verification_provider,
                    "verification_reference": item.verification_reference,
                    "first_seen_at": item.observed_at,
                    "last_seen_at": item.observed_at,
                }
                for item in ordered
            ]
            insert_stmt = pg_insert(Domain).values(values)
            excluded = insert_stmt.excluded
            last_seen_expr = (
                func.greatest(Domain.last_seen_at, excluded.last_seen_at)
                if allow_advance
                else Domain.last_seen_at
            )
            already_verified = Domain.verification_status == "verified"
            statement = insert_stmt.on_conflict_do_update(
                index_elements=["hostname"],
                set_={
                    "verification_status": case(
                        (already_verified, "verified"),
                        else_=excluded.verification_status,
                    ),
                    "verification_provider": case(
                        (already_verified, Domain.verification_provider),
                        else_=excluded.verification_provider,
                    ),
                    "verification_reference": case(
                        (already_verified, Domain.verification_reference),
                        else_=excluded.verification_reference,
                    ),
                    "first_seen_at": Domain.first_seen_at,
                    "last_seen_at": last_seen_expr,
                    "updated_at": func.now(),
                },
            ).returning(Domain)
            rows = (await self.session.scalars(statement)).all()
            for row in rows:
                result[row.hostname] = row

        await self.session.flush()
        return result

    async def link_verified_advertisements(
        self, links: Sequence[tuple[UUID, UUID]]
    ) -> int:
        """Associate ads with verified domains only; database FK enforces status."""

        if not links:
            return 0

        ordered = sorted(set(links))
        values = [
            {
                "advertisement_id": advertisement_id,
                "domain_id": domain_id,
                "domain_verification_status": "verified",
            }
            for advertisement_id, domain_id in ordered
        ]
        statement = (
            pg_insert(advertisement_domains)
            .values(values)
            .on_conflict_do_nothing(
                index_elements=["advertisement_id", "domain_id"]
            )
            .returning(advertisement_domains.c.advertisement_id)
        )
        rows = (await self.session.execute(statement)).all()
        await self.session.flush()
        return len(rows)

    async def search_authorized_domains(
        self,
        *,
        exact_registrable_domain: str | None = None,
        exact_hostnames: Sequence[str] = (),
        fuzzy_fragment: str | None = None,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        new_ads_cutoff_date: date,
        as_of_date: date,
        algorithm_version: str = "creative-dup-v1.0",
        page_size: int = 20,
        cursor_key: tuple[int, datetime, str] | None = None,
        max_landing_urls_per_domain: int = 50,
    ) -> tuple[list[AuthorizedDomainAnalyticsRow], bool]:
        """Aggregate verified product domain stats strictly over authorized local ads."""

        if not permitted_providers:
            return [], False
        if page_size < 1:
            raise ValueError("page_size must be at least 1.")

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

        predicates: list[Any] = [
            Domain.verification_status == "verified",
            policy_pred,
        ]
        if exact_registrable_domain is not None:
            predicates.append(
                Domain.registrable_domain
                == exact_registrable_domain.strip().casefold().rstrip(".")
            )
        if exact_hostnames:
            normalized_hosts = sorted(
                {h.strip().casefold().rstrip(".") for h in exact_hostnames if h.strip()}
            )
            if normalized_hosts:
                predicates.append(Domain.hostname.in_(normalized_hosts))
        if fuzzy_fragment is not None:
            frag = fuzzy_fragment.strip().casefold()
            escaped = _escape_like(frag)
            fuzzy_clauses = [
                Domain.registrable_domain.like(f"%{escaped}%", escape="\\"),
                Domain.hostname.like(f"%{escaped}%", escape="\\"),
            ]
            if len(frag) >= 4:
                fuzzy_clauses.append(Domain.registrable_domain.op("%")(frag))
            predicates.append(or_(*fuzzy_clauses))

        ad_count_expr = func.count(func.distinct(Advertisement.id))
        last_seen_expr = func.max(Advertisement.last_seen_at)

        agg_stmt = (
            select(
                Domain.registrable_domain.label("registrable_domain"),
                ad_count_expr.label("total_ads"),
                func.count(func.distinct(Advertisement.id))
                .filter(Advertisement.status == "active")
                .label("active_ads"),
                func.count(func.distinct(Advertisement.id))
                .filter(Advertisement.status.in_(("inactive", "paused")))
                .label("stopped_ads"),
                func.count(func.distinct(Advertisement.id))
                .filter(Advertisement.status == "unknown")
                .label("unknown_ads"),
                func.count(func.distinct(Advertisement.id))
                .filter(new_5d_cond)
                .label("new_ads_5d"),
                func.count(func.distinct(Advertisement.id))
                .filter(Advertisement.start_date.is_not(None))
                .label("with_start_date"),
                func.min(Advertisement.first_seen_at).label("min_first_seen"),
                last_seen_expr.label("max_last_seen"),
            )
            .select_from(Domain)
            .join(
                advertisement_domains,
                advertisement_domains.c.domain_id == Domain.id,
            )
            .join(
                Advertisement,
                Advertisement.id == advertisement_domains.c.advertisement_id,
            )
            .where(*predicates)
            .group_by(Domain.registrable_domain)
        )

        if cursor_key is not None:
            c_count, c_last_seen, c_reg = cursor_key
            agg_stmt = agg_stmt.having(
                or_(
                    ad_count_expr < c_count,
                    and_(
                        ad_count_expr == c_count,
                        last_seen_expr < c_last_seen,
                    ),
                    and_(
                        ad_count_expr == c_count,
                        last_seen_expr == c_last_seen,
                        Domain.registrable_domain > c_reg,
                    ),
                )
            )

        agg_stmt = agg_stmt.order_by(
            ad_count_expr.desc(),
            last_seen_expr.desc(),
            Domain.registrable_domain.asc(),
        ).limit(page_size + 1)

        raw_rows = list((await self.session.execute(agg_stmt)).all())
        has_more = len(raw_rows) > page_size
        page_rows = raw_rows[:page_size]
        if not page_rows:
            return [], False

        target_registrables = [r.registrable_domain for r in page_rows]

        # 2. Observed verified hostnames per registrable domain (policy-scoped).
        host_rows = (
            await self.session.execute(
                select(Domain.registrable_domain, Domain.hostname)
                .select_from(Domain)
                .join(
                    advertisement_domains,
                    advertisement_domains.c.domain_id == Domain.id,
                )
                .join(
                    Advertisement,
                    Advertisement.id == advertisement_domains.c.advertisement_id,
                )
                .where(
                    Domain.verification_status == "verified",
                    Domain.registrable_domain.in_(target_registrables),
                    policy_pred,
                )
                .distinct()
                .order_by(Domain.registrable_domain.asc(), Domain.hostname.asc())
            )
        ).all()
        hosts_by_reg: dict[str, list[str]] = defaultdict(list)
        for hr in host_rows:
            hosts_by_reg[hr.registrable_domain].append(hr.hostname)

        # 3. Authorized Fanpages linked to each registrable domain (identity = platform+page_id).
        fp_rows = (
            await self.session.execute(
                select(
                    Domain.registrable_domain,
                    Advertisement.platform,
                    Advertisement.page_id,
                    Fanpage.page_name,
                    Fanpage.page_url,
                    func.count(func.distinct(Advertisement.id)).label("ad_count"),
                    func.count(func.distinct(Advertisement.id))
                    .filter(Advertisement.status == "active")
                    .label("active_ads"),
                    func.min(Advertisement.first_seen_at).label("min_first_seen"),
                    func.max(Advertisement.last_seen_at).label("max_last_seen"),
                )
                .select_from(Domain)
                .join(
                    advertisement_domains,
                    advertisement_domains.c.domain_id == Domain.id,
                )
                .join(
                    Advertisement,
                    Advertisement.id == advertisement_domains.c.advertisement_id,
                )
                .outerjoin(
                    Fanpage,
                    and_(
                        Fanpage.platform == Advertisement.platform,
                        Fanpage.page_id == Advertisement.page_id,
                    ),
                )
                .where(
                    Domain.verification_status == "verified",
                    Domain.registrable_domain.in_(target_registrables),
                    Advertisement.page_id.is_not(None),
                    policy_pred,
                )
                .group_by(
                    Domain.registrable_domain,
                    Advertisement.platform,
                    Advertisement.page_id,
                    Fanpage.page_name,
                    Fanpage.page_url,
                )
                .order_by(
                    Domain.registrable_domain.asc(),
                    func.count(func.distinct(Advertisement.id)).desc(),
                    Advertisement.platform.asc(),
                    Advertisement.page_id.asc(),
                )
            )
        ).all()
        fanpages_by_reg: dict[str, list[DomainFanpageStatsRow]] = defaultdict(list)
        for fpr in fp_rows:
            if fpr.page_id is None:
                continue
            fanpages_by_reg[fpr.registrable_domain].append(
                DomainFanpageStatsRow(
                    platform=fpr.platform,
                    page_id=fpr.page_id,
                    page_name=fpr.page_name,
                    page_url=fpr.page_url,
                    observed_ads=int(fpr.ad_count),
                    active_ads=int(fpr.active_ads),
                    first_seen_at=_ensure_utc(fpr.min_first_seen),
                    last_seen_at=_ensure_utc(fpr.max_last_seen),
                )
            )

        # 4. Authorized creative groups (>= 2 valid members) connected to each domain.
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
                    Domain.registrable_domain,
                    func.count(func.distinct(CreativeGroupMember.group_id)).label(
                        "grp_count"
                    ),
                )
                .select_from(Domain)
                .join(
                    advertisement_domains,
                    advertisement_domains.c.domain_id == Domain.id,
                )
                .join(
                    Advertisement,
                    Advertisement.id == advertisement_domains.c.advertisement_id,
                )
                .join(
                    CreativeGroupMember,
                    and_(
                        CreativeGroupMember.advertisement_id == Advertisement.id,
                        CreativeGroupMember.algorithm_version == algorithm_version,
                    ),
                )
                .where(
                    Domain.verification_status == "verified",
                    Domain.registrable_domain.in_(target_registrables),
                    policy_pred,
                    has_valid_sibling,
                )
                .group_by(Domain.registrable_domain)
            )
        ).all()
        groups_by_reg = {r.registrable_domain: int(r.grp_count) for r in grp_rows}

        # 5. Sanitized valid landing URLs belonging to the same verified domain.
        landing_rows = (
            await self.session.execute(
                select(Domain.registrable_domain, Advertisement.landing_url)
                .select_from(Domain)
                .join(
                    advertisement_domains,
                    advertisement_domains.c.domain_id == Domain.id,
                )
                .join(
                    Advertisement,
                    Advertisement.id == advertisement_domains.c.advertisement_id,
                )
                .where(
                    Domain.verification_status == "verified",
                    Domain.registrable_domain.in_(target_registrables),
                    Advertisement.landing_url.is_not(None),
                    policy_pred,
                )
                .distinct()
            )
        ).all()
        urls_by_reg: dict[str, set[str]] = defaultdict(set)
        for lr in landing_rows:
            reg_dom = lr.registrable_domain
            if len(urls_by_reg[reg_dom]) >= max_landing_urls_per_domain:
                continue
            parsed = parse_domain_or_url_input(lr.landing_url)
            if parsed is None or parsed.registrable_domain != reg_dom:
                continue
            try:
                clean_url = public_url_for_storage(lr.landing_url)
            except ValueError:
                continue
            if clean_url is not None:
                urls_by_reg[reg_dom].add(clean_url)

        results = [
            AuthorizedDomainAnalyticsRow(
                registrable_domain=row.registrable_domain,
                observed_hostnames=tuple(
                    hosts_by_reg.get(row.registrable_domain, [])
                ),
                valid_landing_urls=tuple(
                    sorted(urls_by_reg.get(row.registrable_domain, set()))
                ),
                total_observed_ads=int(row.total_ads),
                active_ads=int(row.active_ads),
                stopped_ads=int(row.stopped_ads),
                unknown_status_ads=int(row.unknown_ads),
                new_ads_5d=int(row.new_ads_5d),
                ads_with_start_date_count=int(row.with_start_date),
                creative_group_count=groups_by_reg.get(row.registrable_domain, 0),
                linked_fanpages=tuple(
                    fanpages_by_reg.get(row.registrable_domain, [])
                ),
                first_seen_at=_ensure_utc(row.min_first_seen),
                last_seen_at=_ensure_utc(row.max_last_seen),
            )
            for row in page_rows
        ]
        return results, has_more

    async def get_authorized_registrable_domains_for_advertisement(
        self,
        advertisement_id: UUID,
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> tuple[str, ...]:
        """Return verified registrable domains linked to one authorized advertisement."""

        if not permitted_providers:
            return ()

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        rows = (
            await self.session.scalars(
                select(Domain.registrable_domain)
                .select_from(advertisement_domains)
                .join(Domain, Domain.id == advertisement_domains.c.domain_id)
                .join(
                    Advertisement,
                    Advertisement.id == advertisement_domains.c.advertisement_id,
                )
                .where(
                    Advertisement.id == advertisement_id,
                    Domain.verification_status == "verified",
                    policy_pred,
                )
                .distinct()
                .order_by(Domain.registrable_domain.asc())
            )
        ).all()
        return tuple(rows)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
