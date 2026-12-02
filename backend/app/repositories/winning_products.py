"""Bounded, source-authorized product evidence reads for Discovery."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.models import (
    SCORING_ALGORITHM_VERSION,
    SCORING_CONFIG_VERSION,
    Advertisement,
    AdvertisementObservation,
    AdvertisementProductEvidence,
    AdvertisementScore,
    AdvertisementSource,
    Domain,
)
from backend.app.models.domain import advertisement_domains
from backend.app.models.duplicate import (
    DUPLICATE_ALGORITHM_VERSION,
    CreativeGroupMember,
)
from backend.app.models.history import AdTrackingSnapshot
from backend.app.repositories.source_policy import (
    advertisement_source_policy_predicate,
    valid_source_row_predicate,
)


@dataclass(frozen=True)
class WinningProductRow:
    product_key: str
    profiles: tuple[dict[str, Any], ...]
    evidence_references: tuple[str, ...]
    library_ids: tuple[str, ...]
    observed_ads: int
    active_ads: int
    new_ads_5d: int
    distinct_fanpages: int
    distinct_domains: int
    duplicate_ads: int | None
    similar_creatives: int | None
    max_burst_index: float | None
    max_scaling_score: float | None
    growth_history: tuple[dict[str, Any], ...]
    first_seen_at: datetime
    last_seen_at: datetime


class WinningProductRepository:
    """Aggregate only verified product evidence and currently authorized advertisements."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert_verified_profile(
        self, *, advertisement_id: UUID, source_provider: str, product_key: str,
        evidence_reference: str, profile: dict[str, Any], algorithm_version: str,
        observed_at: datetime, expires_at: datetime | None = None,
    ) -> None:
        if len(product_key) != 64 or not evidence_reference.strip():
            raise ValueError("Product evidence identity is invalid.")
        statement = pg_insert(AdvertisementProductEvidence).values(
            id=uuid4(), advertisement_id=advertisement_id, source_provider=source_provider,
            product_key=product_key, evidence_reference=evidence_reference,
            verification_status="verified", profile=profile, algorithm_version=algorithm_version,
            observed_at=observed_at, expires_at=expires_at,
        )
        await self.session.execute(statement.on_conflict_do_update(
            constraint="uq_advertisement_product_evidence_ad_product_evidence_identity",
            set_={
                "product_key": statement.excluded.product_key,
                "evidence_reference": statement.excluded.evidence_reference,
                "verification_status": statement.excluded.verification_status,
                "profile": statement.excluded.profile,
                "algorithm_version": statement.excluded.algorithm_version,
                "observed_at": statement.excluded.observed_at,
                "expires_at": statement.excluded.expires_at,
                "updated_at": func.now(),
            },
        ))
        await self.session.flush()

    async def list_products(
        self, *, permitted_providers: frozenset[str], provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime, cutoff_date: Any, candidate_library_ids: tuple[str, ...], limit: int = 50,
    ) -> tuple[WinningProductRow, ...]:
        if not permitted_providers or not candidate_library_ids or not 1 <= limit <= 100:
            return ()
        evidence = AdvertisementProductEvidence
        ad = Advertisement
        permitted_json = literal(sorted(permitted_providers), type_=JSONB)
        policy = advertisement_source_policy_predicate(permitted_providers=permitted_providers,
            evaluated_at=evaluated_at, provider_allowed_countries=provider_allowed_countries)
        evidence_source = aliased(AdvertisementSource)
        valid_evidence = and_(evidence.verification_status == "verified", evidence.observed_at <= evaluated_at,
            evidence.source_provider.in_(sorted(permitted_providers)),
            evidence.expires_at.is_(None) | (evidence.expires_at > evaluated_at),
            exists(select(1).select_from(evidence_source).where(
                evidence_source.advertisement_id == ad.id,
                evidence_source.provider == evidence.source_provider,
                valid_source_row_predicate(permitted_providers=permitted_providers,
                    evaluated_at=evaluated_at,
                    provider_allowed_countries=provider_allowed_countries,
                    source_model=evidence_source, ad_model=ad))))
        verified_start = aliased(AdvertisementObservation)
        verified_start_source = aliased(AdvertisementSource)
        verified_launch = exists(select(1).select_from(verified_start).join(verified_start_source,
            and_(verified_start_source.advertisement_id == verified_start.advertisement_id,
                verified_start_source.provider == verified_start.provider)).where(
                    verified_start.advertisement_id == ad.id,
                    verified_start.is_verified_observation.is_(True),
                    verified_start.start_date == ad.start_date,
                    verified_start.start_date.is_not(None), verified_start.start_date >= cutoff_date,
                    verified_start.observed_at <= evaluated_at,
                    advertisement_source_policy_predicate(permitted_providers=permitted_providers,
                        evaluated_at=evaluated_at, provider_allowed_countries=provider_allowed_countries)))
        scope_key = func.concat_ws(":", AdvertisementScore.context_scope_kind,
            AdvertisementScore.context_scope_key, AdvertisementScore.window_start,
            AdvertisementScore.window_end, AdvertisementScore.algorithm_version,
            AdvertisementScore.config_version)
        score_ok = and_(AdvertisementScore.is_valid.is_(True), AdvertisementScore.scoring_status == "COMPUTED",
            AdvertisementScore.algorithm_version == SCORING_ALGORITHM_VERSION,
            AdvertisementScore.config_version == SCORING_CONFIG_VERSION,
            AdvertisementScore.evaluated_providers.op("<@")(permitted_json),
            AdvertisementScore.score_expires_at.is_(None) | (AdvertisementScore.score_expires_at > evaluated_at),
            func.jsonb_array_length(AdvertisementScore.evidence_references) > 0)
        duplicate_members = CreativeGroupMember
        rows = (await self.session.execute(select(
            evidence.product_key,
            func.jsonb_agg(func.distinct(evidence.profile)).label("profiles"),
            func.array_agg(func.distinct(evidence.evidence_reference)).label("evidence_references"),
            func.array_agg(aggregate_order_by(ad.library_id.distinct(), ad.library_id))
                .filter(ad.library_id.in_(candidate_library_ids))[1:6].label("library_ids"),
            func.count(ad.id.distinct()).label("observed_ads"),
            func.count(ad.id.distinct()).filter(ad.status == "active").label("active_ads"),
            func.count(ad.id.distinct()).filter(verified_launch).label("new_ads_5d"),
            func.count(func.distinct(func.concat(ad.platform, ":", ad.page_id))).filter(ad.page_id.is_not(None)).label("distinct_fanpages"),
            func.count(func.distinct(Domain.registrable_domain)).label("distinct_domains"),
            func.count(func.distinct(duplicate_members.advertisement_id)).filter(
                duplicate_members.classification == "EXACT_CREATIVE").label("exact_duplicate_ads"),
            func.count(func.distinct(duplicate_members.advertisement_id)).filter(
                duplicate_members.classification == "NEAR_DUPLICATE_CREATIVE").label("near_duplicate_ads"),
            func.min(ad.first_seen_at).label("first_seen_at"), func.max(ad.last_seen_at).label("last_seen_at"),
            func.count(func.distinct(AdvertisementScore.advertisement_id)).filter(score_ok).label("scored_ads"),
            func.count(func.distinct(scope_key)).filter(score_ok).label("score_scopes"),
            func.max(AdvertisementScore.burst_index).filter(score_ok).label("max_burst_index"),
            func.max(AdvertisementScore.scaling_score).filter(score_ok).label("max_scaling_score"),
        ).select_from(evidence).join(ad, ad.id == evidence.advertisement_id)
            .outerjoin(AdvertisementScore, and_(AdvertisementScore.advertisement_id == ad.id, score_ok))
            .outerjoin(duplicate_members, and_(duplicate_members.advertisement_id == ad.id,
                duplicate_members.algorithm_version == DUPLICATE_ALGORITHM_VERSION))
            .outerjoin(advertisement_domains, advertisement_domains.c.advertisement_id == ad.id)
            .outerjoin(Domain, and_(Domain.id == advertisement_domains.c.domain_id, Domain.verification_status == "verified"))
            .where(valid_evidence, policy, ad.library_id.in_(candidate_library_ids))
            .group_by(evidence.product_key)
            .order_by(func.count(ad.id.distinct()).desc(), evidence.product_key).limit(limit))).mappings().all()
        histories = await self._load_growth_histories(product_keys=tuple(row["product_key"] for row in rows),
            permitted_providers=permitted_providers, provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at)
        result: list[WinningProductRow] = []
        for row in rows:
            profiles = tuple(dict(profile) for profile in (row["profiles"] or ()))
            history = histories.get(row["product_key"], ())
            enough_scores = row["scored_ads"] == row["observed_ads"] and row["score_scopes"] == 1
            result.append(WinningProductRow(product_key=row["product_key"], profiles=profiles,
                evidence_references=tuple(row["evidence_references"] or ()),
                library_ids=tuple(row["library_ids"] or ()), observed_ads=int(row["observed_ads"]), active_ads=int(row["active_ads"]), new_ads_5d=int(row["new_ads_5d"]),
                distinct_fanpages=int(row["distinct_fanpages"]), distinct_domains=int(row["distinct_domains"]),
                duplicate_ads=int(row["exact_duplicate_ads"] + row["near_duplicate_ads"]),
                similar_creatives=int(row["near_duplicate_ads"]),
                max_burst_index=float(row["max_burst_index"]) if enough_scores and row["max_burst_index"] is not None else None,
                max_scaling_score=float(row["max_scaling_score"]) if enough_scores and row["max_scaling_score"] is not None else None,
                growth_history=history,
                first_seen_at=row["first_seen_at"], last_seen_at=row["last_seen_at"]))
        return tuple(result)

    async def _load_growth_histories(self, *, product_keys: tuple[str, ...], permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None], evaluated_at: datetime) -> dict[str, tuple[dict[str, Any], ...]]:
        if not product_keys:
            return {}
        start = evaluated_at.date() - timedelta(days=13)
        statement = select(AdvertisementProductEvidence.product_key, AdTrackingSnapshot.snapshot_date,
            func.count(Advertisement.id.distinct()).label("observed_ads"),
            func.count(Advertisement.id.distinct()).filter(AdTrackingSnapshot.status == "active").label("active_ads"),
        ).select_from(AdTrackingSnapshot).join(Advertisement, Advertisement.id == AdTrackingSnapshot.advertisement_id)
        statement = statement.join(AdvertisementProductEvidence, and_(
            AdvertisementProductEvidence.advertisement_id == Advertisement.id,
            AdvertisementProductEvidence.product_key.in_(product_keys),
            AdvertisementProductEvidence.verification_status == "verified",
            AdvertisementProductEvidence.observed_at <= evaluated_at,
            AdvertisementProductEvidence.expires_at.is_(None) | (AdvertisementProductEvidence.expires_at > evaluated_at),
            AdvertisementProductEvidence.source_provider == AdTrackingSnapshot.provider))
        statement = statement.where(AdTrackingSnapshot.snapshot_date >= start,
            AdTrackingSnapshot.snapshot_date <= evaluated_at.date(), AdTrackingSnapshot.observed_at <= evaluated_at,
            AdTrackingSnapshot.data_quality == "verified", AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
            advertisement_source_policy_predicate(permitted_providers=permitted_providers,
                evaluated_at=evaluated_at, provider_allowed_countries=provider_allowed_countries))
        statement = statement.group_by(AdvertisementProductEvidence.product_key, AdTrackingSnapshot.snapshot_date).order_by(
            AdvertisementProductEvidence.product_key, AdTrackingSnapshot.snapshot_date)
        rows = (await self.session.execute(statement)).mappings().all()
        histories: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            histories.setdefault(row["product_key"], []).append({"snapshot_date": row["snapshot_date"],
                "observed_ads": int(row["observed_ads"]), "active_ads": int(row["active_ads"])})
        return {key: tuple(points) for key, points in histories.items()}
