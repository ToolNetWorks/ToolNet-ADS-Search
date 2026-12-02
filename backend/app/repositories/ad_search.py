"""PostgreSQL local-first advertisement search queries (flush/read-only)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Literal
from typing import cast as typing_cast
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Date,
    Integer,
    Select,
    and_,
    case,
    cast,
    exists,
    func,
    literal,
    nullslast,
    or_,
    select,
    text,
    union,
)
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import (
    Advertisement,
    AdvertisementObservation,
    AdvertisementSource,
    Creative,
    Domain,
    Fanpage,
)
from backend.app.models.domain import advertisement_domains
from backend.app.utils.text_normalization import normalize_search_text

LocalSortField = Literal[
    "relevance",
    "start_date",
    "running_days",
    "first_seen_at",
    "last_seen_at",
]
LocalSortDirection = Literal["asc", "desc"]
LocalSearchMode = Literal["keyword", "product", "exact"]

_INVALID_PERMISSION_STATUSES: tuple[str, ...] = (
    "unverified",
    "unknown",
    "denied",
    "revoked",
    "expired",
    "cache_only",
    "suspended",
)
_VALID_RETENTION_POLICIES: tuple[str, ...] = ("allowed", "until_expiry")


@dataclass(frozen=True)
class LocalAdCursorKey:
    """Typed keyset cursor boundary matching SQL sort order."""

    is_primary_null: bool
    last_seen_at: datetime
    id: UUID
    primary_int: int | None = None
    primary_date: date | None = None
    primary_datetime: datetime | None = None


@dataclass(frozen=True)
class LocalAdSearchCriteria:
    """Validated query, filters, provenance gate, and keyset cursor for PostgreSQL."""

    permitted_providers: frozenset[str]
    evaluated_at: datetime
    keyword: str | None = None
    normalized_keyword: str = ""
    exact_match: bool = False
    search_mode: LocalSearchMode = "keyword"
    provider_allowed_countries: Mapping[str, frozenset[str] | None] = field(
        default_factory=dict
    )
    country_code: str | None = None
    language: str | None = None
    platform: str | None = None
    publisher_platforms: tuple[str, ...] = ()
    publisher_platform_match_all: bool = False
    media_type: Literal["all", "image", "video"] = "all"
    statuses: frozenset[str] | None = None
    page_id: str | None = None
    fanpage_name: str | None = None
    verified_domain: str | None = None
    category: str | None = None
    start_date_from: date | None = None
    start_date_to: date | None = None
    end_date_from: date | None = None
    end_date_to: date | None = None
    min_running_days: int | None = None
    max_running_days: int | None = None
    sort_by: LocalSortField = "last_seen_at"
    sort_direction: LocalSortDirection = "desc"
    page_size: int = 20
    cursor_key: LocalAdCursorKey | None = None
    query_timeout_ms: int | None = None


@dataclass(frozen=True)
class LocalAdCreativeRow:
    source_provider: str
    media_type: str
    media_url: str | None
    media_url_kind: str
    thumbnail_url: str | None


@dataclass(frozen=True)
class LocalAdSourceRow:
    provider: str
    permission_status: str
    retention_policy: str
    retention_expires_at: datetime | None
    last_seen_at: datetime


@dataclass(frozen=True)
class LocalAdObservationSummary:
    observed_at: datetime
    source_updated_at: datetime | None
    observed_scope: str | None


@dataclass(frozen=True)
class LocalAdSearchRow:
    id: UUID
    platform: str
    library_id: str
    page_id: str | None
    page_name: str | None
    page_url: str | None
    title: str | None
    body: str | None
    description: str | None
    cta: str | None
    landing_url: str | None
    status: str
    start_date: date | None
    end_date: date | None
    publisher_platforms: tuple[str, ...]
    country_code: str | None
    language: str | None
    category: str | None
    impressions_min: int | None
    impressions_max: int | None
    first_seen_at: datetime
    last_seen_at: datetime
    running_days: int | None
    running_days_basis: Literal["start_to_end", "start_to_last_seen"] | None
    running_days_cutoff: date | None
    relevance_bp: int | None
    creatives: tuple[LocalAdCreativeRow, ...] = ()
    verified_domains: tuple[str, ...] = ()
    sources: tuple[LocalAdSourceRow, ...] = ()
    latest_observation: LocalAdObservationSummary | None = None


@dataclass(frozen=True)
class LocalAdSearchPage:
    rows: tuple[LocalAdSearchRow, ...]
    has_more: bool


class AdSearchRepository:
    """Indexed, provenance-enforced PostgreSQL search over stored advertisements."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def search(self, criteria: LocalAdSearchCriteria) -> LocalAdSearchPage:
        """Execute bounded keyset search with source policy enforcement and hydration."""

        if not criteria.permitted_providers:
            return LocalAdSearchPage(rows=(), has_more=False)
        if criteria.page_size < 1:
            raise ValueError("page_size must be at least 1.")

        if criteria.query_timeout_ms is not None:
            if criteria.query_timeout_ms < 1:
                raise ValueError("query_timeout_ms must be positive.")
            await self.session.execute(
                text("SELECT set_config('statement_timeout', :ms, true)"),
                {"ms": str(criteria.query_timeout_ms)},
            )

        statement = self._build_search_statement(criteria)
        raw_rows = (await self.session.execute(statement)).all()
        has_more = len(raw_rows) > criteria.page_size
        page_rows = raw_rows[: criteria.page_size]
        if not page_rows:
            return LocalAdSearchPage(rows=(), has_more=False)

        ad_ids = [row.id for row in page_rows]
        creatives_by_ad = await self._load_creatives(ad_ids)
        domains_by_ad = await self._load_verified_domains(ad_ids)
        sources_by_ad = await self._load_sources(ad_ids)
        observations_by_ad = await self._load_latest_observations(ad_ids)

        items = tuple(
            self._to_search_row(
                row,
                creatives=creatives_by_ad.get(row.id, ()),
                verified_domains=domains_by_ad.get(row.id, ()),
                sources=sources_by_ad.get(row.id, ()),
                latest_observation=observations_by_ad.get(row.id),
            )
            for row in page_rows
        )
        return LocalAdSearchPage(rows=items, has_more=has_more)

    def _build_search_statement(self, criteria: LocalAdSearchCriteria) -> Select[Any]:
        running_days_expr, running_basis_expr, running_cutoff_expr = (
            _running_days_expressions()
        )
        relevance_expr = _relevance_bp_expression(criteria)

        statement = (
            select(
                Advertisement.id,
                Advertisement.platform,
                Advertisement.library_id,
                Advertisement.page_id,
                Fanpage.page_name,
                Fanpage.page_url,
                Advertisement.title,
                Advertisement.body,
                Advertisement.description,
                Advertisement.cta,
                Advertisement.landing_url,
                Advertisement.status,
                Advertisement.start_date,
                Advertisement.end_date,
                Advertisement.publisher_platforms,
                Advertisement.country_code,
                Advertisement.language,
                Advertisement.category,
                Advertisement.impressions_min,
                Advertisement.impressions_max,
                Advertisement.first_seen_at,
                Advertisement.last_seen_at,
                running_days_expr.label("running_days"),
                running_basis_expr.label("running_days_basis"),
                running_cutoff_expr.label("running_days_cutoff"),
                relevance_expr.label("relevance_bp"),
            )
            .select_from(Advertisement)
            .outerjoin(
                Fanpage,
                and_(
                    Advertisement.platform == Fanpage.platform,
                    Advertisement.page_id == Fanpage.page_id,
                ),
            )
        )

        predicates: list[Any] = [self._source_policy_predicate(criteria)]

        candidate_cte = _build_candidate_ids_cte(criteria)
        if candidate_cte is not None:
            statement = statement.join(
                candidate_cte, candidate_cte.c.ad_id == Advertisement.id
            )
            if criteria.exact_match:
                exact_pred = _exact_phrase_predicate(criteria)
                if exact_pred is not None:
                    predicates.append(exact_pred)

        predicates.extend(
            _filter_predicates(criteria, running_days_expr=running_days_expr)
        )

        primary_expr = _primary_sort_expression(
            criteria.sort_by,
            running_days_expr=running_days_expr,
            relevance_expr=relevance_expr,
        )
        if criteria.cursor_key is not None:
            predicates.append(
                _keyset_cursor_predicate(
                    criteria=criteria,
                    primary_expr=primary_expr,
                    cursor=criteria.cursor_key,
                )
            )

        statement = statement.where(*predicates)
        order_clauses = _order_by_clauses(
            sort_by=criteria.sort_by,
            sort_direction=criteria.sort_direction,
            primary_expr=primary_expr,
        )
        return typing_cast(
            Select[Any],
            statement.order_by(*order_clauses).limit(criteria.page_size + 1),
        )

    @staticmethod
    def _source_policy_predicate(criteria: LocalAdSearchCriteria) -> Any:
        permitted = sorted(criteria.permitted_providers)
        base_valid = and_(
            AdvertisementSource.provider.in_(permitted),
            AdvertisementSource.retention_policy.in_(_VALID_RETENTION_POLICIES),
            or_(
                AdvertisementSource.retention_policy != "until_expiry",
                AdvertisementSource.retention_expires_at.is_not(None),
            ),
            or_(
                AdvertisementSource.retention_expires_at.is_(None),
                AdvertisementSource.retention_expires_at > criteria.evaluated_at,
            ),
            ~func.lower(AdvertisementSource.permission_status).in_(
                _INVALID_PERMISSION_STATUSES
            ),
        )

        country_clauses: list[Any] = []
        for provider in permitted:
            allowed_countries = criteria.provider_allowed_countries.get(provider)
            if allowed_countries is None:
                country_clauses.append(AdvertisementSource.provider == provider)
                continue
            if not allowed_countries:
                continue
            country_clauses.append(
                and_(
                    AdvertisementSource.provider == provider,
                    or_(
                        Advertisement.country_code.is_(None),
                        Advertisement.country_code.in_(sorted(allowed_countries)),
                    ),
                )
            )

        valid_with_scope = (
            and_(base_valid, or_(*country_clauses))
            if country_clauses
            else literal(False)
        )
        # Fail-closed: require at least one active permitted source AND reject
        # ads carrying any expired, revoked, temporary, or unpermitted source
        # because merged ad fields lack per-field provenance columns.
        return and_(
            exists().where(
                AdvertisementSource.advertisement_id == Advertisement.id,
                valid_with_scope,
            ),
            ~exists().where(
                AdvertisementSource.advertisement_id == Advertisement.id,
                ~valid_with_scope,
            ),
        )

    async def _load_creatives(
        self, ad_ids: Sequence[UUID]
    ) -> dict[UUID, tuple[LocalAdCreativeRow, ...]]:
        statement = (
            select(
                Creative.advertisement_id,
                Creative.source_provider,
                Creative.media_type,
                Creative.media_url,
                Creative.media_url_kind,
                Creative.thumbnail_url,
            )
            .where(Creative.advertisement_id.in_(ad_ids))
            .order_by(Creative.advertisement_id, Creative.id)
        )
        grouped: dict[UUID, list[LocalAdCreativeRow]] = defaultdict(list)
        for row in (await self.session.execute(statement)).all():
            grouped[row.advertisement_id].append(
                LocalAdCreativeRow(
                    source_provider=row.source_provider,
                    media_type=row.media_type,
                    media_url=row.media_url,
                    media_url_kind=row.media_url_kind,
                    thumbnail_url=row.thumbnail_url,
                )
            )
        return {ad_id: tuple(items) for ad_id, items in grouped.items()}

    async def _load_verified_domains(
        self, ad_ids: Sequence[UUID]
    ) -> dict[UUID, tuple[str, ...]]:
        statement = (
            select(
                advertisement_domains.c.advertisement_id,
                Domain.hostname,
            )
            .select_from(
                advertisement_domains.join(
                    Domain, Domain.id == advertisement_domains.c.domain_id
                )
            )
            .where(
                advertisement_domains.c.advertisement_id.in_(ad_ids),
                Domain.verification_status == "verified",
            )
            .order_by(advertisement_domains.c.advertisement_id, Domain.hostname)
        )
        grouped: dict[UUID, list[str]] = defaultdict(list)
        for row in (await self.session.execute(statement)).all():
            grouped[row.advertisement_id].append(row.hostname)
        return {ad_id: tuple(hosts) for ad_id, hosts in grouped.items()}

    async def _load_sources(
        self, ad_ids: Sequence[UUID]
    ) -> dict[UUID, tuple[LocalAdSourceRow, ...]]:
        statement = (
            select(
                AdvertisementSource.advertisement_id,
                AdvertisementSource.provider,
                AdvertisementSource.permission_status,
                AdvertisementSource.retention_policy,
                AdvertisementSource.retention_expires_at,
                AdvertisementSource.last_seen_at,
            )
            .where(AdvertisementSource.advertisement_id.in_(ad_ids))
            .order_by(
                AdvertisementSource.advertisement_id, AdvertisementSource.provider
            )
        )
        grouped: dict[UUID, list[LocalAdSourceRow]] = defaultdict(list)
        for row in (await self.session.execute(statement)).all():
            grouped[row.advertisement_id].append(
                LocalAdSourceRow(
                    provider=row.provider,
                    permission_status=row.permission_status,
                    retention_policy=row.retention_policy,
                    retention_expires_at=row.retention_expires_at,
                    last_seen_at=row.last_seen_at,
                )
            )
        return {ad_id: tuple(items) for ad_id, items in grouped.items()}

    async def _load_latest_observations(
        self, ad_ids: Sequence[UUID]
    ) -> dict[UUID, LocalAdObservationSummary]:
        statement = (
            select(
                AdvertisementObservation.advertisement_id,
                AdvertisementObservation.observed_at,
                AdvertisementObservation.source_updated_at,
                AdvertisementObservation.source_metadata,
            )
            .where(AdvertisementObservation.advertisement_id.in_(ad_ids))
            .ext(distinct_on(AdvertisementObservation.advertisement_id))
            .order_by(
                AdvertisementObservation.advertisement_id,
                AdvertisementObservation.observed_at.desc(),
                AdvertisementObservation.id.desc(),
            )
        )
        result: dict[UUID, LocalAdObservationSummary] = {}
        for row in (await self.session.execute(statement)).all():
            observed_scope: str | None = None
            if isinstance(row.source_metadata, dict):
                raw_scope = row.source_metadata.get("observed_scope")
                if isinstance(raw_scope, str):
                    observed_scope = raw_scope
            result[row.advertisement_id] = LocalAdObservationSummary(
                observed_at=row.observed_at,
                source_updated_at=row.source_updated_at,
                observed_scope=observed_scope,
            )
        return result

    @staticmethod
    def _to_search_row(
        row: Any,
        *,
        creatives: tuple[LocalAdCreativeRow, ...],
        verified_domains: tuple[str, ...],
        sources: tuple[LocalAdSourceRow, ...],
        latest_observation: LocalAdObservationSummary | None,
    ) -> LocalAdSearchRow:
        platforms_raw = row.publisher_platforms or []
        return LocalAdSearchRow(
            id=row.id,
            platform=row.platform,
            library_id=row.library_id,
            page_id=row.page_id,
            page_name=row.page_name,
            page_url=row.page_url,
            title=row.title,
            body=row.body,
            description=row.description,
            cta=row.cta,
            landing_url=row.landing_url,
            status=row.status,
            start_date=row.start_date,
            end_date=row.end_date,
            publisher_platforms=tuple(str(item) for item in platforms_raw),
            country_code=row.country_code,
            language=row.language,
            category=row.category,
            impressions_min=row.impressions_min,
            impressions_max=row.impressions_max,
            first_seen_at=_ensure_utc(row.first_seen_at),
            last_seen_at=_ensure_utc(row.last_seen_at),
            running_days=row.running_days,
            running_days_basis=row.running_days_basis,
            running_days_cutoff=row.running_days_cutoff,
            relevance_bp=row.relevance_bp,
            creatives=creatives,
            verified_domains=verified_domains,
            sources=sources,
            latest_observation=latest_observation,
        )


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _fanpage_fts_vector() -> Any:
    return func.to_tsvector(
        text("'simple'::regconfig"),
        func.coalesce(Fanpage.page_name_normalized, ""),
    )


def _running_days_expressions() -> tuple[Any, Any, Any]:
    last_seen_utc_date = cast(func.timezone("UTC", Advertisement.last_seen_at), Date)
    end_present = and_(
        Advertisement.start_date.is_not(None),
        Advertisement.end_date.is_not(None),
    )
    active_observed = and_(
        Advertisement.start_date.is_not(None),
        Advertisement.end_date.is_(None),
        Advertisement.status == "active",
        last_seen_utc_date >= Advertisement.start_date,
    )
    running_days = case(
        (
            end_present,
            cast(Advertisement.end_date - Advertisement.start_date, Integer) + 1,
        ),
        (
            active_observed,
            cast(last_seen_utc_date - Advertisement.start_date, Integer) + 1,
        ),
        else_=None,
    )
    running_basis = case(
        (end_present, literal("start_to_end")),
        (active_observed, literal("start_to_last_seen")),
        else_=None,
    )
    running_cutoff = case(
        (end_present, Advertisement.end_date),
        (active_observed, last_seen_utc_date),
        else_=None,
    )
    return running_days, running_basis, running_cutoff


def _build_candidate_ids_cte(criteria: LocalAdSearchCriteria) -> Any:
    if not criteria.normalized_keyword and not (criteria.keyword or "").strip():
        return None

    branches: list[Select[Any]] = []
    norm_kw = criteria.normalized_keyword
    raw_trimmed = (criteria.keyword or "").strip()
    tokens = norm_kw.split() if norm_kw else []

    if norm_kw:
        tsq = func.plainto_tsquery(text("'simple'::regconfig"), norm_kw)
        branches.append(
            select(Advertisement.id.label("ad_id")).where(
                Advertisement.search_vector.op("@@")(tsq)
            )
        )
        branches.append(
            select(Advertisement.id.label("ad_id"))
            .select_from(Advertisement)
            .join(
                Fanpage,
                and_(
                    Advertisement.platform == Fanpage.platform,
                    Advertisement.page_id == Fanpage.page_id,
                ),
            )
            .where(_fanpage_fts_vector().op("@@")(tsq))
        )

    if raw_trimmed and " " not in raw_trimmed and len(raw_trimmed) <= 255:
        branches.append(
            select(Advertisement.id.label("ad_id")).where(
                Advertisement.library_id == raw_trimmed
            )
        )
        branches.append(
            select(Advertisement.id.label("ad_id")).where(
                Advertisement.page_id == raw_trimmed
            )
        )

        domain_candidate = raw_trimmed.casefold().rstrip(".")
        if "." in domain_candidate and len(domain_candidate) <= 253:
            branches.append(
                select(advertisement_domains.c.advertisement_id.label("ad_id"))
                .select_from(
                    advertisement_domains.join(
                        Domain, Domain.id == advertisement_domains.c.domain_id
                    )
                )
                .where(
                    Domain.verification_status == "verified",
                    or_(
                        Domain.hostname == domain_candidate,
                        Domain.registrable_domain == domain_candidate,
                    ),
                )
            )

    if not criteria.exact_match and len(tokens) == 1 and len(tokens[0]) >= 3:
        token = tokens[0]
        escaped = _escape_like(token)
        branches.append(
            select(advertisement_domains.c.advertisement_id.label("ad_id"))
            .select_from(
                advertisement_domains.join(
                    Domain, Domain.id == advertisement_domains.c.domain_id
                )
            )
            .where(
                Domain.verification_status == "verified",
                Domain.registrable_domain.like(f"%{escaped}%", escape="\\"),
            )
        )
        if len(token) >= 4:
            branches.append(
                select(Advertisement.id.label("ad_id")).where(
                    Advertisement.title_normalized.is_not(None),
                    Advertisement.title_normalized.like(f"%{escaped}%", escape="\\"),
                )
            )
            branches.append(
                select(Advertisement.id.label("ad_id"))
                .select_from(Advertisement)
                .join(
                    Fanpage,
                    and_(
                        Advertisement.platform == Fanpage.platform,
                        Advertisement.page_id == Fanpage.page_id,
                    ),
                )
                .where(
                    Fanpage.page_name_normalized.is_not(None),
                    Fanpage.page_name_normalized.like(f"%{escaped}%", escape="\\"),
                )
            )

    if not branches:
        return None
    return union(*branches).cte("matched_ad_ids")


def _exact_phrase_predicate(criteria: LocalAdSearchCriteria) -> Any:
    norm_kw = criteria.normalized_keyword
    raw_trimmed = (criteria.keyword or "").strip()
    checks: list[Any] = []

    if norm_kw:
        pattern = f"% {_escape_like(norm_kw)} %"
        checks.extend(
            [
                (" " + func.coalesce(Advertisement.title_normalized, "") + " ").like(
                    pattern, escape="\\"
                ),
                (" " + func.coalesce(Advertisement.body_normalized, "") + " ").like(
                    pattern, escape="\\"
                ),
                (
                    " " + func.coalesce(Advertisement.description_normalized, "") + " "
                ).like(pattern, escape="\\"),
                (" " + func.coalesce(Fanpage.page_name_normalized, "") + " ").like(
                    pattern, escape="\\"
                ),
            ]
        )

    if raw_trimmed and " " not in raw_trimmed:
        checks.append(Advertisement.library_id == raw_trimmed)
        checks.append(Advertisement.page_id == raw_trimmed)
        domain_candidate = raw_trimmed.casefold().rstrip(".")
        if "." in domain_candidate and len(domain_candidate) <= 253:
            checks.append(
                exists().where(
                    advertisement_domains.c.advertisement_id == Advertisement.id,
                    Domain.id == advertisement_domains.c.domain_id,
                    Domain.verification_status == "verified",
                    or_(
                        Domain.hostname == domain_candidate,
                        Domain.registrable_domain == domain_candidate,
                    ),
                )
            )

    return or_(*checks) if checks else None


def _filter_predicates(
    criteria: LocalAdSearchCriteria, *, running_days_expr: Any
) -> list[Any]:
    predicates: list[Any] = []

    if criteria.country_code is not None:
        predicates.append(Advertisement.country_code == criteria.country_code)

    if criteria.language is not None:
        predicates.append(
            func.lower(Advertisement.language) == criteria.language.casefold()
        )

    if criteria.platform is not None:
        predicates.append(Advertisement.platform == criteria.platform.casefold())

    if criteria.publisher_platforms:
        if criteria.publisher_platform_match_all:
            predicates.append(
                Advertisement.publisher_platforms.op("@>")(
                    literal(list(criteria.publisher_platforms), type_=JSONB)
                )
            )
        else:
            predicates.append(
                or_(
                    *(
                        Advertisement.publisher_platforms.op("@>")(
                            literal([item], type_=JSONB)
                        )
                        for item in criteria.publisher_platforms
                    )
                )
            )

    if criteria.media_type in {"image", "video"}:
        predicates.append(
            exists().where(
                Creative.advertisement_id == Advertisement.id,
                Creative.media_type == criteria.media_type,
            )
        )

    if criteria.statuses is not None:
        predicates.append(Advertisement.status.in_(sorted(criteria.statuses)))

    if criteria.page_id is not None:
        predicates.append(Advertisement.page_id == criteria.page_id)

    if criteria.fanpage_name is not None:
        norm_page = normalize_search_text(criteria.fanpage_name)
        if norm_page:
            page_tsq = func.plainto_tsquery(text("'simple'::regconfig"), norm_page)
            predicates.append(
                or_(
                    _fanpage_fts_vector().op("@@")(page_tsq),
                    (
                        " " + func.coalesce(Fanpage.page_name_normalized, "") + " "
                    ).like(f"% {_escape_like(norm_page)} %", escape="\\"),
                )
            )

    if criteria.verified_domain is not None:
        domain_value = criteria.verified_domain.strip().casefold().rstrip(".")
        predicates.append(
            exists().where(
                advertisement_domains.c.advertisement_id == Advertisement.id,
                Domain.id == advertisement_domains.c.domain_id,
                Domain.verification_status == "verified",
                or_(
                    Domain.hostname == domain_value,
                    Domain.registrable_domain == domain_value,
                ),
            )
        )

    if criteria.category is not None:
        predicates.append(
            func.lower(Advertisement.category) == criteria.category.strip().casefold()
        )

    if criteria.start_date_from is not None:
        predicates.append(Advertisement.start_date.is_not(None))
        predicates.append(Advertisement.start_date >= criteria.start_date_from)
    if criteria.start_date_to is not None:
        predicates.append(Advertisement.start_date.is_not(None))
        predicates.append(Advertisement.start_date <= criteria.start_date_to)

    if criteria.end_date_from is not None:
        predicates.append(Advertisement.end_date.is_not(None))
        predicates.append(Advertisement.end_date >= criteria.end_date_from)
    if criteria.end_date_to is not None:
        predicates.append(Advertisement.end_date.is_not(None))
        predicates.append(Advertisement.end_date <= criteria.end_date_to)

    if criteria.min_running_days is not None:
        predicates.append(running_days_expr.is_not(None))
        predicates.append(running_days_expr >= criteria.min_running_days)
    if criteria.max_running_days is not None:
        predicates.append(running_days_expr.is_not(None))
        predicates.append(running_days_expr <= criteria.max_running_days)

    return predicates


def _relevance_bp_expression(criteria: LocalAdSearchCriteria) -> Any:
    if not criteria.normalized_keyword and not (criteria.keyword or "").strip():
        return cast(literal(None), BigInteger)

    norm_kw = criteria.normalized_keyword
    raw_trimmed = (criteria.keyword or "").strip()
    terms: list[Any] = []

    if norm_kw:
        tsq = func.plainto_tsquery(text("'simple'::regconfig"), norm_kw)
        ad_ts_rank = func.ts_rank(
            text("'{0.1, 0.2, 0.4, 1.0}'::real[]"),
            Advertisement.search_vector,
            tsq,
            1,
        )
        page_ts_rank = func.ts_rank(_fanpage_fts_vector(), tsq, 1)
        phrase_pattern = f"% {_escape_like(norm_kw)} %"
        title_phrase = (
            " " + func.coalesce(Advertisement.title_normalized, "") + " "
        ).like(phrase_pattern, escape="\\")
        body_phrase = (
            " " + func.coalesce(Advertisement.body_normalized, "") + " "
        ).like(phrase_pattern, escape="\\")
        desc_phrase = (
            " " + func.coalesce(Advertisement.description_normalized, "") + " "
        ).like(phrase_pattern, escape="\\")
        page_phrase = (
            " " + func.coalesce(Fanpage.page_name_normalized, "") + " "
        ).like(phrase_pattern, escape="\\")

        title_bonus = 300_000 if criteria.search_mode == "product" else 220_000
        terms.extend(
            [
                func.least(400_000, cast(func.round(ad_ts_rank * 400_000), BigInteger)),
                func.least(150_000, cast(func.round(page_ts_rank * 150_000), BigInteger)),
                case((title_phrase, title_bonus), else_=0),
                case((body_phrase, 120_000), else_=0),
                case((desc_phrase, 70_000), else_=0),
                case((page_phrase, 150_000), else_=0),
            ]
        )

    if raw_trimmed and " " not in raw_trimmed:
        terms.append(
            case(
                (
                    or_(
                        Advertisement.library_id == raw_trimmed,
                        Advertisement.page_id == raw_trimmed,
                    ),
                    400_000,
                ),
                else_=0,
            )
        )
        domain_candidate = raw_trimmed.casefold().rstrip(".")
        if "." in domain_candidate and len(domain_candidate) <= 253:
            domain_match = exists().where(
                advertisement_domains.c.advertisement_id == Advertisement.id,
                Domain.id == advertisement_domains.c.domain_id,
                Domain.verification_status == "verified",
                or_(
                    Domain.hostname == domain_candidate,
                    Domain.registrable_domain == domain_candidate,
                ),
            )
            terms.append(case((domain_match, 180_000), else_=0))

    if not terms:
        return cast(literal(0), BigInteger)

    summed = terms[0]
    for term in terms[1:]:
        summed = summed + term
    return cast(func.least(1_000_000, summed), BigInteger)


def _primary_sort_expression(
    sort_by: LocalSortField,
    *,
    running_days_expr: Any,
    relevance_expr: Any,
) -> Any:
    mapping: dict[LocalSortField, Any] = {
        "relevance": relevance_expr,
        "start_date": Advertisement.start_date,
        "running_days": running_days_expr,
        "first_seen_at": Advertisement.first_seen_at,
        "last_seen_at": Advertisement.last_seen_at,
    }
    return mapping[sort_by]


def _order_by_clauses(
    *,
    sort_by: LocalSortField,
    sort_direction: LocalSortDirection,
    primary_expr: Any,
) -> tuple[Any, ...]:
    primary_dir = (
        nullslast(primary_expr.desc())
        if sort_direction == "desc"
        else nullslast(primary_expr.asc())
    )
    if sort_by == "last_seen_at":
        return (primary_dir, Advertisement.id.desc())
    return (primary_dir, Advertisement.last_seen_at.desc(), Advertisement.id.desc())


def _keyset_cursor_predicate(
    *,
    criteria: LocalAdSearchCriteria,
    primary_expr: Any,
    cursor: LocalAdCursorKey,
) -> Any:
    if criteria.sort_by == "last_seen_at":
        tie_id = Advertisement.id < cursor.id
        assert cursor.primary_datetime is not None
        if criteria.sort_direction == "desc":
            return or_(
                Advertisement.last_seen_at < cursor.primary_datetime,
                and_(Advertisement.last_seen_at == cursor.primary_datetime, tie_id),
            )
        return or_(
            Advertisement.last_seen_at > cursor.primary_datetime,
            and_(Advertisement.last_seen_at == cursor.primary_datetime, tie_id),
        )

    tie_after = or_(
        Advertisement.last_seen_at < cursor.last_seen_at,
        and_(
            Advertisement.last_seen_at == cursor.last_seen_at,
            Advertisement.id < cursor.id,
        ),
    )

    if cursor.is_primary_null:
        return and_(primary_expr.is_(None), tie_after)

    cursor_value: Any
    if criteria.sort_by in {"relevance", "running_days"}:
        cursor_value = cursor.primary_int
    elif criteria.sort_by == "start_date":
        cursor_value = cursor.primary_date
    else:
        cursor_value = cursor.primary_datetime

    assert cursor_value is not None
    cmp_expr = (
        primary_expr < cursor_value
        if criteria.sort_direction == "desc"
        else primary_expr > cursor_value
    )
    return or_(
        primary_expr.is_(None),
        cmp_expr,
        and_(primary_expr == cursor_value, tie_after),
    )
