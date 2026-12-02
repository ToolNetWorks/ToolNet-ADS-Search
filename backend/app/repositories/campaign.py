"""Authorized local read queries and tenant-scoped draft repository for TASK 13."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, delete, exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.db.session import session_transaction
from backend.app.models import (
    Advertisement,
    AdvertisementAnalytics,
    AdvertisementMetricEvidence,
    AdvertisementProductEvidence,
    AdvertisementSource,
    CampaignDraftRow,
    Creative,
    CreativeGroup,
    CreativeGroupMember,
    Domain,
    Fanpage,
)
from backend.app.models.domain import advertisement_domains
from backend.app.models.duplicate import DUPLICATE_ALGORITHM_VERSION
from backend.app.repositories.ad_analytics import analytics_validity_predicate
from backend.app.repositories.base import affected_row_count
from backend.app.repositories.metric_evidence import metric_geography_policy
from backend.app.repositories.source_policy import (
    advertisement_source_policy_predicate,
    valid_source_row_predicate,
)
from backend.app.schemas.campaign import (
    CampaignDraftRecord,
    CampaignDraftRepositoryProtocol,
    CampaignDraftSourceRef,
    CampaignDraftStatus,
)
from backend.app.schemas.metrics import MetricComparisonContext, metric_fingerprint

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


@dataclass(frozen=True)
class AuthorizedCampaignCreativeRow:
    id: UUID
    source_provider: str
    media_type: str
    media_url: str | None
    media_url_kind: str
    thumbnail_url: str | None
    sha256: str | None
    perceptual_hash: str | None


@dataclass(frozen=True)
class AuthorizedCampaignAdRow:
    advertisement_id: UUID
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
    providers: tuple[str, ...]
    earliest_retention_expires_at: datetime | None
    creatives: tuple[AuthorizedCampaignCreativeRow, ...]
    verified_domains: tuple[str, ...]
    creative_group_id: UUID | None
    analytics_payload: dict[str, Any] | None
    metric_evidence_payloads: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class AuthorizedCampaignGroupRow:
    group_id: UUID
    classification: str
    media_type: str
    representative_advertisement_id: UUID | None
    ads: tuple[AuthorizedCampaignAdRow, ...]


@dataclass(frozen=True)
class AuthorizedCampaignProductRow:
    product_key: str
    profiles: tuple[dict[str, Any], ...]
    evidence_references: tuple[str, ...]
    ads: tuple[AuthorizedCampaignAdRow, ...]


@dataclass(frozen=True)
class AuthorizedSourceStatus:
    advertisement_id: UUID
    authorized: bool
    providers: tuple[str, ...]
    earliest_retention_expires_at: datetime | None


class CampaignSourceRepository:
    """Read-only authorized local data lookup for Campaign Builder; never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def load_authorized_ad(
        self,
        *,
        advertisement_id: UUID | None = None,
        platform: str = "meta",
        library_id: str | None = None,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        benchmark_fingerprint: str,
        context: MetricComparisonContext | None = None,
    ) -> AuthorizedCampaignAdRow | None:
        """Load one advertisement only if all attached sources satisfy current policy."""

        if not permitted_providers:
            return None
        if advertisement_id is None and (library_id is None or not library_id.strip()):
            return None

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        filters = [policy_pred]
        if advertisement_id is not None:
            filters.append(Advertisement.id == advertisement_id)
        else:
            assert library_id is not None
            filters.append(Advertisement.platform == platform.strip().casefold())
            filters.append(Advertisement.library_id == library_id.strip())

        ad_ids = list(
            (
                await self.session.scalars(
                    select(Advertisement.id).where(*filters).limit(1)
                )
            ).all()
        )
        if not ad_ids:
            return None
        hydrated = await self._hydrate_ads(
            ad_ids,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
            benchmark_fingerprint=benchmark_fingerprint,
            context=context,
        )
        return hydrated.get(ad_ids[0])

    async def load_authorized_creative_group(
        self,
        *,
        group_id: UUID,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        benchmark_fingerprint: str,
        context: MetricComparisonContext | None = None,
        member_limit: int = 20,
    ) -> AuthorizedCampaignGroupRow | None:
        """Load a creative group only when at least 2 authorized members remain."""

        if not permitted_providers or member_limit < 1:
            return None

        grp = await self.session.scalar(
            select(CreativeGroup).where(CreativeGroup.id == group_id)
        )
        if grp is None:
            return None

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        member_ad_ids = list(
            (
                await self.session.scalars(
                    select(CreativeGroupMember.advertisement_id)
                    .join(
                        Advertisement,
                        Advertisement.id == CreativeGroupMember.advertisement_id,
                    )
                    .where(
                        CreativeGroupMember.group_id == group_id,
                        policy_pred,
                    )
                    .order_by(
                        CreativeGroupMember.is_representative.desc(),
                        Advertisement.last_seen_at.desc(),
                        Advertisement.id.asc(),
                    )
                    .limit(member_limit)
                )
            ).all()
        )
        if len(member_ad_ids) < 2:
            return None

        hydrated = await self._hydrate_ads(
            member_ad_ids,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
            benchmark_fingerprint=benchmark_fingerprint,
            context=context,
        )
        ads = tuple(hydrated[ad_id] for ad_id in member_ad_ids if ad_id in hydrated)
        if len(ads) < 2:
            return None
        return AuthorizedCampaignGroupRow(
            group_id=grp.id,
            classification=grp.classification,
            media_type=grp.media_type,
            representative_advertisement_id=grp.representative_advertisement_id,
            ads=ads,
        )

    async def load_authorized_winning_product(
        self,
        *,
        product_key: str,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        benchmark_fingerprint: str,
        context: MetricComparisonContext | None = None,
        ad_limit: int = 10,
    ) -> AuthorizedCampaignProductRow | None:
        """Load verified product evidence and authorized ads for a product_key."""

        if not permitted_providers or len(product_key) != 64 or ad_limit < 1:
            return None

        evidence = AdvertisementProductEvidence
        ad = Advertisement
        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        ev_source = aliased(AdvertisementSource)
        valid_evidence = and_(
            evidence.product_key == product_key,
            evidence.verification_status == "verified",
            evidence.observed_at <= evaluated_at,
            evidence.source_provider.in_(sorted(permitted_providers)),
            evidence.expires_at.is_(None) | (evidence.expires_at > evaluated_at),
            exists(
                select(1)
                .select_from(ev_source)
                .where(
                    ev_source.advertisement_id == ad.id,
                    ev_source.provider == evidence.source_provider,
                    valid_source_row_predicate(
                        permitted_providers=permitted_providers,
                        evaluated_at=evaluated_at,
                        provider_allowed_countries=provider_allowed_countries,
                        source_model=ev_source,
                        ad_model=ad,
                    ),
                )
            ),
        )
        rows = (
            await self.session.execute(
                select(
                    evidence.advertisement_id,
                    evidence.profile,
                    evidence.evidence_reference,
                )
                .join(ad, ad.id == evidence.advertisement_id)
                .where(valid_evidence, policy_pred)
                .order_by(ad.last_seen_at.desc(), ad.id.asc())
                .limit(ad_limit)
            )
        ).all()
        if not rows:
            return None

        ad_ids = list(dict.fromkeys(row.advertisement_id for row in rows))
        hydrated = await self._hydrate_ads(
            ad_ids,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
            benchmark_fingerprint=benchmark_fingerprint,
            context=context,
        )
        ads = tuple(hydrated[ad_id] for ad_id in ad_ids if ad_id in hydrated)
        if not ads:
            return None
        profiles = tuple(dict(row.profile) for row in rows if isinstance(row.profile, dict))
        refs = tuple(dict.fromkeys(str(row.evidence_reference) for row in rows))
        return AuthorizedCampaignProductRow(
            product_key=product_key,
            profiles=profiles,
            evidence_references=refs,
            ads=ads,
        )

    async def load_authorized_ads_for_fanpage(
        self,
        *,
        platform: str,
        page_id: str,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        benchmark_fingerprint: str,
        context: MetricComparisonContext | None = None,
        limit: int = 10,
    ) -> tuple[AuthorizedCampaignAdRow, ...]:
        """Load bounded authorized ads belonging to a specific Fanpage."""

        if not permitted_providers or limit < 1:
            return ()

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        ad_ids = list(
            (
                await self.session.scalars(
                    select(Advertisement.id)
                    .where(
                        Advertisement.platform == platform.strip().casefold(),
                        Advertisement.page_id == page_id.strip(),
                        policy_pred,
                    )
                    .order_by(Advertisement.last_seen_at.desc(), Advertisement.id.asc())
                    .limit(limit)
                )
            ).all()
        )
        if not ad_ids:
            return ()
        hydrated = await self._hydrate_ads(
            ad_ids,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
            benchmark_fingerprint=benchmark_fingerprint,
            context=context,
        )
        return tuple(hydrated[ad_id] for ad_id in ad_ids if ad_id in hydrated)

    async def load_authorized_ads_for_domain(
        self,
        *,
        registrable_domain: str,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        benchmark_fingerprint: str,
        context: MetricComparisonContext | None = None,
        limit: int = 10,
    ) -> tuple[AuthorizedCampaignAdRow, ...]:
        """Load bounded authorized ads linked to a verified product domain."""

        if not permitted_providers or limit < 1:
            return ()

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        ad_ids = list(
            (
                await self.session.scalars(
                    select(Advertisement.id)
                    .where(
                        exists(
                            select(1)
                            .select_from(advertisement_domains)
                            .join(Domain, Domain.id == advertisement_domains.c.domain_id)
                            .where(
                                advertisement_domains.c.advertisement_id
                                == Advertisement.id,
                                Domain.verification_status == "verified",
                                Domain.registrable_domain
                                == registrable_domain.strip().casefold(),
                            )
                        ),
                        policy_pred,
                    )
                    .order_by(Advertisement.last_seen_at.desc(), Advertisement.id.asc())
                    .limit(limit)
                )
            ).all()
        )
        if not ad_ids:
            return ()
        hydrated = await self._hydrate_ads(
            ad_ids,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
            benchmark_fingerprint=benchmark_fingerprint,
            context=context,
        )
        return tuple(hydrated[ad_id] for ad_id in ad_ids if ad_id in hydrated)

    async def check_authorized_ad_statuses(
        self,
        *,
        advertisement_ids: Sequence[UUID],
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> dict[UUID, AuthorizedSourceStatus]:
        """Verify which advertisement_ids remain authorized and unexpired."""

        unique_ids = list(dict.fromkeys(advertisement_ids))
        if not unique_ids:
            return {}
        if not permitted_providers:
            return {
                ad_id: AuthorizedSourceStatus(
                    advertisement_id=ad_id,
                    authorized=False,
                    providers=(),
                    earliest_retention_expires_at=None,
                )
                for ad_id in unique_ids
            }

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        authorized_ids = set(
            (
                await self.session.scalars(
                    select(Advertisement.id).where(
                        Advertisement.id.in_(unique_ids),
                        policy_pred,
                    )
                )
            ).all()
        )
        source_rows = (
            (
                await self.session.execute(
                    select(
                        AdvertisementSource.advertisement_id,
                        AdvertisementSource.provider,
                        AdvertisementSource.retention_expires_at,
                    ).where(AdvertisementSource.advertisement_id.in_(authorized_ids))
                )
            ).all()
            if authorized_ids
            else []
        )
        providers_by_ad: dict[UUID, list[str]] = defaultdict(list)
        expiries_by_ad: dict[UUID, list[datetime]] = defaultdict(list)
        for row in source_rows:
            providers_by_ad[row.advertisement_id].append(row.provider)
            if row.retention_expires_at is not None:
                expiries_by_ad[row.advertisement_id].append(row.retention_expires_at)

        statuses: dict[UUID, AuthorizedSourceStatus] = {}
        for ad_id in unique_ids:
            if ad_id not in authorized_ids:
                statuses[ad_id] = AuthorizedSourceStatus(
                    advertisement_id=ad_id,
                    authorized=False,
                    providers=(),
                    earliest_retention_expires_at=None,
                )
                continue
            expiries = expiries_by_ad.get(ad_id, [])
            statuses[ad_id] = AuthorizedSourceStatus(
                advertisement_id=ad_id,
                authorized=True,
                providers=tuple(sorted(set(providers_by_ad.get(ad_id, [])))),
                earliest_retention_expires_at=min(expiries) if expiries else None,
            )
        return statuses

    async def check_winning_product_authorized(
        self,
        *,
        product_key: str,
        advertisement_ids: Sequence[UUID],
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> bool:
        """Return True only if at least one authorized, verified product evidence remains."""

        if not permitted_providers or len(product_key) != 64 or not advertisement_ids:
            return False
        evidence = AdvertisementProductEvidence
        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        matched = await self.session.scalar(
            select(evidence.id)
            .join(Advertisement, Advertisement.id == evidence.advertisement_id)
            .where(
                evidence.product_key == product_key,
                evidence.advertisement_id.in_(list(advertisement_ids)),
                evidence.verification_status == "verified",
                evidence.observed_at <= evaluated_at,
                evidence.source_provider.in_(sorted(permitted_providers)),
                evidence.expires_at.is_(None) | (evidence.expires_at > evaluated_at),
                policy_pred,
            )
            .limit(1)
        )
        return matched is not None

    async def _hydrate_ads(
        self,
        ad_ids: Sequence[UUID],
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        benchmark_fingerprint: str,
        context: MetricComparisonContext | None,
    ) -> dict[UUID, AuthorizedCampaignAdRow]:
        if not ad_ids:
            return {}

        ad_rows = (
            await self.session.execute(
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
                )
                .select_from(Advertisement)
                .outerjoin(
                    Fanpage,
                    and_(
                        Advertisement.platform == Fanpage.platform,
                        Advertisement.page_id == Fanpage.page_id,
                    ),
                )
                .where(Advertisement.id.in_(ad_ids))
            )
        ).all()

        creatives_by_ad: dict[UUID, list[AuthorizedCampaignCreativeRow]] = defaultdict(list)
        for c in (
            await self.session.execute(
                select(
                    Creative.id,
                    Creative.advertisement_id,
                    Creative.source_provider,
                    Creative.media_type,
                    Creative.media_url,
                    Creative.media_url_kind,
                    Creative.thumbnail_url,
                    Creative.sha256,
                    Creative.perceptual_hash,
                )
                .where(Creative.advertisement_id.in_(ad_ids))
                .order_by(Creative.first_seen_at.asc(), Creative.id.asc())
            )
        ).all():
            creatives_by_ad[c.advertisement_id].append(
                AuthorizedCampaignCreativeRow(
                    id=c.id,
                    source_provider=c.source_provider,
                    media_type=c.media_type,
                    media_url=c.media_url,
                    media_url_kind=c.media_url_kind,
                    thumbnail_url=c.thumbnail_url,
                    sha256=c.sha256,
                    perceptual_hash=c.perceptual_hash,
                )
            )

        domains_by_ad: dict[UUID, list[str]] = defaultdict(list)
        for d in (
            await self.session.execute(
                select(
                    advertisement_domains.c.advertisement_id,
                    Domain.registrable_domain,
                )
                .select_from(advertisement_domains)
                .join(Domain, Domain.id == advertisement_domains.c.domain_id)
                .where(
                    advertisement_domains.c.advertisement_id.in_(ad_ids),
                    Domain.verification_status == "verified",
                )
                .distinct()
            )
        ).all():
            domains_by_ad[d.advertisement_id].append(str(d.registrable_domain))

        providers_by_ad: dict[UUID, list[str]] = defaultdict(list)
        expiries_by_ad: dict[UUID, list[datetime]] = defaultdict(list)
        for src in (
            await self.session.execute(
                select(
                    AdvertisementSource.advertisement_id,
                    AdvertisementSource.provider,
                    AdvertisementSource.retention_expires_at,
                ).where(AdvertisementSource.advertisement_id.in_(ad_ids))
            )
        ).all():
            providers_by_ad[src.advertisement_id].append(str(src.provider))
            if src.retention_expires_at is not None:
                expiries_by_ad[src.advertisement_id].append(src.retention_expires_at)

        group_by_ad: dict[UUID, UUID] = {}
        for g in (
            await self.session.execute(
                select(
                    CreativeGroupMember.advertisement_id,
                    CreativeGroupMember.group_id,
                ).where(
                    CreativeGroupMember.advertisement_id.in_(ad_ids),
                    CreativeGroupMember.algorithm_version == DUPLICATE_ALGORITHM_VERSION,
                )
            )
        ).all():
            group_by_ad[g.advertisement_id] = g.group_id

        analytics_stmt = (
            select(
                AdvertisementAnalytics.advertisement_id,
                AdvertisementAnalytics.payload,
            )
            .where(
                AdvertisementAnalytics.advertisement_id.in_(ad_ids),
                analytics_validity_predicate(
                    AdvertisementAnalytics,
                    evaluated_at=evaluated_at,
                    benchmark_fingerprint=benchmark_fingerprint,
                    permitted_providers=permitted_providers,
                    provider_allowed_countries=provider_allowed_countries,
                ),
            )
            .order_by(
                AdvertisementAnalytics.advertisement_id,
                AdvertisementAnalytics.calculated_at.desc(),
                AdvertisementAnalytics.context_key,
                AdvertisementAnalytics.id,
            )
        )
        if context is not None:
            analytics_stmt = analytics_stmt.where(
                AdvertisementAnalytics.context_key
                == metric_fingerprint(context.model_dump(mode="json"))
            )
        analytics_by_ad: dict[UUID, dict[str, Any]] = {}
        for a in (await self.session.execute(analytics_stmt)).all():
            if a.advertisement_id not in analytics_by_ad and isinstance(a.payload, dict):
                analytics_by_ad[a.advertisement_id] = dict(a.payload)

        ev_stmt = (
            select(
                AdvertisementMetricEvidence.advertisement_id,
                AdvertisementMetricEvidence.payload,
            )
            .where(
                AdvertisementMetricEvidence.advertisement_id.in_(ad_ids),
                AdvertisementMetricEvidence.observed_at <= evaluated_at,
                (
                    AdvertisementMetricEvidence.expires_at.is_(None)
                    | (AdvertisementMetricEvidence.expires_at > evaluated_at)
                ),
                metric_geography_policy(
                    AdvertisementMetricEvidence,
                    permitted_providers=permitted_providers,
                    provider_allowed_countries=provider_allowed_countries,
                ),
            )
            .order_by(AdvertisementMetricEvidence.observed_at.desc())
        )
        if context is not None:
            allowed_scopes = {
                context.metric_scope.key,
                context.metric_scope.model_copy(
                    update={"geographic_scope": "region:EU"}
                ).key,
            }
            ev_stmt = ev_stmt.where(
                AdvertisementMetricEvidence.source_provider == context.source_provider,
                AdvertisementMetricEvidence.scope_key.in_(sorted(allowed_scopes)),
                AdvertisementMetricEvidence.currency.in_(
                    ["", context.currency] if context.currency else [""]
                ),
            )
        evidence_by_ad: dict[UUID, list[dict[str, Any]]] = defaultdict(list)
        for ev in (await self.session.execute(ev_stmt)).all():
            if isinstance(ev.payload, dict):
                evidence_by_ad[ev.advertisement_id].append(dict(ev.payload))

        result: dict[UUID, AuthorizedCampaignAdRow] = {}
        for row in ad_rows:
            expiries = expiries_by_ad.get(row.id, [])
            result[row.id] = AuthorizedCampaignAdRow(
                advertisement_id=row.id,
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
                publisher_platforms=tuple(
                    str(item) for item in (row.publisher_platforms or [])
                ),
                country_code=row.country_code,
                language=row.language,
                category=row.category,
                impressions_min=row.impressions_min,
                impressions_max=row.impressions_max,
                first_seen_at=row.first_seen_at,
                last_seen_at=row.last_seen_at,
                providers=tuple(sorted(set(providers_by_ad.get(row.id, [])))),
                earliest_retention_expires_at=min(expiries) if expiries else None,
                creatives=tuple(creatives_by_ad.get(row.id, ())),
                verified_domains=tuple(sorted(set(domains_by_ad.get(row.id, [])))),
                creative_group_id=group_by_ad.get(row.id),
                analytics_payload=analytics_by_ad.get(row.id),
                metric_evidence_payloads=tuple(evidence_by_ad.get(row.id, ())),
            )
        return result


class InMemoryCampaignDraftStore(CampaignDraftRepositoryProtocol):
    """Instance-scoped tenant-isolated draft repository contract (pre-TASK 15 DB table).

    This implementation never shares module-level mutable state and enforces the
    exact ``(tenant_id, owner_user_id, expected_version)`` invariants that TASK 15's
    PostgreSQL ``campaign_drafts`` table (with foreign keys to ``tenants`` and
    ``users``) will implement.
    """

    def __init__(self) -> None:
        self._records: dict[UUID, CampaignDraftRecord] = {}

    async def count_by_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int:
        return sum(
            1
            for record in self._records.values()
            if record.tenant_id == tenant_id and record.owner_user_id == owner_user_id
        )

    async def create(self, record: CampaignDraftRecord) -> CampaignDraftRecord:
        if record.draft_id in self._records:
            raise ValueError("Campaign draft identifier already exists.")
        self._records[record.draft_id] = record
        return record

    async def get_for_owner(
        self, *, draft_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> CampaignDraftRecord | None:
        record = self._records.get(draft_id)
        if record is None:
            return None
        if record.tenant_id != tenant_id or record.owner_user_id != owner_user_id:
            return None
        return record

    async def list_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[CampaignDraftRecord, ...]:
        if limit < 1 or offset < 0:
            raise ValueError("Invalid pagination bounds.")
        owned = [
            record
            for record in self._records.values()
            if record.tenant_id == tenant_id and record.owner_user_id == owner_user_id
        ]
        owned.sort(
            key=lambda item: (item.updated_at, item.draft_id),
            reverse=True,
        )
        return tuple(owned[offset : offset + limit])

    async def update_for_owner(
        self, record: CampaignDraftRecord, *, expected_version: int
    ) -> CampaignDraftRecord:
        existing = self._records.get(record.draft_id)
        if (
            existing is None
            or existing.tenant_id != record.tenant_id
            or existing.owner_user_id != record.owner_user_id
        ):
            raise KeyError("Campaign draft not found for owner.")
        if existing.version != expected_version:
            raise ValueError("Campaign draft version conflict.")
        self._records[record.draft_id] = record
        return record

    async def delete_for_owner(
        self, *, draft_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool:
        existing = self._records.get(draft_id)
        if (
            existing is None
            or existing.tenant_id != tenant_id
            or existing.owner_user_id != owner_user_id
        ):
            return False
        del self._records[draft_id]
        return True


def _draft_row_to_record(row: CampaignDraftRow) -> CampaignDraftRecord:
    return CampaignDraftRecord(
        draft_id=row.id,
        tenant_id=row.tenant_id,
        owner_user_id=row.owner_user_id,
        version=row.version,
        status=row.status if row.status in {"draft", "archived"} else "draft",  # type: ignore[arg-type]
        plan_payload=dict(row.plan_payload),
        source_refs=CampaignDraftSourceRef.model_validate(row.source_refs),
        copied_from_draft_id=row.copied_from_draft_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class PostgresCampaignDraftStore(CampaignDraftRepositoryProtocol):
    """PostgreSQL tenant & owner isolated Campaign Draft repository (TASK 15)."""

    def __init__(self, *, session_factory: SessionFactory | None = None) -> None:
        self._session_factory: SessionFactory = session_factory or session_transaction

    async def count_by_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int:
        async with self._session_factory() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(CampaignDraftRow)
                .where(
                    CampaignDraftRow.tenant_id == tenant_id,
                    CampaignDraftRow.owner_user_id == owner_user_id,
                )
            )
            return int(count or 0)

    async def create(self, record: CampaignDraftRecord) -> CampaignDraftRecord:
        status_val: CampaignDraftStatus = record.status
        async with self._session_factory() as session:
            row = CampaignDraftRow(
                id=record.draft_id,
                tenant_id=record.tenant_id,
                owner_user_id=record.owner_user_id,
                version=record.version,
                status=status_val,
                source_origin=record.source_refs.origin,
                plan_payload=dict(record.plan_payload),
                source_refs=record.source_refs.model_dump(mode="json"),
                copied_from_draft_id=record.copied_from_draft_id,
                created_at=record.created_at,
                updated_at=record.updated_at,
            )
            session.add(row)
            try:
                await session.flush()
            except IntegrityError:
                raise ValueError("Campaign draft identifier already exists.") from None
            return _draft_row_to_record(row)

    async def get_for_owner(
        self, *, draft_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> CampaignDraftRecord | None:
        async with self._session_factory() as session:
            row = await session.scalar(
                select(CampaignDraftRow).where(
                    CampaignDraftRow.id == draft_id,
                    CampaignDraftRow.tenant_id == tenant_id,
                    CampaignDraftRow.owner_user_id == owner_user_id,
                )
            )
            return _draft_row_to_record(row) if row is not None else None

    async def list_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[CampaignDraftRecord, ...]:
        if limit < 1 or offset < 0:
            raise ValueError("Invalid pagination bounds.")
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(CampaignDraftRow)
                .where(
                    CampaignDraftRow.tenant_id == tenant_id,
                    CampaignDraftRow.owner_user_id == owner_user_id,
                )
                .order_by(CampaignDraftRow.updated_at.desc(), CampaignDraftRow.id.desc())
                .limit(limit)
                .offset(offset)
            )
            return tuple(_draft_row_to_record(r) for r in rows.all())

    async def update_for_owner(
        self, record: CampaignDraftRecord, *, expected_version: int
    ) -> CampaignDraftRecord:
        async with self._session_factory() as session:
            existing = await session.scalar(
                select(CampaignDraftRow).where(
                    CampaignDraftRow.id == record.draft_id,
                    CampaignDraftRow.tenant_id == record.tenant_id,
                    CampaignDraftRow.owner_user_id == record.owner_user_id,
                )
            )
            if existing is None:
                raise KeyError("Campaign draft not found for owner.")
            res = await session.execute(
                update(CampaignDraftRow)
                .where(
                    CampaignDraftRow.id == record.draft_id,
                    CampaignDraftRow.tenant_id == record.tenant_id,
                    CampaignDraftRow.owner_user_id == record.owner_user_id,
                    CampaignDraftRow.version == expected_version,
                )
                .values(
                    version=record.version,
                    status=record.status,
                    source_origin=record.source_refs.origin,
                    plan_payload=dict(record.plan_payload),
                    source_refs=record.source_refs.model_dump(mode="json"),
                    updated_at=record.updated_at,
                )
            )
            if not affected_row_count(res):
                raise ValueError("Campaign draft version conflict.")
            refreshed = await session.scalar(
                select(CampaignDraftRow).where(CampaignDraftRow.id == record.draft_id)
            )
            assert refreshed is not None
            return _draft_row_to_record(refreshed)

    async def delete_for_owner(
        self, *, draft_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool:
        async with self._session_factory() as session:
            res = await session.execute(
                delete(CampaignDraftRow).where(
                    CampaignDraftRow.id == draft_id,
                    CampaignDraftRow.tenant_id == tenant_id,
                    CampaignDraftRow.owner_user_id == owner_user_id,
                )
            )
            return affected_row_count(res) > 0
