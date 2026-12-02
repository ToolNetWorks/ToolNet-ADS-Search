"""Indexed, source-policy-enforced PostgreSQL persistence & queries for tracking history."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    and_,
    case,
    distinct,
    exists,
    func,
    or_,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.models import (
    AdTrackingSnapshot,
    Advertisement,
    CreativeGroup,
    CreativeGroupMember,
    CreativeGroupSnapshotMember,
    CreativeGroupSnapshotRecord,
    Domain,
    Fanpage,
    FanpageTrackingSnapshot,
    ad_snapshot_domains,
)
from backend.app.models._types import (
    OBSERVATION_METADATA_KEYS,
    require_provider,
    require_sha256,
    safe_source_metadata,
)
from backend.app.models.domain import advertisement_domains
from backend.app.repositories.source_policy import advertisement_source_policy_predicate


@dataclass(frozen=True)
class AdSnapshotUpsert:
    """Validated point-in-time verified ad snapshot payload."""

    advertisement_id: UUID
    platform: str
    library_id: str
    provider: str
    page_id: str | None
    snapshot_date: date
    observed_at: datetime
    source_updated_at: datetime | None
    status: str
    start_date: date | None
    end_date: date | None
    impressions_min: int | None
    impressions_max: int | None
    creative_count: int
    creative_signature: str | None
    observed_scope: str
    data_quality: str
    evidence: dict[str, Any] | None
    state_fingerprint: str
    verified_domain_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class FanpageSnapshotUpsert:
    """Validated point-in-time Fanpage metadata snapshot payload."""

    fanpage_id: UUID
    platform: str
    page_id: str
    provider: str
    snapshot_date: date
    observed_at: datetime
    page_name: str
    followers: int | None
    likes: int | None
    metadata_fingerprint: str


@dataclass(frozen=True)
class CreativeGroupSnapshotMemberInput:
    advertisement_id: UUID
    classification: str
    match_method: str
    ad_status: str
    platform: str
    page_id: str | None
    is_representative: bool


@dataclass(frozen=True)
class CreativeGroupSnapshotUpsert:
    """Immutable point-in-time cluster snapshot payload."""

    observed_group_id: UUID
    group_key: str
    algorithm_version: str
    classification: str
    media_type: str
    representative_advertisement_id: UUID | None
    snapshot_date: date
    observed_at: datetime
    matching_evidence: dict[str, Any]
    state_fingerprint: str
    members: tuple[CreativeGroupSnapshotMemberInput, ...]


@dataclass(frozen=True)
class AuthorizedAdBaseline:
    id: UUID
    platform: str
    library_id: str
    page_id: str | None
    page_name: str | None
    title: str | None
    status: str
    start_date: date | None
    end_date: date | None
    first_seen_at: datetime
    last_seen_at: datetime
    providers: tuple[str, ...]
    verified_domains: tuple[str, ...]
    current_creative_count: int
    current_creative_group_id: UUID | None


@dataclass(frozen=True)
class AdTimelineSnapshotRow:
    snapshot_id: UUID
    snapshot_date: date
    observed_at: datetime
    last_confirmed_at: datetime
    confirmation_count: int
    source_updated_at: datetime | None
    provider: str
    page_id: str | None
    status: str
    start_date: date | None
    end_date: date | None
    impressions_min: int | None
    impressions_max: int | None
    creative_count: int
    creative_signature: str | None
    observed_scope: str
    data_quality: str
    evidence: dict[str, Any] | None
    verified_domains: tuple[str, ...]
    creative_group_id: UUID | None
    creative_group_key: str | None
    creative_group_classification: str | None
    creative_group_member_count: int | None


@dataclass(frozen=True)
class CreativeGroupTargetMeta:
    group_id: UUID | None
    group_key: str
    classification: str
    media_type: str
    algorithm_version: str


@dataclass(frozen=True)
class FanpageMetadataSnapshotRow:
    snapshot_date: date
    observed_at: datetime
    last_confirmed_at: datetime
    provider: str
    page_name: str
    followers: int | None
    likes: int | None


@dataclass(frozen=True)
class VerifiedDomainMeta:
    registrable_domain: str
    verified_hostnames: tuple[str, ...]


@dataclass(frozen=True)
class DailyGrowthMetricRow:
    snapshot_date: date
    observed_ads: int
    active_ads: int
    stopped_ads: int
    unknown_status_ads: int
    newly_launched_ads: int
    newly_discovered_ads: int
    creative_groups: int
    exact_duplicate_ads: int
    near_duplicate_ads: int
    fanpage_related_ads: int
    domain_related_ads: int
    distinct_fanpages: int
    min_observed_at: datetime
    max_confirmed_at: datetime


@dataclass(frozen=True)
class WindowGrowthSummaryRow:
    observed_ads: int
    active_ads: int
    stopped_ads: int
    unknown_status_ads: int
    newly_launched_ads: int
    newly_discovered_ads: int
    creative_groups: int
    exact_duplicate_ads: int
    near_duplicate_ads: int
    fanpage_related_ads: int
    domain_related_ads: int
    ads_with_start_date_count: int
    distinct_fanpages: int
    observed_snapshot_days: int
    min_observed_at: datetime | None
    max_confirmed_at: datetime | None


class HistoryRepository:
    """Session-scoped, source-policy-enforced PostgreSQL snapshot persistence & queries."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------ #
    # Batch writes (idempotent, sorted to avoid deadlocks, zero N+1)
    # ------------------------------------------------------------------ #

    async def record_ad_snapshots_batch(
        self, records: Sequence[AdSnapshotUpsert]
    ) -> dict[tuple[UUID, str, date, str], UUID]:
        """Idempotently record verified ad tracking snapshots and confirmed timestamps."""

        if not records:
            return {}

        deduped: dict[tuple[UUID, str, date, str], AdSnapshotUpsert] = {}
        domain_links_by_key: dict[tuple[UUID, str, date, str], set[UUID]] = defaultdict(
            set
        )
        for item in records:
            provider = require_provider(item.provider)
            state_fp = require_sha256(item.state_fingerprint)
            assert state_fp is not None
            key = (item.advertisement_id, provider, item.snapshot_date, state_fp)
            if item.verified_domain_ids:
                domain_links_by_key[key].update(item.verified_domain_ids)
            existing = deduped.get(key)
            if existing is None:
                deduped[key] = item
                continue
            deduped[key] = AdSnapshotUpsert(
                advertisement_id=item.advertisement_id,
                platform=existing.platform,
                library_id=existing.library_id,
                provider=provider,
                page_id=item.page_id or existing.page_id,
                snapshot_date=item.snapshot_date,
                observed_at=min(existing.observed_at, item.observed_at),
                source_updated_at=item.source_updated_at or existing.source_updated_at,
                status=existing.status,
                start_date=existing.start_date,
                end_date=existing.end_date,
                impressions_min=existing.impressions_min,
                impressions_max=existing.impressions_max,
                creative_count=existing.creative_count,
                creative_signature=existing.creative_signature,
                observed_scope=existing.observed_scope,
                data_quality=existing.data_quality,
                evidence=existing.evidence,
                state_fingerprint=state_fp,
                verified_domain_ids=tuple(sorted(domain_links_by_key[key])),
            )

        ordered_keys = sorted(deduped)
        # Compute batch min/max timestamps per conflict key properly when collapsed.
        max_confirmed_by_key: dict[tuple[UUID, str, date, str], datetime] = {}
        for item in records:
            key = (
                item.advertisement_id,
                require_provider(item.provider),
                item.snapshot_date,
                item.state_fingerprint,
            )
            cur = max_confirmed_by_key.get(key)
            obs_utc = _ensure_utc(item.observed_at)
            if cur is None or obs_utc > cur:
                max_confirmed_by_key[key] = obs_utc

        values = [
            {
                "id": uuid4(),
                "advertisement_id": deduped[k].advertisement_id,
                "platform": deduped[k].platform,
                "library_id": deduped[k].library_id,
                "provider": k[1],
                "page_id": deduped[k].page_id,
                "snapshot_date": deduped[k].snapshot_date,
                "observed_at": _ensure_utc(deduped[k].observed_at),
                "last_confirmed_at": max_confirmed_by_key[k],
                "confirmation_count": 1,
                "source_updated_at": deduped[k].source_updated_at,
                "status": deduped[k].status,
                "start_date": deduped[k].start_date,
                "end_date": deduped[k].end_date,
                "impressions_min": deduped[k].impressions_min,
                "impressions_max": deduped[k].impressions_max,
                "creative_count": deduped[k].creative_count,
                "creative_signature": require_sha256(deduped[k].creative_signature),
                "observed_scope": deduped[k].observed_scope,
                "data_quality": deduped[k].data_quality,
                "evidence": safe_source_metadata(
                    deduped[k].evidence, allowed_keys=OBSERVATION_METADATA_KEYS
                ),
                "state_fingerprint": k[3],
            }
            for k in ordered_keys
        ]
        insert_stmt = pg_insert(AdTrackingSnapshot).values(values)
        excluded = insert_stmt.excluded
        upsert_stmt = (
            insert_stmt.on_conflict_do_update(
                index_elements=[
                    "advertisement_id",
                    "provider",
                    "snapshot_date",
                    "state_fingerprint",
                ],
                set_={
                    "observed_at": func.least(
                        AdTrackingSnapshot.observed_at, excluded.observed_at
                    ),
                    "last_confirmed_at": func.greatest(
                        AdTrackingSnapshot.last_confirmed_at, excluded.last_confirmed_at
                    ),
                    "confirmation_count": (
                        AdTrackingSnapshot.confirmation_count
                        + case(
                            (
                                or_(
                                    excluded.last_confirmed_at
                                    > AdTrackingSnapshot.last_confirmed_at,
                                    excluded.observed_at < AdTrackingSnapshot.observed_at,
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    "source_updated_at": func.coalesce(
                        AdTrackingSnapshot.source_updated_at,
                        excluded.source_updated_at,
                    ),
                    "updated_at": func.now(),
                },
                where=or_(
                    excluded.last_confirmed_at > AdTrackingSnapshot.last_confirmed_at,
                    excluded.observed_at < AdTrackingSnapshot.observed_at,
                ),
            )
            .returning(
                AdTrackingSnapshot.id,
                AdTrackingSnapshot.advertisement_id,
                AdTrackingSnapshot.provider,
                AdTrackingSnapshot.snapshot_date,
                AdTrackingSnapshot.state_fingerprint,
            )
        )
        returned = (await self.session.execute(upsert_stmt)).all()
        id_by_key: dict[tuple[UUID, str, date, str], UUID] = {
            (r.advertisement_id, r.provider, r.snapshot_date, r.state_fingerprint): r.id
            for r in returned
        }

        keys_needing_ids = [
            k for k in ordered_keys if domain_links_by_key.get(k) and k not in id_by_key
        ]
        if keys_needing_ids:
            existing_rows = (
                await self.session.execute(
                    select(
                        AdTrackingSnapshot.id,
                        AdTrackingSnapshot.advertisement_id,
                        AdTrackingSnapshot.provider,
                        AdTrackingSnapshot.snapshot_date,
                        AdTrackingSnapshot.state_fingerprint,
                    ).where(
                        tuple_(
                            AdTrackingSnapshot.advertisement_id,
                            AdTrackingSnapshot.provider,
                            AdTrackingSnapshot.snapshot_date,
                            AdTrackingSnapshot.state_fingerprint,
                        ).in_(keys_needing_ids)
                    )
                )
            ).all()
            for r in existing_rows:
                id_by_key[
                    (r.advertisement_id, r.provider, r.snapshot_date, r.state_fingerprint)
                ] = r.id

        domain_values = [
            {
                "snapshot_id": id_by_key[k],
                "domain_id": dom_id,
                "domain_verification_status": "verified",
            }
            for k in ordered_keys
            if k in id_by_key
            for dom_id in sorted(domain_links_by_key.get(k, set()))
        ]
        if domain_values:
            await self.session.execute(
                pg_insert(ad_snapshot_domains)
                .values(domain_values)
                .on_conflict_do_nothing(index_elements=["snapshot_id", "domain_id"])
            )

        await self.session.flush()
        return id_by_key

    async def record_fanpage_snapshots_batch(
        self, records: Sequence[FanpageSnapshotUpsert]
    ) -> int:
        """Idempotently record provider-scoped Fanpage metadata snapshots."""

        if not records:
            return 0

        deduped: dict[tuple[str, str, str, date, str], FanpageSnapshotUpsert] = {}
        max_confirmed: dict[tuple[str, str, str, date, str], datetime] = {}
        for item in records:
            prov = require_provider(item.provider)
            mfp = require_sha256(item.metadata_fingerprint)
            assert mfp is not None
            key = (item.platform, item.page_id, prov, item.snapshot_date, mfp)
            obs = _ensure_utc(item.observed_at)
            cur_max = max_confirmed.get(key)
            if cur_max is None or obs > cur_max:
                max_confirmed[key] = obs
            existing = deduped.get(key)
            if existing is None or obs < _ensure_utc(existing.observed_at):
                deduped[key] = item

        ordered_keys = sorted(deduped)
        values = [
            {
                "id": uuid4(),
                "fanpage_id": deduped[k].fanpage_id,
                "platform": k[0],
                "page_id": k[1],
                "provider": k[2],
                "snapshot_date": k[3],
                "observed_at": _ensure_utc(deduped[k].observed_at),
                "last_confirmed_at": max_confirmed[k],
                "confirmation_count": 1,
                "page_name": deduped[k].page_name,
                "followers": deduped[k].followers,
                "likes": deduped[k].likes,
                "metadata_fingerprint": k[4],
            }
            for k in ordered_keys
        ]
        stmt = pg_insert(FanpageTrackingSnapshot).values(values)
        excluded = stmt.excluded
        upsert_stmt = (
            stmt.on_conflict_do_update(
                index_elements=[
                    "platform",
                    "page_id",
                    "provider",
                    "snapshot_date",
                    "metadata_fingerprint",
                ],
                set_={
                    "observed_at": func.least(
                        FanpageTrackingSnapshot.observed_at, excluded.observed_at
                    ),
                    "last_confirmed_at": func.greatest(
                        FanpageTrackingSnapshot.last_confirmed_at,
                        excluded.last_confirmed_at,
                    ),
                    "confirmation_count": (
                        FanpageTrackingSnapshot.confirmation_count
                        + case(
                            (
                                or_(
                                    excluded.last_confirmed_at
                                    > FanpageTrackingSnapshot.last_confirmed_at,
                                    excluded.observed_at
                                    < FanpageTrackingSnapshot.observed_at,
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    "updated_at": func.now(),
                },
                where=or_(
                    excluded.last_confirmed_at
                    > FanpageTrackingSnapshot.last_confirmed_at,
                    excluded.observed_at < FanpageTrackingSnapshot.observed_at,
                ),
            )
            .returning(FanpageTrackingSnapshot.id)
        )
        rows = (await self.session.scalars(upsert_stmt)).all()
        await self.session.flush()
        return len(rows)

    async def record_creative_group_snapshots_batch(
        self, groups: Sequence[CreativeGroupSnapshotUpsert]
    ) -> int:
        """Persist immutable point-in-time creative group snapshots and memberships."""

        if not groups:
            return 0

        deduped: dict[tuple[str, str, date, str], CreativeGroupSnapshotUpsert] = {}
        max_confirmed: dict[tuple[str, str, date, str], datetime] = {}
        for item in groups:
            sfp = require_sha256(item.state_fingerprint)
            assert sfp is not None
            key = (
                item.group_key,
                item.algorithm_version,
                item.snapshot_date,
                sfp,
            )
            obs = _ensure_utc(item.observed_at)
            cur_max = max_confirmed.get(key)
            if cur_max is None or obs > cur_max:
                max_confirmed[key] = obs
            existing = deduped.get(key)
            if existing is None or obs < _ensure_utc(existing.observed_at):
                deduped[key] = item

        ordered_keys = sorted(deduped)
        values = [
            {
                "id": uuid4(),
                "observed_group_id": deduped[k].observed_group_id,
                "group_key": k[0],
                "algorithm_version": k[1],
                "classification": deduped[k].classification,
                "media_type": deduped[k].media_type,
                "representative_advertisement_id": deduped[
                    k
                ].representative_advertisement_id,
                "snapshot_date": k[2],
                "observed_at": _ensure_utc(deduped[k].observed_at),
                "last_confirmed_at": max_confirmed[k],
                "confirmation_count": 1,
                "matching_evidence": deduped[k].matching_evidence,
                "state_fingerprint": k[3],
            }
            for k in ordered_keys
        ]
        stmt = pg_insert(CreativeGroupSnapshotRecord).values(values)
        excluded = stmt.excluded
        upsert_stmt = (
            stmt.on_conflict_do_update(
                index_elements=[
                    "group_key",
                    "algorithm_version",
                    "snapshot_date",
                    "state_fingerprint",
                ],
                set_={
                    "observed_at": func.least(
                        CreativeGroupSnapshotRecord.observed_at, excluded.observed_at
                    ),
                    "last_confirmed_at": func.greatest(
                        CreativeGroupSnapshotRecord.last_confirmed_at,
                        excluded.last_confirmed_at,
                    ),
                    "confirmation_count": (
                        CreativeGroupSnapshotRecord.confirmation_count
                        + case(
                            (
                                or_(
                                    excluded.last_confirmed_at
                                    > CreativeGroupSnapshotRecord.last_confirmed_at,
                                    excluded.observed_at
                                    < CreativeGroupSnapshotRecord.observed_at,
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    "updated_at": func.now(),
                },
                where=or_(
                    excluded.last_confirmed_at
                    > CreativeGroupSnapshotRecord.last_confirmed_at,
                    excluded.observed_at < CreativeGroupSnapshotRecord.observed_at,
                ),
            )
            .returning(
                CreativeGroupSnapshotRecord.id,
                CreativeGroupSnapshotRecord.group_key,
                CreativeGroupSnapshotRecord.algorithm_version,
                CreativeGroupSnapshotRecord.snapshot_date,
                CreativeGroupSnapshotRecord.state_fingerprint,
            )
        )
        returned = (await self.session.execute(upsert_stmt)).all()
        snapshot_id_by_key = {
            (
                r.group_key,
                r.algorithm_version,
                r.snapshot_date,
                r.state_fingerprint,
            ): r.id
            for r in returned
        }
        member_values = [
            {
                "id": uuid4(),
                "snapshot_id": snapshot_id_by_key[k],
                "advertisement_id": m.advertisement_id,
                "classification": m.classification,
                "match_method": m.match_method,
                "ad_status": m.ad_status,
                "platform": m.platform,
                "page_id": m.page_id,
                "is_representative": m.is_representative,
            }
            for k in ordered_keys
            if k in snapshot_id_by_key
            for m in sorted(deduped[k].members, key=lambda item: item.advertisement_id)
        ]
        if member_values:
            await self.session.execute(
                pg_insert(CreativeGroupSnapshotMember)
                .values(member_values)
                .on_conflict_do_nothing(
                    index_elements=["snapshot_id", "advertisement_id"]
                )
            )
        await self.session.flush()
        return len(returned)

    # ------------------------------------------------------------------ #
    # Advertisement History & Timeline Queries
    # ------------------------------------------------------------------ #

    async def get_authorized_ad_baseline(
        self,
        *,
        advertisement_id: UUID | None = None,
        platform: str = "meta",
        library_id: str | None = None,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        algorithm_version: str = "creative-dup-v1.0",
    ) -> AuthorizedAdBaseline | None:
        """Resolve an advertisement only if all its attached sources pass current policy."""

        if not permitted_providers:
            return None
        if advertisement_id is None and library_id is None:
            return None

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        stmt = (
            select(Advertisement, Fanpage.page_name)
            .outerjoin(
                Fanpage,
                and_(
                    Advertisement.platform == Fanpage.platform,
                    Advertisement.page_id == Fanpage.page_id,
                ),
            )
            .where(policy_pred)
        )
        if advertisement_id is not None:
            stmt = stmt.where(Advertisement.id == advertisement_id)
        else:
            stmt = stmt.where(
                Advertisement.platform == platform.strip().casefold(),
                Advertisement.library_id == library_id,
            )

        row = (await self.session.execute(stmt)).first()
        if row is None:
            return None
        ad, page_name = row

        from backend.app.models import AdvertisementSource, Creative

        providers = list(
            (
                await self.session.scalars(
                    select(AdvertisementSource.provider)
                    .where(AdvertisementSource.advertisement_id == ad.id)
                    .order_by(AdvertisementSource.provider)
                )
            ).all()
        )
        verified_domains = list(
            (
                await self.session.scalars(
                    select(Domain.registrable_domain)
                    .select_from(advertisement_domains)
                    .join(Domain, Domain.id == advertisement_domains.c.domain_id)
                    .where(
                        advertisement_domains.c.advertisement_id == ad.id,
                        Domain.verification_status == "verified",
                    )
                    .distinct()
                    .order_by(Domain.registrable_domain)
                )
            ).all()
        )
        creative_count = int(
            await self.session.scalar(
                select(func.count(Creative.id)).where(Creative.advertisement_id == ad.id)
            )
            or 0
        )

        # Current group only reported when >= 2 authorized members remain.
        sib_cgm = aliased(CreativeGroupMember)
        sib_ad = aliased(Advertisement)
        sib_policy = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
            ad_model=sib_ad,
        )
        current_group_id = await self.session.scalar(
            select(CreativeGroupMember.group_id).where(
                CreativeGroupMember.advertisement_id == ad.id,
                CreativeGroupMember.algorithm_version == algorithm_version,
                exists().where(
                    sib_cgm.group_id == CreativeGroupMember.group_id,
                    sib_cgm.advertisement_id != ad.id,
                    sib_ad.id == sib_cgm.advertisement_id,
                    sib_policy,
                ),
            )
        )
        return AuthorizedAdBaseline(
            id=ad.id,
            platform=ad.platform,
            library_id=ad.library_id,
            page_id=ad.page_id,
            page_name=page_name,
            title=ad.title,
            status=ad.status,
            start_date=ad.start_date,
            end_date=ad.end_date,
            first_seen_at=_ensure_utc(ad.first_seen_at),
            last_seen_at=_ensure_utc(ad.last_seen_at),
            providers=tuple(providers),
            verified_domains=tuple(verified_domains),
            current_creative_count=creative_count,
            current_creative_group_id=current_group_id,
        )

    async def get_advertisement_observation_anchors(
        self,
        advertisement_id: UUID,
        *,
        active_span_start: date | None,
        active_span_end: date | None,
        permitted_providers: frozenset[str],
    ) -> tuple[datetime | None, datetime | None, tuple[date, ...]]:
        """Fetch earliest/latest confirmed snapshot timestamps and active snapshot dates."""

        if not permitted_providers:
            return None, None, ()

        agg_row = (
            await self.session.execute(
                select(
                    func.min(AdTrackingSnapshot.observed_at).label("earliest_obs"),
                    func.max(AdTrackingSnapshot.last_confirmed_at).label("latest_conf"),
                ).where(
                    AdTrackingSnapshot.advertisement_id == advertisement_id,
                    AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
                )
            )
        ).one()

        active_dates: tuple[date, ...] = ()
        if (
            active_span_start is not None
            and active_span_end is not None
            and active_span_start <= active_span_end
        ):
            dates_rows = (
                await self.session.scalars(
                    select(AdTrackingSnapshot.snapshot_date)
                    .where(
                        AdTrackingSnapshot.advertisement_id == advertisement_id,
                        AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
                        AdTrackingSnapshot.status == "active",
                        AdTrackingSnapshot.snapshot_date >= active_span_start,
                        AdTrackingSnapshot.snapshot_date <= active_span_end,
                    )
                    .distinct()
                    .order_by(AdTrackingSnapshot.snapshot_date.asc())
                )
            ).all()
            active_dates = tuple(dates_rows)

        return (
            _ensure_utc(agg_row.earliest_obs) if agg_row.earliest_obs else None,
            _ensure_utc(agg_row.latest_conf) if agg_row.latest_conf else None,
            active_dates,
        )

    async def fetch_ad_snapshots_in_window(
        self,
        advertisement_id: UUID,
        *,
        window_start: date,
        window_end: date,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        page_size: int = 200,
        cursor_observed_at: datetime | None = None,
        cursor_id: UUID | None = None,
    ) -> tuple[list[AdTimelineSnapshotRow], bool]:
        """Load bounded chronological tracking snapshots for an authorized advertisement."""

        if not permitted_providers:
            return [], False

        stmt = (
            select(AdTrackingSnapshot)
            .where(
                AdTrackingSnapshot.advertisement_id == advertisement_id,
                AdTrackingSnapshot.snapshot_date >= window_start,
                AdTrackingSnapshot.snapshot_date <= window_end,
                AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
            )
            .order_by(AdTrackingSnapshot.observed_at.asc(), AdTrackingSnapshot.id.asc())
            .limit(page_size + 1)
        )
        if cursor_observed_at is not None and cursor_id is not None:
            stmt = stmt.where(
                or_(
                    AdTrackingSnapshot.observed_at > cursor_observed_at,
                    and_(
                        AdTrackingSnapshot.observed_at == cursor_observed_at,
                        AdTrackingSnapshot.id > cursor_id,
                    ),
                )
            )

        raw = list((await self.session.scalars(stmt)).all())
        has_more = len(raw) > page_size
        rows = raw[:page_size]
        if not rows:
            return [], False

        snap_ids = [r.id for r in rows]
        dom_rows = (
            await self.session.execute(
                select(
                    ad_snapshot_domains.c.snapshot_id,
                    Domain.registrable_domain,
                )
                .select_from(
                    ad_snapshot_domains.join(
                        Domain, Domain.id == ad_snapshot_domains.c.domain_id
                    )
                )
                .where(
                    ad_snapshot_domains.c.snapshot_id.in_(snap_ids),
                    Domain.verification_status == "verified",
                )
                .distinct()
                .order_by(
                    ad_snapshot_domains.c.snapshot_id, Domain.registrable_domain
                )
            )
        ).all()
        domains_by_snap: dict[UUID, list[str]] = defaultdict(list)
        for dr in dom_rows:
            domains_by_snap[dr.snapshot_id].append(dr.registrable_domain)

        # Load point-in-time creative group snapshots touched by this ad within window
        # strictly enforcing current SourcePolicyRegistry across group members (>=2 valid).
        group_by_date = await self._load_ad_group_history_by_date(
            advertisement_id,
            window_start=window_start,
            window_end=window_end,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
        )

        items: list[AdTimelineSnapshotRow] = []
        for r in rows:
            obs_utc = _ensure_utc(r.observed_at)
            matched_group = _pick_point_in_time_group(
                group_by_date.get(r.snapshot_date, ()), at_time=obs_utc
            )
            items.append(
                AdTimelineSnapshotRow(
                    snapshot_id=r.id,
                    snapshot_date=r.snapshot_date,
                    observed_at=obs_utc,
                    last_confirmed_at=_ensure_utc(r.last_confirmed_at),
                    confirmation_count=int(r.confirmation_count),
                    source_updated_at=(
                        _ensure_utc(r.source_updated_at)
                        if r.source_updated_at is not None
                        else None
                    ),
                    provider=r.provider,
                    page_id=r.page_id,
                    status=r.status,
                    start_date=r.start_date,
                    end_date=r.end_date,
                    impressions_min=r.impressions_min,
                    impressions_max=r.impressions_max,
                    creative_count=int(r.creative_count),
                    creative_signature=r.creative_signature,
                    observed_scope=r.observed_scope,
                    data_quality=r.data_quality,
                    evidence=r.evidence,
                    verified_domains=tuple(domains_by_snap.get(r.id, [])),
                    creative_group_id=matched_group[0] if matched_group else None,
                    creative_group_key=matched_group[1] if matched_group else None,
                    creative_group_classification=(
                        matched_group[2] if matched_group else None
                    ),
                    creative_group_member_count=(
                        matched_group[3] if matched_group else None
                    ),
                )
            )
        return items, has_more

    async def _load_ad_group_history_by_date(
        self,
        advertisement_id: UUID,
        *,
        window_start: date,
        window_end: date,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> dict[date, list[tuple[datetime, UUID, str, str, int]]]:
        sib_member = aliased(CreativeGroupSnapshotMember)
        sib_ad = aliased(Advertisement)
        sib_policy = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
            ad_model=sib_ad,
        )
        auth_count_sq = (
            select(func.count(sib_member.id))
            .select_from(sib_member)
            .join(sib_ad, sib_ad.id == sib_member.advertisement_id)
            .where(
                sib_member.snapshot_id == CreativeGroupSnapshotRecord.id,
                sib_policy,
            )
            .correlate(CreativeGroupSnapshotRecord)
            .scalar_subquery()
        )
        stmt = (
            select(
                CreativeGroupSnapshotRecord.snapshot_date,
                CreativeGroupSnapshotRecord.observed_at,
                CreativeGroupSnapshotRecord.last_confirmed_at,
                CreativeGroupSnapshotRecord.observed_group_id,
                CreativeGroupSnapshotRecord.group_key,
                CreativeGroupSnapshotRecord.classification,
                auth_count_sq.label("authorized_member_count"),
            )
            .select_from(CreativeGroupSnapshotMember)
            .join(
                CreativeGroupSnapshotRecord,
                CreativeGroupSnapshotRecord.id
                == CreativeGroupSnapshotMember.snapshot_id,
            )
            .where(
                CreativeGroupSnapshotMember.advertisement_id == advertisement_id,
                CreativeGroupSnapshotRecord.snapshot_date >= window_start,
                CreativeGroupSnapshotRecord.snapshot_date <= window_end,
            )
            .order_by(
                CreativeGroupSnapshotRecord.snapshot_date.asc(),
                CreativeGroupSnapshotRecord.observed_at.asc(),
            )
        )
        out: dict[date, list[tuple[datetime, UUID, str, str, int]]] = defaultdict(list)
        for row in (await self.session.execute(stmt)).all():
            member_count = int(row.authorized_member_count or 0)
            if member_count < 2:
                continue
            out[row.snapshot_date].append(
                (
                    _ensure_utc(row.observed_at),
                    row.observed_group_id,
                    row.group_key,
                    row.classification,
                    member_count,
                )
            )
        return out

    # ------------------------------------------------------------------ #
    # Shared Ad-Scoped Daily & Window Metrics (Global / Fanpage / Domain)
    # ------------------------------------------------------------------ #

    async def fetch_ad_scoped_history(
        self,
        *,
        start_date: date,
        end_date: date,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        platform: str | None = None,
        country_code: str | None = None,
        page_identity: tuple[str, str] | None = None,
        verified_domain: tuple[str, tuple[str, ...]] | None = None,
    ) -> tuple[list[DailyGrowthMetricRow], WindowGrowthSummaryRow]:
        """Compute bounded point-in-time daily timeline and deduplicated window summary."""

        if not permitted_providers:
            return [], _empty_window_summary()

        extra_preds = _build_scope_predicates(
            platform=platform,
            country_code=country_code,
            page_identity=page_identity,
            verified_domain=verified_domain,
        )
        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        base_where = [
            AdTrackingSnapshot.snapshot_date >= start_date,
            AdTrackingSnapshot.snapshot_date <= end_date,
            AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
            policy_pred,
            *extra_preds,
        ]

        # 1. Per-(snapshot_date, advertisement_id) latest verified state on that day.
        per_ad_day_cte = (
            select(
                AdTrackingSnapshot.snapshot_date.label("snapshot_date"),
                AdTrackingSnapshot.advertisement_id.label("ad_id"),
                AdTrackingSnapshot.id.label("snapshot_id"),
                AdTrackingSnapshot.platform.label("platform"),
                AdTrackingSnapshot.page_id.label("page_id"),
                AdTrackingSnapshot.status.label("status"),
                AdTrackingSnapshot.start_date.label("start_date"),
                AdTrackingSnapshot.observed_at.label("observed_at"),
                AdTrackingSnapshot.last_confirmed_at.label("last_confirmed_at"),
            )
            .select_from(AdTrackingSnapshot)
            .join(Advertisement, Advertisement.id == AdTrackingSnapshot.advertisement_id)
            .where(*base_where)
            .ext(
                distinct_on(
                    AdTrackingSnapshot.snapshot_date,
                    AdTrackingSnapshot.advertisement_id,
                )
            )
            .order_by(
                AdTrackingSnapshot.snapshot_date.asc(),
                AdTrackingSnapshot.advertisement_id.asc(),
                AdTrackingSnapshot.observed_at.desc(),
                AdTrackingSnapshot.last_confirmed_at.desc(),
                AdTrackingSnapshot.id.desc(),
            )
            .cte("per_ad_day")
        )

        prev_day_snap = aliased(AdTrackingSnapshot)
        no_earlier_on_day = ~exists().where(
            prev_day_snap.advertisement_id == per_ad_day_cte.c.ad_id,
            prev_day_snap.snapshot_date < per_ad_day_cte.c.snapshot_date,
            prev_day_snap.provider.in_(sorted(permitted_providers)),
        ).correlate(per_ad_day_cte)

        # Daily ad counts directly from PostgreSQL (<= window_days rows returned).
        daily_base_rows = (
            await self.session.execute(
                select(
                    per_ad_day_cte.c.snapshot_date,
                    func.count().label("observed_ads"),
                    func.count()
                    .filter(per_ad_day_cte.c.status == "active")
                    .label("active_ads"),
                    func.count()
                    .filter(per_ad_day_cte.c.status.in_(("inactive", "paused")))
                    .label("stopped_ads"),
                    func.count()
                    .filter(per_ad_day_cte.c.status == "unknown")
                    .label("unknown_status_ads"),
                    func.count()
                    .filter(
                        and_(
                            per_ad_day_cte.c.start_date.is_not(None),
                            per_ad_day_cte.c.start_date == per_ad_day_cte.c.snapshot_date,
                        )
                    )
                    .label("newly_launched_ads"),
                    func.count()
                    .filter(no_earlier_on_day)
                    .label("newly_discovered_ads"),
                    func.count(
                        distinct(
                            case(
                                (
                                    per_ad_day_cte.c.page_id.is_not(None),
                                    per_ad_day_cte.c.platform
                                    + ":"
                                    + per_ad_day_cte.c.page_id,
                                ),
                                else_=None,
                            )
                        )
                    ).label("distinct_fanpages"),
                    func.min(per_ad_day_cte.c.observed_at).label("min_observed_at"),
                    func.max(per_ad_day_cte.c.last_confirmed_at).label("max_confirmed_at"),
                )
                .select_from(per_ad_day_cte)
                .group_by(per_ad_day_cte.c.snapshot_date)
                .order_by(per_ad_day_cte.c.snapshot_date.asc())
            )
        ).all()

        if not daily_base_rows:
            return [], _empty_window_summary()

        # 2. Deduplicated window-wide ad counts (never double-count multi-day active ads!).
        per_ad_win_cte = (
            select(
                AdTrackingSnapshot.advertisement_id.label("ad_id"),
                AdTrackingSnapshot.id.label("snapshot_id"),
                AdTrackingSnapshot.platform.label("platform"),
                AdTrackingSnapshot.page_id.label("page_id"),
                AdTrackingSnapshot.status.label("status"),
                AdTrackingSnapshot.start_date.label("start_date"),
                AdTrackingSnapshot.observed_at.label("observed_at"),
                AdTrackingSnapshot.last_confirmed_at.label("last_confirmed_at"),
            )
            .select_from(AdTrackingSnapshot)
            .join(Advertisement, Advertisement.id == AdTrackingSnapshot.advertisement_id)
            .where(*base_where)
            .ext(distinct_on(AdTrackingSnapshot.advertisement_id))
            .order_by(
                AdTrackingSnapshot.advertisement_id.asc(),
                AdTrackingSnapshot.observed_at.desc(),
                AdTrackingSnapshot.last_confirmed_at.desc(),
                AdTrackingSnapshot.id.desc(),
            )
            .cte("per_ad_window")
        )

        prev_win_snap = aliased(AdTrackingSnapshot)
        no_earlier_before_window = ~exists().where(
            prev_win_snap.advertisement_id == per_ad_win_cte.c.ad_id,
            prev_win_snap.snapshot_date < start_date,
            prev_win_snap.provider.in_(sorted(permitted_providers)),
        ).correlate(per_ad_win_cte)

        win_row = (
            await self.session.execute(
                select(
                    func.count().label("observed_ads"),
                    func.count()
                    .filter(per_ad_win_cte.c.status == "active")
                    .label("active_ads"),
                    func.count()
                    .filter(per_ad_win_cte.c.status.in_(("inactive", "paused")))
                    .label("stopped_ads"),
                    func.count()
                    .filter(per_ad_win_cte.c.status == "unknown")
                    .label("unknown_status_ads"),
                    func.count()
                    .filter(
                        and_(
                            per_ad_win_cte.c.start_date.is_not(None),
                            per_ad_win_cte.c.start_date >= start_date,
                            per_ad_win_cte.c.start_date <= end_date,
                        )
                    )
                    .label("newly_launched_ads"),
                    func.count()
                    .filter(no_earlier_before_window)
                    .label("newly_discovered_ads"),
                    func.count()
                    .filter(per_ad_win_cte.c.start_date.is_not(None))
                    .label("ads_with_start_date_count"),
                    func.count(
                        distinct(
                            case(
                                (
                                    per_ad_win_cte.c.page_id.is_not(None),
                                    per_ad_win_cte.c.platform
                                    + ":"
                                    + per_ad_win_cte.c.page_id,
                                ),
                                else_=None,
                            )
                        )
                    ).label("distinct_fanpages"),
                    func.min(per_ad_win_cte.c.observed_at).label("min_observed_at"),
                    func.max(per_ad_win_cte.c.last_confirmed_at).label("max_confirmed_at"),
                )
                .select_from(per_ad_win_cte)
            )
        ).one()

        # 3. Point-in-time Creative Groups & Duplicates observed on scoped ads by day/window.
        group_daily, group_window = await self._load_scoped_group_metrics(
            base_where=base_where,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
        )

        # 4. Domain & Fanpage-related metrics by day and window.
        rel_daily, rel_window = await self._load_scoped_relation_counts(
            base_where=base_where,
            start_date=start_date,
            end_date=end_date,
            page_identity=page_identity,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
        )

        timeline: list[DailyGrowthMetricRow] = []
        for r in daily_base_rows:
            d = r.snapshot_date
            gd = group_daily.get(d, (0, 0, 0))
            rd = rel_daily.get(d, (0, 0))
            timeline.append(
                DailyGrowthMetricRow(
                    snapshot_date=d,
                    observed_ads=int(r.observed_ads),
                    active_ads=int(r.active_ads),
                    stopped_ads=int(r.stopped_ads),
                    unknown_status_ads=int(r.unknown_status_ads),
                    newly_launched_ads=int(r.newly_launched_ads),
                    newly_discovered_ads=int(r.newly_discovered_ads),
                    creative_groups=gd[0],
                    exact_duplicate_ads=gd[1],
                    near_duplicate_ads=gd[2],
                    fanpage_related_ads=rd[0],
                    domain_related_ads=rd[1],
                    distinct_fanpages=int(r.distinct_fanpages),
                    min_observed_at=_ensure_utc(r.min_observed_at),
                    max_confirmed_at=_ensure_utc(r.max_confirmed_at),
                )
            )

        summary = WindowGrowthSummaryRow(
            observed_ads=int(win_row.observed_ads or 0),
            active_ads=int(win_row.active_ads or 0),
            stopped_ads=int(win_row.stopped_ads or 0),
            unknown_status_ads=int(win_row.unknown_status_ads or 0),
            newly_launched_ads=int(win_row.newly_launched_ads or 0),
            newly_discovered_ads=int(win_row.newly_discovered_ads or 0),
            creative_groups=group_window[0],
            exact_duplicate_ads=group_window[1],
            near_duplicate_ads=group_window[2],
            fanpage_related_ads=rel_window[0],
            domain_related_ads=rel_window[1],
            ads_with_start_date_count=int(win_row.ads_with_start_date_count or 0),
            distinct_fanpages=int(win_row.distinct_fanpages or 0),
            observed_snapshot_days=len(timeline),
            min_observed_at=(
                _ensure_utc(win_row.min_observed_at)
                if win_row.min_observed_at
                else None
            ),
            max_confirmed_at=(
                _ensure_utc(win_row.max_confirmed_at)
                if win_row.max_confirmed_at
                else None
            ),
        )
        return timeline, summary

    async def _load_scoped_group_metrics(
        self,
        *,
        base_where: Sequence[Any],
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> tuple[dict[date, tuple[int, int, int]], tuple[int, int, int]]:
        """Load point-in-time creative group / exact / near duplicate counts safely."""

        scoped_ads_cte = (
            select(
                AdTrackingSnapshot.snapshot_date.label("snapshot_date"),
                AdTrackingSnapshot.advertisement_id.label("ad_id"),
            )
            .select_from(AdTrackingSnapshot)
            .join(Advertisement, Advertisement.id == AdTrackingSnapshot.advertisement_id)
            .where(*base_where)
            .distinct()
            .cte("scoped_day_ads")
        )

        sib_member = aliased(CreativeGroupSnapshotMember)
        sib_ad = aliased(Advertisement)
        sib_policy = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
            ad_model=sib_ad,
        )
        auth_sib_exists = exists().where(
            sib_member.snapshot_id == CreativeGroupSnapshotRecord.id,
            sib_member.advertisement_id != CreativeGroupSnapshotMember.advertisement_id,
            sib_ad.id == sib_member.advertisement_id,
            sib_policy,
        )

        # Pick latest snapshot on each snapshot_date for each group touched by scoped ads.
        rows = (
            await self.session.execute(
                select(
                    scoped_ads_cte.c.snapshot_date,
                    CreativeGroupSnapshotRecord.observed_group_id,
                    CreativeGroupSnapshotRecord.classification.label("group_cls"),
                    CreativeGroupSnapshotMember.advertisement_id,
                    CreativeGroupSnapshotMember.classification.label("member_cls"),
                    CreativeGroupSnapshotRecord.observed_at,
                )
                .select_from(scoped_ads_cte)
                .join(
                    CreativeGroupSnapshotMember,
                    CreativeGroupSnapshotMember.advertisement_id == scoped_ads_cte.c.ad_id,
                )
                .join(
                    CreativeGroupSnapshotRecord,
                    and_(
                        CreativeGroupSnapshotRecord.id
                        == CreativeGroupSnapshotMember.snapshot_id,
                        CreativeGroupSnapshotRecord.snapshot_date
                        == scoped_ads_cte.c.snapshot_date,
                    ),
                )
                .where(auth_sib_exists)
                .order_by(
                    scoped_ads_cte.c.snapshot_date.asc(),
                    CreativeGroupSnapshotRecord.observed_at.desc(),
                )
            )
        ).all()

        # Keep latest cluster state observed per (date, advertisement_id) so merges/splits
        # on the same day never double-count the same ad into two classifications.
        per_day_ad_latest: dict[tuple[date, UUID], tuple[UUID, str]] = {}
        for r in rows:
            key = (r.snapshot_date, r.advertisement_id)
            if key not in per_day_ad_latest:
                per_day_ad_latest[key] = (r.observed_group_id, r.member_cls)

        daily_groups: dict[date, set[UUID]] = defaultdict(set)
        daily_exact: dict[date, set[UUID]] = defaultdict(set)
        daily_near: dict[date, set[UUID]] = defaultdict(set)
        win_latest_ad: dict[UUID, tuple[date, UUID, str]] = {}

        for (d, ad_id), (gid, cls_name) in per_day_ad_latest.items():
            daily_groups[d].add(gid)
            if cls_name == "EXACT_CREATIVE":
                daily_exact[d].add(ad_id)
            elif cls_name == "NEAR_DUPLICATE_CREATIVE":
                daily_near[d].add(ad_id)
            prev = win_latest_ad.get(ad_id)
            if prev is None or d >= prev[0]:
                win_latest_ad[ad_id] = (d, gid, cls_name)

        daily_out = {
            d: (len(gids), len(daily_exact[d]), len(daily_near[d]))
            for d, gids in daily_groups.items()
        }
        win_groups = {item[1] for item in win_latest_ad.values()}
        win_exact = sum(
            1 for item in win_latest_ad.values() if item[2] == "EXACT_CREATIVE"
        )
        win_near = sum(
            1 for item in win_latest_ad.values() if item[2] == "NEAR_DUPLICATE_CREATIVE"
        )
        return daily_out, (len(win_groups), win_exact, win_near)

    async def _load_scoped_relation_counts(
        self,
        *,
        base_where: Sequence[Any],
        start_date: date,
        end_date: date,
        page_identity: tuple[str, str] | None,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> tuple[dict[date, tuple[int, int]], tuple[int, int]]:
        """Count verified domain-linked and fanpage-related authorized ads."""

        snap_rows = (
            await self.session.execute(
                select(
                    AdTrackingSnapshot.snapshot_date,
                    AdTrackingSnapshot.advertisement_id,
                    AdTrackingSnapshot.platform,
                    AdTrackingSnapshot.page_id,
                    Domain.registrable_domain,
                )
                .select_from(AdTrackingSnapshot)
                .join(
                    Advertisement, Advertisement.id == AdTrackingSnapshot.advertisement_id
                )
                .outerjoin(
                    ad_snapshot_domains,
                    ad_snapshot_domains.c.snapshot_id == AdTrackingSnapshot.id,
                )
                .outerjoin(
                    Domain,
                    and_(
                        Domain.id == ad_snapshot_domains.c.domain_id,
                        Domain.verification_status == "verified",
                    ),
                )
                .where(*base_where)
            )
        ).all()

        if not snap_rows:
            return {}, (0, 0)

        day_ads_with_fp: dict[date, set[UUID]] = defaultdict(set)
        day_ads_with_dom: dict[date, set[UUID]] = defaultdict(set)
        all_ads_with_fp: set[UUID] = set()
        all_ads_with_dom: set[UUID] = set()
        all_domains: set[str] = set()
        scoped_ad_ids: set[UUID] = set()

        for r in snap_rows:
            scoped_ad_ids.add(r.advertisement_id)
            if r.page_id is not None:
                day_ads_with_fp[r.snapshot_date].add(r.advertisement_id)
                all_ads_with_fp.add(r.advertisement_id)
            if r.registrable_domain is not None:
                day_ads_with_dom[r.snapshot_date].add(r.advertisement_id)
                all_ads_with_dom.add(r.advertisement_id)
                all_domains.add(r.registrable_domain)

        # For Fanpage history, fanpage_related_ads means cross-fanpage authorized ads
        # sharing verified domains or creative groups within [start_date, end_date].
        if page_identity is not None:
            plat, pid = page_identity
            ext_ad = aliased(Advertisement)
            ext_policy = advertisement_source_policy_predicate(
                permitted_providers=permitted_providers,
                evaluated_at=evaluated_at,
                provider_allowed_countries=provider_allowed_countries,
                ad_model=ext_ad,
            )
            ext_by_day: dict[date, set[UUID]] = defaultdict(set)
            ext_all: set[UUID] = set()

            if all_domains:
                ext_dom_rows = (
                    await self.session.execute(
                        select(
                            AdTrackingSnapshot.snapshot_date,
                            AdTrackingSnapshot.advertisement_id,
                        )
                        .select_from(AdTrackingSnapshot)
                        .join(ext_ad, ext_ad.id == AdTrackingSnapshot.advertisement_id)
                        .join(
                            ad_snapshot_domains,
                            ad_snapshot_domains.c.snapshot_id == AdTrackingSnapshot.id,
                        )
                        .join(Domain, Domain.id == ad_snapshot_domains.c.domain_id)
                        .where(
                            AdTrackingSnapshot.snapshot_date >= start_date,
                            AdTrackingSnapshot.snapshot_date <= end_date,
                            AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
                            Domain.verification_status == "verified",
                            Domain.registrable_domain.in_(sorted(all_domains)),
                            or_(
                                ext_ad.platform != plat,
                                ext_ad.page_id.is_(None),
                                ext_ad.page_id != pid,
                            ),
                            ext_policy,
                        )
                        .distinct()
                    )
                ).all()
                for er in ext_dom_rows:
                    ext_by_day[er.snapshot_date].add(er.advertisement_id)
                    ext_all.add(er.advertisement_id)

            if scoped_ad_ids:
                self_m = aliased(CreativeGroupSnapshotMember)
                ext_m = aliased(CreativeGroupSnapshotMember)
                ext_grp_rows = (
                    await self.session.execute(
                        select(
                            CreativeGroupSnapshotRecord.snapshot_date,
                            ext_m.advertisement_id,
                        )
                        .select_from(self_m)
                        .join(
                            CreativeGroupSnapshotRecord,
                            CreativeGroupSnapshotRecord.id == self_m.snapshot_id,
                        )
                        .join(
                            ext_m,
                            and_(
                                ext_m.snapshot_id == self_m.snapshot_id,
                                ext_m.advertisement_id != self_m.advertisement_id,
                            ),
                        )
                        .join(ext_ad, ext_ad.id == ext_m.advertisement_id)
                        .where(
                            self_m.advertisement_id.in_(sorted(scoped_ad_ids)),
                            CreativeGroupSnapshotRecord.snapshot_date >= start_date,
                            CreativeGroupSnapshotRecord.snapshot_date <= end_date,
                            or_(
                                ext_ad.platform != plat,
                                ext_ad.page_id.is_(None),
                                ext_ad.page_id != pid,
                            ),
                            ext_policy,
                        )
                        .distinct()
                    )
                ).all()
                for gr in ext_grp_rows:
                    ext_by_day[gr.snapshot_date].add(gr.advertisement_id)
                    ext_all.add(gr.advertisement_id)

            all_dates = {r.snapshot_date for r in snap_rows}
            daily_out = {
                d: (len(ext_by_day[d]), len(day_ads_with_dom[d])) for d in all_dates
            }
            return daily_out, (len(ext_all), len(all_ads_with_dom))

        all_dates = {r.snapshot_date for r in snap_rows}
        daily_out = {
            d: (len(day_ads_with_fp[d]), len(day_ads_with_dom[d])) for d in all_dates
        }
        return daily_out, (len(all_ads_with_fp), len(all_ads_with_dom))

    # ------------------------------------------------------------------ #
    # Creative Group History & Fanpage / Verified Domain Metadata
    # ------------------------------------------------------------------ #

    async def fetch_creative_group_history(
        self,
        *,
        group_id: UUID | None = None,
        group_key: str | None = None,
        start_date: date,
        end_date: date,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> tuple[
        CreativeGroupTargetMeta | None,
        list[DailyGrowthMetricRow],
        WindowGrowthSummaryRow,
    ]:
        """Load immutable point-in-time creative group snapshots filtered by source policy."""

        if not permitted_providers or (group_id is None and group_key is None):
            return None, [], _empty_window_summary()

        target_meta = await self._resolve_authorized_group_meta(
            group_id=group_id,
            group_key=group_key,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
        )
        if target_meta is None:
            return None, [], _empty_window_summary()

        snap_filter = (
            CreativeGroupSnapshotRecord.observed_group_id == group_id
            if group_id is not None
            else CreativeGroupSnapshotRecord.group_key == group_key
        )
        snaps = (
            await self.session.scalars(
                select(CreativeGroupSnapshotRecord)
                .where(
                    snap_filter,
                    CreativeGroupSnapshotRecord.snapshot_date >= start_date,
                    CreativeGroupSnapshotRecord.snapshot_date <= end_date,
                )
                .order_by(
                    CreativeGroupSnapshotRecord.snapshot_date.asc(),
                    CreativeGroupSnapshotRecord.observed_at.desc(),
                )
            )
        ).all()

        # Keep latest snapshot per day for that cluster.
        latest_snap_by_day: dict[date, CreativeGroupSnapshotRecord] = {}
        for snap in snaps:
            if snap.snapshot_date not in latest_snap_by_day:
                latest_snap_by_day[snap.snapshot_date] = snap

        if not latest_snap_by_day:
            return target_meta, [], _empty_window_summary()

        snap_ids = [s.id for s in latest_snap_by_day.values()]
        ad_policy = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        member_rows = (
            await self.session.execute(
                select(
                    CreativeGroupSnapshotMember,
                    Advertisement.start_date,
                    Advertisement.first_seen_at,
                )
                .join(
                    Advertisement,
                    Advertisement.id == CreativeGroupSnapshotMember.advertisement_id,
                )
                .where(
                    CreativeGroupSnapshotMember.snapshot_id.in_(snap_ids),
                    ad_policy,
                )
            )
        ).all()
        members_by_snap: dict[UUID, list[tuple[Any, date | None, datetime]]] = defaultdict(
            list
        )
        all_ad_ids: set[UUID] = set()
        for mem, s_date, f_seen in member_rows:
            members_by_snap[mem.snapshot_id].append((mem, s_date, f_seen))
            all_ad_ids.add(mem.advertisement_id)

        earliest_by_ad: dict[UUID, date] = {}
        domain_ads_by_day: dict[date, set[UUID]] = defaultdict(set)
        if all_ad_ids:
            earl_rows = (
                await self.session.execute(
                    select(
                        AdTrackingSnapshot.advertisement_id,
                        func.min(AdTrackingSnapshot.snapshot_date),
                    )
                    .where(
                        AdTrackingSnapshot.advertisement_id.in_(sorted(all_ad_ids)),
                        AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
                    )
                    .group_by(AdTrackingSnapshot.advertisement_id)
                )
            ).all()
            earliest_by_ad = {r[0]: r[1] for r in earl_rows}

            dom_day_rows = (
                await self.session.execute(
                    select(
                        AdTrackingSnapshot.snapshot_date,
                        AdTrackingSnapshot.advertisement_id,
                    )
                    .select_from(AdTrackingSnapshot)
                    .join(
                        ad_snapshot_domains,
                        ad_snapshot_domains.c.snapshot_id == AdTrackingSnapshot.id,
                    )
                    .join(Domain, Domain.id == ad_snapshot_domains.c.domain_id)
                    .where(
                        AdTrackingSnapshot.advertisement_id.in_(sorted(all_ad_ids)),
                        AdTrackingSnapshot.snapshot_date >= start_date,
                        AdTrackingSnapshot.snapshot_date <= end_date,
                        Domain.verification_status == "verified",
                    )
                    .distinct()
                )
            ).all()
            for dr in dom_day_rows:
                domain_ads_by_day[dr.snapshot_date].add(dr.advertisement_id)

        timeline: list[DailyGrowthMetricRow] = []
        win_ads: dict[UUID, tuple[Any, date | None, datetime]] = {}
        win_dom_ads: set[UUID] = set()
        win_group_count = 0

        for d in sorted(latest_snap_by_day):
            snap = latest_snap_by_day[d]
            valid_members = members_by_snap.get(snap.id, [])
            # Fail-closed: never disclose single remaining member if sibling was revoked.
            if len(valid_members) < 2:
                continue
            win_group_count = 1
            active = sum(1 for m, _, _ in valid_members if m.ad_status == "active")
            stopped = sum(
                1 for m, _, _ in valid_members if m.ad_status in {"inactive", "paused"}
            )
            unknown = sum(1 for m, _, _ in valid_members if m.ad_status == "unknown")
            launched = sum(
                1 for _, sd, _ in valid_members if sd is not None and sd == d
            )
            discovered = sum(
                1
                for m, _, fs in valid_members
                if earliest_by_ad.get(
                    m.advertisement_id, _ensure_utc(fs).date()
                )
                == d
            )
            exact_cnt = sum(
                1 for m, _, _ in valid_members if m.classification == "EXACT_CREATIVE"
            )
            near_cnt = sum(
                1
                for m, _, _ in valid_members
                if m.classification == "NEAR_DUPLICATE_CREATIVE"
            )
            fp_set = {
                (m.platform, m.page_id) for m, _, _ in valid_members if m.page_id is not None
            }
            fp_rel = sum(1 for m, _, _ in valid_members if m.page_id is not None)
            dom_rel = sum(
                1
                for m, _, _ in valid_members
                if m.advertisement_id in domain_ads_by_day.get(d, set())
            )
            win_dom_ads.update(domain_ads_by_day.get(d, set()))
            for entry in valid_members:
                win_ads[entry[0].advertisement_id] = entry

            timeline.append(
                DailyGrowthMetricRow(
                    snapshot_date=d,
                    observed_ads=len(valid_members),
                    active_ads=active,
                    stopped_ads=stopped,
                    unknown_status_ads=unknown,
                    newly_launched_ads=launched,
                    newly_discovered_ads=discovered,
                    creative_groups=1,
                    exact_duplicate_ads=exact_cnt,
                    near_duplicate_ads=near_cnt,
                    fanpage_related_ads=fp_rel,
                    domain_related_ads=dom_rel,
                    distinct_fanpages=len(fp_set),
                    min_observed_at=_ensure_utc(snap.observed_at),
                    max_confirmed_at=_ensure_utc(snap.last_confirmed_at),
                )
            )

        if not timeline:
            return target_meta, [], _empty_window_summary()

        win_entries = list(win_ads.values())
        summary = WindowGrowthSummaryRow(
            observed_ads=len(win_entries),
            active_ads=sum(1 for m, _, _ in win_entries if m.ad_status == "active"),
            stopped_ads=sum(
                1 for m, _, _ in win_entries if m.ad_status in {"inactive", "paused"}
            ),
            unknown_status_ads=sum(
                1 for m, _, _ in win_entries if m.ad_status == "unknown"
            ),
            newly_launched_ads=sum(
                1
                for _, sd, _ in win_entries
                if sd is not None and start_date <= sd <= end_date
            ),
            newly_discovered_ads=sum(
                1
                for m, _, fs in win_entries
                if start_date
                <= earliest_by_ad.get(m.advertisement_id, _ensure_utc(fs).date())
                <= end_date
            ),
            creative_groups=win_group_count,
            exact_duplicate_ads=sum(
                1 for m, _, _ in win_entries if m.classification == "EXACT_CREATIVE"
            ),
            near_duplicate_ads=sum(
                1
                for m, _, _ in win_entries
                if m.classification == "NEAR_DUPLICATE_CREATIVE"
            ),
            fanpage_related_ads=sum(
                1 for m, _, _ in win_entries if m.page_id is not None
            ),
            domain_related_ads=len(win_dom_ads),
            ads_with_start_date_count=sum(
                1 for _, sd, _ in win_entries if sd is not None
            ),
            distinct_fanpages=len(
                {(m.platform, m.page_id) for m, _, _ in win_entries if m.page_id is not None}
            ),
            observed_snapshot_days=len(timeline),
            min_observed_at=min(item.min_observed_at for item in timeline),
            max_confirmed_at=max(item.max_confirmed_at for item in timeline),
        )
        return target_meta, timeline, summary

    async def _resolve_authorized_group_meta(
        self,
        *,
        group_id: UUID | None,
        group_key: str | None,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> CreativeGroupTargetMeta | None:
        ad_policy = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )

        # Check live CreativeGroup first, then historical snapshots (survives splits!).
        cg_filter = (
            CreativeGroup.id == group_id
            if group_id is not None
            else CreativeGroup.group_key == group_key
        )
        live_cg = await self.session.scalar(select(CreativeGroup).where(cg_filter))
        if live_cg is not None:
            auth_members = await self.session.scalar(
                select(func.count(CreativeGroupMember.id))
                .select_from(CreativeGroupMember)
                .join(
                    Advertisement,
                    Advertisement.id == CreativeGroupMember.advertisement_id,
                )
                .where(CreativeGroupMember.group_id == live_cg.id, ad_policy)
            )
            if auth_members and int(auth_members) >= 2:
                return CreativeGroupTargetMeta(
                    group_id=live_cg.id,
                    group_key=live_cg.group_key,
                    classification=live_cg.classification,
                    media_type=live_cg.media_type,
                    algorithm_version=live_cg.algorithm_version,
                )

        hist_filter = (
            CreativeGroupSnapshotRecord.observed_group_id == group_id
            if group_id is not None
            else CreativeGroupSnapshotRecord.group_key == group_key
        )
        hist_snaps = (
            await self.session.scalars(
                select(CreativeGroupSnapshotRecord)
                .where(hist_filter)
                .order_by(CreativeGroupSnapshotRecord.observed_at.desc())
                .limit(20)
            )
        ).all()
        for snap in hist_snaps:
            auth_hist_members = await self.session.scalar(
                select(func.count(CreativeGroupSnapshotMember.id))
                .select_from(CreativeGroupSnapshotMember)
                .join(
                    Advertisement,
                    Advertisement.id == CreativeGroupSnapshotMember.advertisement_id,
                )
                .where(CreativeGroupSnapshotMember.snapshot_id == snap.id, ad_policy)
            )
            if auth_hist_members and int(auth_hist_members) >= 2:
                return CreativeGroupTargetMeta(
                    group_id=snap.observed_group_id,
                    group_key=snap.group_key,
                    classification=snap.classification,
                    media_type=snap.media_type,
                    algorithm_version=snap.algorithm_version,
                )
        return None

    async def fetch_fanpage_metadata_snapshots(
        self,
        *,
        platform: str,
        page_id: str,
        start_date: date,
        end_date: date,
        permitted_providers: frozenset[str],
    ) -> list[FanpageMetadataSnapshotRow]:
        if not permitted_providers:
            return []

        rows = (
            await self.session.scalars(
                select(FanpageTrackingSnapshot)
                .where(
                    FanpageTrackingSnapshot.platform == platform,
                    FanpageTrackingSnapshot.page_id == page_id,
                    FanpageTrackingSnapshot.snapshot_date >= start_date,
                    FanpageTrackingSnapshot.snapshot_date <= end_date,
                    FanpageTrackingSnapshot.provider.in_(sorted(permitted_providers)),
                )
                .order_by(
                    FanpageTrackingSnapshot.snapshot_date.asc(),
                    FanpageTrackingSnapshot.observed_at.asc(),
                )
                .limit(500)
            )
        ).all()
        return [
            FanpageMetadataSnapshotRow(
                snapshot_date=r.snapshot_date,
                observed_at=_ensure_utc(r.observed_at),
                last_confirmed_at=_ensure_utc(r.last_confirmed_at),
                provider=r.provider,
                page_name=r.page_name,
                followers=r.followers,
                likes=r.likes,
            )
            for r in rows
        ]

    async def get_authorized_verified_domain_meta(
        self,
        *,
        registrable_domain: str,
        exact_hostnames: Sequence[str] = (),
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> VerifiedDomainMeta | None:
        """Confirm verified product domain exists and has authorized current or historical ads."""

        if not permitted_providers:
            return None

        ad_policy = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        host_pred = (
            Domain.hostname.in_(sorted({h.casefold() for h in exact_hostnames}))
            if exact_hostnames
            else None
        )

        # Check current verified ad links first, or historical authorized domain snapshot links.
        current_predicates: list[Any] = [
            Domain.verification_status == "verified",
            Domain.registrable_domain == registrable_domain.casefold(),
            ad_policy,
        ]
        if host_pred is not None:
            current_predicates.append(host_pred)

        hosts = list(
            (
                await self.session.scalars(
                    select(Domain.hostname)
                    .select_from(Domain)
                    .join(
                        advertisement_domains,
                        advertisement_domains.c.domain_id == Domain.id,
                    )
                    .join(
                        Advertisement,
                        Advertisement.id == advertisement_domains.c.advertisement_id,
                    )
                    .where(*current_predicates)
                    .distinct()
                    .order_by(Domain.hostname)
                )
            ).all()
        )
        if hosts:
            return VerifiedDomainMeta(
                registrable_domain=registrable_domain.casefold(),
                verified_hostnames=tuple(hosts),
            )

        hist_predicates: list[Any] = [
            Domain.verification_status == "verified",
            Domain.registrable_domain == registrable_domain.casefold(),
            AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
            ad_policy,
        ]
        if host_pred is not None:
            hist_predicates.append(host_pred)
        hist_hosts = list(
            (
                await self.session.scalars(
                    select(Domain.hostname)
                    .select_from(Domain)
                    .join(
                        ad_snapshot_domains,
                        ad_snapshot_domains.c.domain_id == Domain.id,
                    )
                    .join(
                        AdTrackingSnapshot,
                        AdTrackingSnapshot.id == ad_snapshot_domains.c.snapshot_id,
                    )
                    .join(
                        Advertisement,
                        Advertisement.id == AdTrackingSnapshot.advertisement_id,
                    )
                    .where(*hist_predicates)
                    .distinct()
                    .order_by(Domain.hostname)
                )
            ).all()
        )
        if not hist_hosts:
            return None
        return VerifiedDomainMeta(
            registrable_domain=registrable_domain.casefold(),
            verified_hostnames=tuple(hist_hosts),
        )


def _build_scope_predicates(
    *,
    platform: str | None,
    country_code: str | None,
    page_identity: tuple[str, str] | None,
    verified_domain: tuple[str, tuple[str, ...]] | None,
) -> list[Any]:
    preds: list[Any] = []
    if platform is not None:
        preds.append(AdTrackingSnapshot.platform == platform.strip().casefold())
    if country_code is not None and country_code != "ALL":
        preds.append(Advertisement.country_code == country_code.upper())
    if page_identity is not None:
        plat, pid = page_identity
        preds.append(AdTrackingSnapshot.platform == plat)
        preds.append(AdTrackingSnapshot.page_id == pid)
    if verified_domain is not None:
        reg_dom, exact_hosts = verified_domain
        dom_alias = aliased(Domain)
        asd_alias = aliased(ad_snapshot_domains)
        dom_clauses: list[Any] = [
            dom_alias.verification_status == "verified",
            dom_alias.registrable_domain == reg_dom.casefold(),
        ]
        if exact_hosts:
            dom_clauses.append(dom_alias.hostname.in_(sorted(exact_hosts)))
        preds.append(
            exists()
            .where(
                asd_alias.c.snapshot_id == AdTrackingSnapshot.id,
                dom_alias.id == asd_alias.c.domain_id,
                *dom_clauses,
            )
            .correlate(AdTrackingSnapshot)
        )
    return preds


def _pick_point_in_time_group(
    entries: Sequence[tuple[datetime, UUID, str, str, int]],
    *,
    at_time: datetime,
) -> tuple[UUID, str, str, int] | None:
    if not entries:
        return None
    before_or_equal = [e for e in entries if e[0] <= at_time]
    chosen = before_or_equal[-1] if before_or_equal else entries[0]
    return chosen[1], chosen[2], chosen[3], chosen[4]


def _empty_window_summary() -> WindowGrowthSummaryRow:
    return WindowGrowthSummaryRow(
        observed_ads=0,
        active_ads=0,
        stopped_ads=0,
        unknown_status_ads=0,
        newly_launched_ads=0,
        newly_discovered_ads=0,
        creative_groups=0,
        exact_duplicate_ads=0,
        near_duplicate_ads=0,
        fanpage_related_ads=0,
        domain_related_ads=0,
        ads_with_start_date_count=0,
        distinct_fanpages=0,
        observed_snapshot_days=0,
        min_observed_at=None,
        max_confirmed_at=None,
    )


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
