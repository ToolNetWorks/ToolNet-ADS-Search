"""PostgreSQL queries and idempotent group reconciliation for duplicate analytics."""

from __future__ import annotations

import base64
import json
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Integer,
    Select,
    and_,
    delete,
    exists,
    func,
    literal,
    or_,
    select,
    text,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import (
    Advertisement,
    AdvertisementSource,
    Creative,
    CreativeGroup,
    CreativeGroupMember,
    Domain,
)
from backend.app.models.domain import advertisement_domains
from backend.app.repositories.source_policy import advertisement_source_policy_predicate
from backend.app.utils.perceptual_bands import compute_dhash64_bands
from backend.app.utils.text_normalization import normalize_search_text


@dataclass(frozen=True)
class StoredCreativeRow:
    id: UUID
    advertisement_id: UUID
    source_provider: str
    provider_creative_id: str | None
    media_type: str
    width: int | None
    height: int | None
    duration_seconds: float | None
    sha256: str | None
    perceptual_hash: str | None
    perceptual_hash_algorithm: str | None
    phash_bands: tuple[int, ...]
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass(frozen=True)
class StoredAdvertisementSubject:
    id: UUID
    platform: str
    library_id: str
    page_id: str | None
    verified_domains: tuple[str, ...]
    status: str
    title: str | None
    body: str | None
    description: str | None
    cta: str | None
    first_seen_at: datetime
    last_seen_at: datetime
    providers: tuple[str, ...]
    creatives: tuple[StoredCreativeRow, ...]


@dataclass(frozen=True)
class MemberPersistenceSpec:
    advertisement_id: UUID
    classification: str
    similarity_score: float | None
    match_method: str
    matched_creative_id: UUID | None
    hamming_distance: int | None
    is_representative: bool
    evidence: dict[str, Any]


@dataclass(frozen=True)
class GroupPersistenceSpec:
    group_key: str
    representative_advertisement_id: UUID
    media_type: str
    classification: str
    algorithm_version: str
    matching_evidence: dict[str, Any]
    representative_sha256: str | None
    representative_perceptual_hash: str | None
    representative_perceptual_hash_algorithm: str | None
    confidence_score: float | None
    member_count: int
    active_member_count: int
    stopped_member_count: int
    unknown_status_member_count: int
    distinct_fanpage_count: int
    exact_creative_member_count: int
    similar_creative_member_count: int
    first_observed_at: datetime
    last_observed_at: datetime
    members: tuple[MemberPersistenceSpec, ...]


@dataclass(frozen=True)
class PersistedMemberDetail:
    member: CreativeGroupMember
    subject: StoredAdvertisementSubject


@dataclass(frozen=True)
class PersistedGroupDetail:
    group: CreativeGroup
    members: tuple[PersistedMemberDetail, ...]
    missing_fingerprint_count: int


@dataclass(frozen=True)
class ReconciliationCounts:
    groups_persisted: int
    groups_merged: int
    groups_split_or_removed: int
    group_ids_by_key: dict[str, UUID]


class DuplicateRepository:
    """Indexed, policy-enforced PostgreSQL persistence for duplicate clustering."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_due_duplicate_ids(
        self,
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        limit: int = 25,
    ) -> list[UUID]:
        """Select a bounded batch of authorized ads missing or stale on duplicate evaluation."""
        if not permitted_providers or limit < 1:
            return []
        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        rows = await self.session.scalars(
            select(Advertisement.id)
            .where(
                policy_pred,
                or_(
                    Advertisement.duplicate_checked_at.is_(None),
                    Advertisement.duplicate_checked_at < Advertisement.last_seen_at,
                ),
            )
            .order_by(
                Advertisement.duplicate_checked_at.asc().nulls_first(),
                Advertisement.last_seen_at.desc(),
                Advertisement.id.desc(),
            )
            .limit(limit)
        )
        return list(rows)

    async def load_subjects_and_candidates(
        self,
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        advertisement_ids: Sequence[UUID] | None = None,
        batch_size: int = 50,
        candidate_limit: int = 200,
        compatible_phash_algorithms: frozenset[str] = frozenset(),
        algorithm_version: str = "creative-dup-v1.0",
    ) -> tuple[list[StoredAdvertisementSubject], list[StoredAdvertisementSubject]]:
        """Fetch authorized target ads and their bounded indexed candidate neighborhood."""

        if not permitted_providers:
            return [], []

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )

        target_stmt = select(Advertisement.id).where(policy_pred)
        if advertisement_ids is not None:
            unique_target_ids = sorted(set(advertisement_ids))
            if not unique_target_ids:
                return [], []
            target_stmt = target_stmt.where(Advertisement.id.in_(unique_target_ids))
        else:
            target_stmt = target_stmt.order_by(
                Advertisement.duplicate_checked_at.asc().nulls_first(),
                Advertisement.last_seen_at.desc(),
                Advertisement.id.desc(),
            ).limit(batch_size)

        target_ids = list((await self.session.scalars(target_stmt)).all())
        if not target_ids:
            return [], []

        target_subjects = await self._hydrate_subjects(
            target_ids, permitted_providers=permitted_providers
        )

        candidate_ids: set[UUID] = set(target_ids)
        sha_targets = sorted(
            {
                c.sha256
                for s in target_subjects
                for c in s.creatives
                if c.sha256 is not None
            }
        )
        if sha_targets:
            sha_matches = (
                await self.session.scalars(
                    select(Creative.advertisement_id)
                    .join(Advertisement, Advertisement.id == Creative.advertisement_id)
                    .where(
                        policy_pred,
                        Creative.sha256.in_(sha_targets),
                    )
                    .distinct()
                    .limit(candidate_limit)
                )
            ).all()
            candidate_ids.update(sha_matches)

        pcid_targets = sorted(
            {
                (c.source_provider, c.media_type, c.provider_creative_id)
                for s in target_subjects
                for c in s.creatives
                if c.provider_creative_id is not None
                and c.media_type != "unknown"
                and not re.fullmatch(
                    r"media:[0-9a-f]{40}", c.provider_creative_id.strip().casefold()
                )
            }
        )
        if pcid_targets:
            pcid_matches = (
                await self.session.scalars(
                    select(Creative.advertisement_id)
                    .join(Advertisement, Advertisement.id == Creative.advertisement_id)
                    .where(
                        policy_pred,
                        tuple_(
                            Creative.source_provider,
                            Creative.media_type,
                            Creative.provider_creative_id,
                        ).in_(pcid_targets),
                    )
                    .distinct()
                    .limit(candidate_limit)
                )
            ).all()
            candidate_ids.update(pcid_matches)

        bands_by_media: dict[str, set[int]] = defaultdict(set)
        for s in target_subjects:
            for c in s.creatives:
                bands = (
                    c.phash_bands
                    or tuple(
                        compute_dhash64_bands(
                            c.perceptual_hash, c.perceptual_hash_algorithm
                        )
                        or ()
                    )
                )
                if bands and c.media_type in {"image", "video"}:
                    bands_by_media[c.media_type].update(bands)

        if bands_by_media and compatible_phash_algorithms:
            algo_list = sorted(compatible_phash_algorithms)
            for media_type, band_set in bands_by_media.items():
                band_list = sorted(band_set)
                band_matches = (
                    await self.session.scalars(
                        select(Creative.advertisement_id)
                        .join(
                            Advertisement,
                            Advertisement.id == Creative.advertisement_id,
                        )
                        .where(
                            policy_pred,
                            Creative.media_type == media_type,
                            func.lower(Creative.perceptual_hash_algorithm).in_(
                                algo_list
                            ),
                            Creative.phash_bands.is_not(None),
                            Creative.phash_bands.op("&&")(
                                literal(band_list, type_=ARRAY(Integer))
                            ),
                        )
                        .distinct()
                        .limit(candidate_limit)
                    )
                ).all()
                candidate_ids.update(band_matches)

        # Include existing group mates so merge/split stays consistent with DB state.
        existing_group_ids = list(
            (
                await self.session.scalars(
                    select(CreativeGroupMember.group_id)
                    .where(
                        CreativeGroupMember.algorithm_version == algorithm_version,
                        CreativeGroupMember.advertisement_id.in_(list(candidate_ids)),
                    )
                    .distinct()
                )
            ).all()
        )
        if existing_group_ids:
            mate_ids = (
                await self.session.scalars(
                    select(CreativeGroupMember.advertisement_id)
                    .join(
                        Advertisement,
                        Advertisement.id == CreativeGroupMember.advertisement_id,
                    )
                    .where(
                        policy_pred,
                        CreativeGroupMember.algorithm_version == algorithm_version,
                        CreativeGroupMember.group_id.in_(existing_group_ids),
                    )
                    .limit(candidate_limit)
                )
            ).all()
            candidate_ids.update(mate_ids)

        # Bounded FTS content neighbors for targets with descriptive text.
        text_queries = []
        for s in target_subjects[:10]:
            norm = normalize_search_text(" ".join(p for p in (s.title, s.body) if p))
            if len(norm.split()) >= 4:
                text_queries.append(" ".join(norm.split()[:8]))
        for q_text in text_queries:
            tsq = func.plainto_tsquery(text("'simple'::regconfig"), q_text)
            text_matches = (
                await self.session.scalars(
                    select(Advertisement.id)
                    .where(policy_pred, Advertisement.search_vector.op("@@")(tsq))
                    .order_by(Advertisement.last_seen_at.desc())
                    .limit(min(25, candidate_limit))
                )
            ).all()
            candidate_ids.update(text_matches)

        bounded_candidate_ids = sorted(candidate_ids)[: max(len(target_ids), candidate_limit + len(target_ids))]
        neighborhood_subjects = await self._hydrate_subjects(
            bounded_candidate_ids, permitted_providers=permitted_providers
        )
        return target_subjects, neighborhood_subjects

    async def persist_reconciliation(
        self,
        *,
        groups: Sequence[GroupPersistenceSpec],
        ad_statuses: Mapping[UUID, str],
        evaluated_at: datetime,
        algorithm_version: str,
    ) -> ReconciliationCounts:
        """Idempotently persist clusters, execute merge/split updates, and update ad statuses."""

        if not ad_statuses and not groups:
            return ReconciliationCounts(
                groups_persisted=0,
                groups_merged=0,
                groups_split_or_removed=0,
                group_ids_by_key={},
            )

        bind = self.session.bind
        if bind is not None and bind.dialect.name == "postgresql":
            await self.session.execute(text("SELECT pg_advisory_xact_lock(700107)"))

        analyzed_ids = sorted(ad_statuses.keys())
        if analyzed_ids:
            await self.session.execute(
                select(Advertisement.id)
                .where(Advertisement.id.in_(analyzed_ids))
                .order_by(Advertisement.id.asc())
                .with_for_update()
            )

        existing_members = (
            list(
                (
                    await self.session.scalars(
                        select(CreativeGroupMember).where(
                            CreativeGroupMember.algorithm_version == algorithm_version,
                            CreativeGroupMember.advertisement_id.in_(analyzed_ids),
                        )
                    )
                ).all()
            )
            if analyzed_ids
            else []
        )
        touched_group_ids: set[UUID] = {m.group_id for m in existing_members}

        desired_keys = [g.group_key for g in groups]
        existing_groups_by_key: dict[str, CreativeGroup] = {}
        existing_groups_by_id: dict[UUID, CreativeGroup] = {}
        if desired_keys or touched_group_ids:
            g_pred = []
            if desired_keys:
                g_pred.append(CreativeGroup.group_key.in_(desired_keys))
            if touched_group_ids:
                g_pred.append(CreativeGroup.id.in_(sorted(touched_group_ids)))
            for grp in (
                await self.session.scalars(
                    select(CreativeGroup)
                    .where(
                        CreativeGroup.algorithm_version == algorithm_version,
                        or_(*g_pred),
                    )
                    .order_by(CreativeGroup.id.asc())
                    .with_for_update()
                )
            ).all():
                existing_groups_by_key[grp.group_key] = grp
                existing_groups_by_id[grp.id] = grp

        old_group_of_ad = {m.advertisement_id: m.group_id for m in existing_members}
        groups_merged = 0
        group_ids_by_key: dict[str, UUID] = {}
        desired_member_ad_ids: set[UUID] = set()

        for spec in groups:
            source_old_ids = {
                old_group_of_ad[m.advertisement_id]
                for m in spec.members
                if m.advertisement_id in old_group_of_ad
            }
            target_group = existing_groups_by_key.get(spec.group_key)
            if target_group is None and len(source_old_ids) == 1:
                # Reuse existing group UUID cleanly when key upgrades (e.g. near -> sha256)
                sole_old_id = next(iter(source_old_ids))
                candidate_reuse = existing_groups_by_id.get(sole_old_id)
                if candidate_reuse is not None and candidate_reuse.group_key not in desired_keys:
                    target_group = candidate_reuse

            if len(source_old_ids) > 1:
                groups_merged += len(source_old_ids) - 1

            if target_group is None:
                target_group = CreativeGroup(
                    id=uuid4(),
                    group_key=spec.group_key,
                    representative_advertisement_id=spec.representative_advertisement_id,
                    media_type=spec.media_type,
                    classification=spec.classification,
                    algorithm_version=spec.algorithm_version,
                    matching_evidence=spec.matching_evidence,
                    representative_sha256=spec.representative_sha256,
                    representative_perceptual_hash=spec.representative_perceptual_hash,
                    representative_perceptual_hash_algorithm=(
                        spec.representative_perceptual_hash_algorithm
                    ),
                    confidence_score=spec.confidence_score,
                    member_count=spec.member_count,
                    active_member_count=spec.active_member_count,
                    stopped_member_count=spec.stopped_member_count,
                    unknown_status_member_count=spec.unknown_status_member_count,
                    distinct_fanpage_count=spec.distinct_fanpage_count,
                    exact_creative_member_count=spec.exact_creative_member_count,
                    similar_creative_member_count=spec.similar_creative_member_count,
                    first_observed_at=spec.first_observed_at,
                    last_observed_at=spec.last_observed_at,
                )
                self.session.add(target_group)
                await self.session.flush()
            else:
                target_group.group_key = spec.group_key
                target_group.representative_advertisement_id = (
                    spec.representative_advertisement_id
                )
                target_group.media_type = spec.media_type
                target_group.classification = spec.classification
                target_group.matching_evidence = spec.matching_evidence
                target_group.representative_sha256 = spec.representative_sha256
                target_group.representative_perceptual_hash = (
                    spec.representative_perceptual_hash
                )
                target_group.representative_perceptual_hash_algorithm = (
                    spec.representative_perceptual_hash_algorithm
                )
                target_group.confidence_score = spec.confidence_score
                target_group.member_count = spec.member_count
                target_group.active_member_count = spec.active_member_count
                target_group.stopped_member_count = spec.stopped_member_count
                target_group.unknown_status_member_count = (
                    spec.unknown_status_member_count
                )
                target_group.distinct_fanpage_count = spec.distinct_fanpage_count
                target_group.exact_creative_member_count = (
                    spec.exact_creative_member_count
                )
                target_group.similar_creative_member_count = (
                    spec.similar_creative_member_count
                )
                target_group.first_observed_at = spec.first_observed_at
                target_group.last_observed_at = spec.last_observed_at

            group_ids_by_key[spec.group_key] = target_group.id
            member_ad_ids = [m.advertisement_id for m in spec.members]
            desired_member_ad_ids.update(member_ad_ids)

            # Remove obsolete memberships for members in this group that belonged elsewhere.
            await self.session.execute(
                delete(CreativeGroupMember).where(
                    CreativeGroupMember.algorithm_version == algorithm_version,
                    CreativeGroupMember.advertisement_id.in_(member_ad_ids),
                    CreativeGroupMember.group_id != target_group.id,
                )
            )
            # Remove stale members that used to be in this group but were dropped in this batch.
            dropped_from_target = [
                m.advertisement_id
                for m in existing_members
                if m.group_id == target_group.id and m.advertisement_id not in set(member_ad_ids)
            ]
            if dropped_from_target:
                await self.session.execute(
                    delete(CreativeGroupMember).where(
                        CreativeGroupMember.group_id == target_group.id,
                        CreativeGroupMember.advertisement_id.in_(dropped_from_target),
                    )
                )

            values = [
                {
                    "id": uuid4(),
                    "group_id": target_group.id,
                    "advertisement_id": m.advertisement_id,
                    "classification": m.classification,
                    "similarity_score": m.similarity_score,
                    "match_method": m.match_method,
                    "matched_creative_id": m.matched_creative_id,
                    "hamming_distance": m.hamming_distance,
                    "algorithm_version": algorithm_version,
                    "evidence": m.evidence,
                    "is_representative": m.is_representative,
                }
                for m in spec.members
            ]
            insert_stmt = pg_insert(CreativeGroupMember).values(values)
            excluded = insert_stmt.excluded
            await self.session.execute(
                insert_stmt.on_conflict_do_update(
                    index_elements=["advertisement_id", "algorithm_version"],
                    set_={
                        "group_id": excluded.group_id,
                        "classification": excluded.classification,
                        "similarity_score": excluded.similarity_score,
                        "match_method": excluded.match_method,
                        "matched_creative_id": excluded.matched_creative_id,
                        "hamming_distance": excluded.hamming_distance,
                        "evidence": excluded.evidence,
                        "is_representative": excluded.is_representative,
                        "updated_at": func.now(),
                    },
                )
            )

        # Delete memberships for analyzed ads no longer in any cluster >= 2 members.
        non_clustered_ids = [
            ad_id for ad_id in analyzed_ids if ad_id not in desired_member_ad_ids
        ]
        if non_clustered_ids:
            await self.session.execute(
                delete(CreativeGroupMember).where(
                    CreativeGroupMember.algorithm_version == algorithm_version,
                    CreativeGroupMember.advertisement_id.in_(non_clustered_ids),
                )
            )

        # Recompute or prune affected previously-existing groups.
        survived_ids = set(group_ids_by_key.values())
        residual_old_ids = sorted(touched_group_ids - survived_ids)
        groups_split_or_removed = 0
        if residual_old_ids:
            groups_split_or_removed = await self.refresh_or_prune_groups(residual_old_ids)

        # Bulk update duplicate evidence status per advertisement.
        by_status: dict[str, list[UUID]] = defaultdict(list)
        for ad_id, status_val in ad_statuses.items():
            by_status[status_val].append(ad_id)
        for status_val, ids in by_status.items():
            await self.session.execute(
                update(Advertisement)
                .where(Advertisement.id.in_(ids))
                .values(
                    duplicate_evidence_status=status_val,
                    duplicate_checked_at=evaluated_at,
                    updated_at=func.now(),
                )
            )

        await self.session.flush()
        return ReconciliationCounts(
            groups_persisted=len(groups),
            groups_merged=groups_merged,
            groups_split_or_removed=groups_split_or_removed,
            group_ids_by_key=group_ids_by_key,
        )

    async def refresh_or_prune_groups(self, group_ids: Sequence[UUID]) -> int:
        """Recompute aggregates for groups or delete groups with fewer than 2 members."""

        unique_ids = sorted(set(group_ids))
        if not unique_ids:
            return 0

        affected = 0
        for gid in unique_ids:
            grp = await self.session.scalar(
                select(CreativeGroup).where(CreativeGroup.id == gid)
            )
            if grp is None:
                continue
            member_rows = (
                await self.session.execute(
                    select(CreativeGroupMember, Advertisement)
                    .join(
                        Advertisement,
                        Advertisement.id == CreativeGroupMember.advertisement_id,
                    )
                    .where(CreativeGroupMember.group_id == gid)
                    .order_by(Advertisement.first_seen_at.asc(), Advertisement.id.asc())
                )
            ).all()
            if len(member_rows) < 2:
                await self.session.execute(
                    delete(CreativeGroup).where(CreativeGroup.id == gid)
                )
                remaining_ad_ids = [ad.id for _, ad in member_rows]
                if remaining_ad_ids:
                    await self.session.execute(
                        update(Advertisement)
                        .where(Advertisement.id.in_(remaining_ad_ids))
                        .values(
                            duplicate_evidence_status="evaluated_unique",
                            updated_at=func.now(),
                        )
                    )
                affected += 1
                continue

            ads = [ad for _, ad in member_rows]
            members = [m for m, _ in member_rows]
            grp.member_count = len(ads)
            grp.active_member_count = sum(1 for a in ads if a.status == "active")
            grp.stopped_member_count = sum(
                1 for a in ads if a.status in {"inactive", "paused"}
            )
            grp.unknown_status_member_count = sum(
                1 for a in ads if a.status == "unknown"
            )
            grp.distinct_fanpage_count = len(
                {(a.platform, a.page_id) for a in ads if a.page_id is not None}
            )
            grp.exact_creative_member_count = sum(
                1 for m in members if m.classification == "EXACT_CREATIVE"
            )
            grp.similar_creative_member_count = sum(
                1 for m in members if m.classification == "NEAR_DUPLICATE_CREATIVE"
            )
            grp.first_observed_at = min(a.first_seen_at for a in ads)
            grp.last_observed_at = max(a.last_seen_at for a in ads)
            if not any(
                a.id == grp.representative_advertisement_id for a in ads
            ):
                grp.representative_advertisement_id = ads[0].id
                for m in members:
                    m.is_representative = m.advertisement_id == ads[0].id
            affected += 1

        await self.session.flush()
        return affected

    async def purge_ads_from_groups(self, ad_ids: Sequence[UUID]) -> int:
        """Remove group memberships for expired/quarantined ads and prune affected groups."""

        unique_ids = sorted(set(ad_ids))
        if not unique_ids:
            return 0

        affected_group_ids = list(
            (
                await self.session.scalars(
                    select(CreativeGroupMember.group_id)
                    .where(CreativeGroupMember.advertisement_id.in_(unique_ids))
                    .distinct()
                )
            ).all()
        )
        await self.session.execute(
            delete(CreativeGroupMember).where(
                CreativeGroupMember.advertisement_id.in_(unique_ids)
            )
        )
        await self.session.execute(
            update(Advertisement)
            .where(Advertisement.id.in_(unique_ids))
            .values(duplicate_evidence_status=None)
        )
        if affected_group_ids:
            await self.refresh_or_prune_groups(affected_group_ids)
        return len(affected_group_ids)

    async def get_group_detail(
        self,
        group_id: UUID,
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> PersistedGroupDetail | None:
        """Load one creative group filtered strictly to currently authorized members."""

        if not permitted_providers:
            return None

        grp = await self.session.scalar(
            select(CreativeGroup).where(CreativeGroup.id == group_id)
        )
        if grp is None:
            return None

        details = await self._hydrate_authorized_group_details(
            [grp],
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
        )
        return details[0] if details else None

    async def get_authorized_group_id_for_advertisement(
        self,
        advertisement_id: UUID,
        *,
        algorithm_version: str,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> UUID | None:
        """Return authorized creative_group_id if advertisement belongs to a valid >=2 group."""

        if not permitted_providers:
            return None

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        target_group_id = await self.session.scalar(
            select(CreativeGroupMember.group_id)
            .join(
                Advertisement,
                Advertisement.id == CreativeGroupMember.advertisement_id,
            )
            .where(
                CreativeGroupMember.advertisement_id == advertisement_id,
                CreativeGroupMember.algorithm_version == algorithm_version,
                policy_pred,
            )
        )
        if target_group_id is None:
            return None

        auth_count = await self.session.scalar(
            select(func.count(CreativeGroupMember.id))
            .select_from(CreativeGroupMember)
            .join(
                Advertisement,
                Advertisement.id == CreativeGroupMember.advertisement_id,
            )
            .where(
                CreativeGroupMember.group_id == target_group_id,
                policy_pred,
            )
        )
        if not auth_count or int(auth_count) < 2:
            return None
        return target_group_id

    async def list_groups(
        self,
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        classification: str | None = None,
        min_member_count: int = 2,
        page_size: int = 20,
        cursor: str | None = None,
    ) -> tuple[list[PersistedGroupDetail], bool, str | None]:
        """List authorized creative duplicate groups with keyset pagination."""

        if not permitted_providers:
            return [], False, None

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        valid_members_exists = exists().where(
            CreativeGroupMember.group_id == CreativeGroup.id,
            CreativeGroupMember.advertisement_id == Advertisement.id,
            policy_pred,
        )

        stmt: Select[Any] = select(CreativeGroup).where(
            CreativeGroup.member_count >= min_member_count,
            valid_members_exists,
        )
        if classification is not None:
            stmt = stmt.where(CreativeGroup.classification == classification)

        if cursor is not None:
            c_count, c_updated, c_id = _decode_group_cursor(cursor)
            stmt = stmt.where(
                or_(
                    CreativeGroup.member_count < c_count,
                    and_(
                        CreativeGroup.member_count == c_count,
                        CreativeGroup.updated_at < c_updated,
                    ),
                    and_(
                        CreativeGroup.member_count == c_count,
                        CreativeGroup.updated_at == c_updated,
                        CreativeGroup.id < c_id,
                    ),
                )
            )

        stmt = stmt.order_by(
            CreativeGroup.member_count.desc(),
            CreativeGroup.updated_at.desc(),
            CreativeGroup.id.desc(),
        ).limit(page_size + 1)

        raw_groups = list((await self.session.scalars(stmt)).all())
        hydrated = await self._hydrate_authorized_group_details(
            raw_groups[:page_size],
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
        )
        has_more = len(raw_groups) > page_size
        next_cursor = (
            _encode_group_cursor(raw_groups[page_size - 1])
            if has_more and len(raw_groups) >= page_size
            else None
        )
        return hydrated, has_more, next_cursor

    async def _hydrate_authorized_group_details(
        self,
        groups: Sequence[CreativeGroup],
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> list[PersistedGroupDetail]:
        if not groups:
            return []

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        group_ids = [g.id for g in groups]
        member_pairs = (
            await self.session.execute(
                select(CreativeGroupMember, Advertisement.id)
                .join(
                    Advertisement,
                    Advertisement.id == CreativeGroupMember.advertisement_id,
                )
                .where(
                    CreativeGroupMember.group_id.in_(group_ids),
                    policy_pred,
                )
                .order_by(
                    CreativeGroupMember.is_representative.desc(),
                    Advertisement.first_seen_at.asc(),
                    Advertisement.id.asc(),
                )
            )
        ).all()
        if not member_pairs:
            return []

        ad_ids = sorted({ad_id for _, ad_id in member_pairs})
        subjects_by_id = {
            subj.id: subj
            for subj in await self._hydrate_subjects(
                ad_ids, permitted_providers=permitted_providers
            )
        }

        members_by_group: dict[UUID, list[PersistedMemberDetail]] = defaultdict(list)
        for member, ad_id in member_pairs:
            subj = subjects_by_id.get(ad_id)
            if subj is not None:
                members_by_group[member.group_id].append(
                    PersistedMemberDetail(member=member, subject=subj)
                )

        out: list[PersistedGroupDetail] = []
        for grp in groups:
            valid_members = members_by_group.get(grp.id, [])
            if len(valid_members) < 2:
                continue
            missing_fp = sum(
                1
                for item in valid_members
                if not item.subject.creatives
                or any(
                    c.sha256 is None and c.perceptual_hash is None
                    for c in item.subject.creatives
                )
            )
            out.append(
                PersistedGroupDetail(
                    group=grp,
                    members=tuple(valid_members),
                    missing_fingerprint_count=missing_fp,
                )
            )
        return out

    async def _hydrate_subjects(
        self,
        ad_ids: Sequence[UUID],
        *,
        permitted_providers: frozenset[str],
    ) -> list[StoredAdvertisementSubject]:
        if not ad_ids:
            return []

        ads = list(
            (
                await self.session.scalars(
                    select(Advertisement)
                    .where(Advertisement.id.in_(list(ad_ids)))
                    .order_by(Advertisement.id.asc())
                )
            ).all()
        )
        if not ads:
            return []

        creatives_by_ad: dict[UUID, list[StoredCreativeRow]] = defaultdict(list)
        for c in (
            await self.session.scalars(
                select(Creative)
                .where(
                    Creative.advertisement_id.in_(list(ad_ids)),
                    Creative.source_provider.in_(sorted(permitted_providers)),
                )
                .order_by(Creative.advertisement_id.asc(), Creative.id.asc())
            )
        ).all():
            creatives_by_ad[c.advertisement_id].append(
                StoredCreativeRow(
                    id=c.id,
                    advertisement_id=c.advertisement_id,
                    source_provider=c.source_provider,
                    provider_creative_id=c.provider_creative_id,
                    media_type=c.media_type,
                    width=c.width,
                    height=c.height,
                    duration_seconds=c.duration_seconds,
                    sha256=c.sha256,
                    perceptual_hash=c.perceptual_hash,
                    perceptual_hash_algorithm=c.perceptual_hash_algorithm,
                    phash_bands=tuple(c.phash_bands or ()),
                    first_seen_at=c.first_seen_at,
                    last_seen_at=c.last_seen_at,
                )
            )

        domains_by_ad: dict[UUID, list[str]] = defaultdict(list)
        domain_rows = (
            await self.session.execute(
                select(
                    advertisement_domains.c.advertisement_id,
                    Domain.registrable_domain,
                )
                .join(Domain, Domain.id == advertisement_domains.c.domain_id)
                .where(
                    advertisement_domains.c.advertisement_id.in_(list(ad_ids)),
                    Domain.verification_status == "verified",
                )
            )
        ).all()
        for domain_row in domain_rows:
            domains_by_ad[domain_row.advertisement_id].append(
                domain_row.registrable_domain
            )

        providers_by_ad: dict[UUID, set[str]] = defaultdict(set)
        source_rows = (
            await self.session.execute(
                select(
                    AdvertisementSource.advertisement_id,
                    AdvertisementSource.provider,
                ).where(AdvertisementSource.advertisement_id.in_(list(ad_ids)))
            )
        ).all()
        for source_row in source_rows:
            providers_by_ad[source_row.advertisement_id].add(source_row.provider)

        return [
            StoredAdvertisementSubject(
                id=ad.id,
                platform=ad.platform,
                library_id=ad.library_id,
                page_id=ad.page_id,
                verified_domains=tuple(sorted(set(domains_by_ad.get(ad.id, ())))),
                status=ad.status,
                title=ad.title,
                body=ad.body,
                description=ad.description,
                cta=ad.cta,
                first_seen_at=ad.first_seen_at,
                last_seen_at=ad.last_seen_at,
                providers=tuple(sorted(providers_by_ad.get(ad.id, set()))),
                creatives=tuple(creatives_by_ad.get(ad.id, ())),
            )
            for ad in ads
        ]


def _encode_group_cursor(grp: CreativeGroup) -> str:
    payload = {
        "v": 1,
        "scope": "dup_group",
        "mc": grp.member_count,
        "upd": grp.updated_at.astimezone(UTC).isoformat(),
        "id": str(grp.id),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return "dup.v1." + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_group_cursor(cursor: str) -> tuple[int, datetime, UUID]:
    if not cursor.startswith("dup.v1."):
        raise ValueError("Invalid duplicate group cursor.")
    token = cursor.removeprefix("dup.v1.")
    padded = token + ("=" * (-len(token) % 4))
    data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    if not isinstance(data, dict) or data.get("v") != 1 or data.get("scope") != "dup_group":
        raise ValueError("Invalid duplicate group cursor payload.")
    return (
        int(data["mc"]),
        datetime.fromisoformat(str(data["upd"])).astimezone(UTC),
        UUID(str(data["id"])),
    )
