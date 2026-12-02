"""Duplicate detection and creative clustering service (no Gateway/AI/media fetches)."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.repositories.duplicates import (
    DuplicateRepository,
    GroupPersistenceSpec,
    MemberPersistenceSpec,
    PersistedGroupDetail,
    StoredAdvertisementSubject,
)
from backend.app.repositories.history import (
    CreativeGroupSnapshotMemberInput,
    CreativeGroupSnapshotUpsert,
    HistoryRepository,
)
from backend.app.services.analytics.duplicate.clustering import (
    ClusteringOutcome,
    build_group_statistics,
    cluster_advertisements,
)
from backend.app.services.analytics.duplicate.exceptions import (
    DuplicateGroupNotFoundError,
    DuplicateInputError,
)
from backend.app.services.analytics.duplicate.fingerprint import (
    validate_creative_fingerprint,
)
from backend.app.services.analytics.duplicate.schemas import (
    AdvertisementDuplicateSubject,
    ClusterMemberAssignment,
    CreativeFingerprintRecord,
    CreativeGroupSnapshot,
    DuplicateAnalysisBatchResult,
    DuplicateDetectionConfig,
    DuplicateGroupListPage,
    GroupClassification,
    MatchMethod,
    MediaKind,
    PairwiseDuplicateComparison,
)
from backend.app.services.analytics.duplicate.similarity import (
    compare_advertisement_pair,
)
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.utils.perceptual_bands import COMPATIBLE_DHASH64_ALGORITHMS

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DuplicateDetectionService:
    """Detect ad duplicates, build anti-transitive clusters, and report observed stats."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        session_factory: SessionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
        default_config: DuplicateDetectionConfig | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._clock = clock or _utc_now
        self.default_config = default_config or DuplicateDetectionConfig(
            dhash_max_distance=self.settings.duplicate_dhash_max_distance,
            max_cluster_diameter=self.settings.duplicate_dhash_max_distance,
            content_similarity_threshold=(
                self.settings.duplicate_content_similarity_threshold
            ),
            candidate_limit=self.settings.duplicate_candidate_limit,
        )

    def compare_ads(
        self,
        left: AdvertisementDuplicateSubject,
        right: AdvertisementDuplicateSubject,
        *,
        config: DuplicateDetectionConfig | None = None,
    ) -> PairwiseDuplicateComparison:
        """Pure offline comparison between two authorized advertisement subjects."""

        return compare_advertisement_pair(
            left, right, config=config or self.default_config
        )

    def cluster_candidates(
        self,
        subjects: Sequence[AdvertisementDuplicateSubject],
        *,
        config: DuplicateDetectionConfig | None = None,
        observed_scope: str = "provided_candidates",
    ) -> ClusteringOutcome:
        """Pure offline, deterministic, anti-transitive clustering over provided ads."""

        return cluster_advertisements(
            subjects,
            config=config or self.default_config,
            evaluated_at=self._clock().astimezone(UTC),
            observed_scope=observed_scope,
        )

    async def analyze_advertisement_batch(
        self,
        *,
        advertisement_ids: Sequence[UUID] | None = None,
        batch_size: int = 50,
        config: DuplicateDetectionConfig | None = None,
    ) -> DuplicateAnalysisBatchResult:
        """Analyze authorized database ads and reconcile creative duplicate clusters."""

        if batch_size < 1 or batch_size > 500:
            raise DuplicateInputError()

        cfg = config or self.default_config
        now_utc = self._clock().astimezone(UTC)
        permitted_providers = self.policy_registry.storable_providers()
        if not permitted_providers:
            return DuplicateAnalysisBatchResult(
                evaluated_at=now_utc,
                algorithm_version=cfg.algorithm_version,
                analyzed_ad_count=0,
                candidate_pool_size=0,
                candidate_comparisons=0,
                groups_persisted=0,
                groups_merged=0,
                groups_split_or_removed=0,
                unique_ads_marked=0,
                insufficient_evidence_ads=0,
                groups=[],
            )

        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = DuplicateRepository(session)
                    target_rows, neighborhood_rows = (
                        await repo.load_subjects_and_candidates(
                            permitted_providers=permitted_providers,
                            provider_allowed_countries=country_map,
                            evaluated_at=now_utc,
                            advertisement_ids=advertisement_ids,
                            batch_size=batch_size,
                            candidate_limit=cfg.candidate_limit,
                            compatible_phash_algorithms=COMPATIBLE_DHASH64_ALGORITHMS,
                            algorithm_version=cfg.algorithm_version,
                        )
                    )
                    if not target_rows:
                        return DuplicateAnalysisBatchResult(
                            evaluated_at=now_utc,
                            algorithm_version=cfg.algorithm_version,
                            analyzed_ad_count=0,
                            candidate_pool_size=0,
                            candidate_comparisons=0,
                            groups_persisted=0,
                            groups_merged=0,
                            groups_split_or_removed=0,
                            unique_ads_marked=0,
                            insufficient_evidence_ads=0,
                            groups=[],
                        )

                    subjects = [_to_domain_subject(row) for row in neighborhood_rows]
                    outcome = cluster_advertisements(
                        subjects,
                        config=cfg,
                        evaluated_at=now_utc,
                        observed_scope="authorized_local_warehouse",
                    )
                    specs = [_to_persistence_spec(g) for g in outcome.groups]
                    recon = await repo.persist_reconciliation(
                        groups=specs,
                        ad_statuses=outcome.ad_statuses,
                        evaluated_at=now_utc,
                        algorithm_version=cfg.algorithm_version,
                    )
                    group_snapshots = _to_group_history_snapshots(
                        groups=outcome.groups,
                        group_ids_by_key=recon.group_ids_by_key,
                        neighborhood_rows=neighborhood_rows,
                        evaluated_at=now_utc,
                    )
                    if group_snapshots:
                        await HistoryRepository(session).record_creative_group_snapshots_batch(
                            group_snapshots
                        )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        persisted_groups = [
            g.model_copy(update={"group_id": recon.group_ids_by_key.get(g.group_key)})
            for g in outcome.groups
        ]
        return DuplicateAnalysisBatchResult(
            evaluated_at=now_utc,
            algorithm_version=cfg.algorithm_version,
            analyzed_ad_count=len(target_rows),
            candidate_pool_size=len(subjects),
            candidate_comparisons=outcome.candidate_comparisons,
            groups_persisted=recon.groups_persisted,
            groups_merged=recon.groups_merged,
            groups_split_or_removed=recon.groups_split_or_removed,
            unique_ads_marked=outcome.unique_ad_count,
            insufficient_evidence_ads=outcome.insufficient_evidence_count,
            groups=persisted_groups,
        )

    async def get_group(self, group_id: UUID) -> CreativeGroupSnapshot:
        """Read one creative duplicate group strictly filtered by current source policies."""

        permitted_providers = self.policy_registry.storable_providers()
        if not permitted_providers:
            raise DuplicateGroupNotFoundError()

        now_utc = self._clock().astimezone(UTC)
        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    detail = await DuplicateRepository(session).get_group_detail(
                        group_id,
                        permitted_providers=permitted_providers,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        if detail is None:
            raise DuplicateGroupNotFoundError()
        return _persisted_detail_to_snapshot(detail, evaluated_at=now_utc)

    async def list_groups(
        self,
        *,
        classification: GroupClassification | None = None,
        min_member_count: int = 2,
        page_size: int = 20,
        cursor: str | None = None,
    ) -> DuplicateGroupListPage:
        """List authorized creative duplicate groups with keyset pagination."""

        if page_size < 1 or page_size > 100 or min_member_count < 2:
            raise DuplicateInputError()

        now_utc = self._clock().astimezone(UTC)
        permitted_providers = self.policy_registry.storable_providers()
        if not permitted_providers:
            return DuplicateGroupListPage(
                items=[],
                returned_count=0,
                has_more=False,
                next_cursor=None,
                algorithm_version=self.default_config.algorithm_version,
                evaluated_at=now_utc,
            )

        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    details, has_more, next_cursor = await DuplicateRepository(
                        session
                    ).list_groups(
                        permitted_providers=permitted_providers,
                        provider_allowed_countries=country_map,
                        evaluated_at=now_utc,
                        classification=classification,
                        min_member_count=min_member_count,
                        page_size=page_size,
                        cursor=cursor,
                    )
        except ValueError:
            raise DuplicateInputError() from None
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        items = [
            _persisted_detail_to_snapshot(detail, evaluated_at=now_utc)
            for detail in details
        ]
        return DuplicateGroupListPage(
            items=items,
            returned_count=len(items),
            has_more=has_more,
            next_cursor=next_cursor,
            algorithm_version=self.default_config.algorithm_version,
            evaluated_at=now_utc,
        )


def _to_domain_subject(row: StoredAdvertisementSubject) -> AdvertisementDuplicateSubject:
    return AdvertisementDuplicateSubject(
        advertisement_id=row.id,
        platform=row.platform,
        library_id=row.library_id,
        page_id=row.page_id,
        verified_domains=row.verified_domains,
        status=cast("str", row.status),  # type: ignore[arg-type]
        title=row.title,
        body=row.body,
        description=row.description,
        cta=row.cta,
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
        providers=row.providers,
        creatives=tuple(
            CreativeFingerprintRecord(
                creative_id=c.id,
                source_provider=c.source_provider,
                provider_creative_id=c.provider_creative_id,
                media_type=cast("str", c.media_type),  # type: ignore[arg-type]
                width=c.width,
                height=c.height,
                duration_seconds=c.duration_seconds,
                sha256=c.sha256,
                perceptual_hash=c.perceptual_hash,
                perceptual_hash_algorithm=c.perceptual_hash_algorithm,
                first_seen_at=c.first_seen_at,
                last_seen_at=c.last_seen_at,
            )
            for c in row.creatives
        ),
    )


def _to_persistence_spec(snapshot: CreativeGroupSnapshot) -> GroupPersistenceSpec:
    stats = snapshot.statistics
    return GroupPersistenceSpec(
        group_key=snapshot.group_key,
        representative_advertisement_id=snapshot.representative_advertisement_id,
        media_type=snapshot.media_type,
        classification=snapshot.classification,
        algorithm_version=snapshot.algorithm_version,
        matching_evidence=snapshot.matching_evidence,
        representative_sha256=snapshot.representative_sha256,
        representative_perceptual_hash=snapshot.representative_perceptual_hash,
        representative_perceptual_hash_algorithm=(
            snapshot.representative_perceptual_hash_algorithm
        ),
        confidence_score=snapshot.confidence_score,
        member_count=stats.group_ad_count,
        active_member_count=stats.active_ad_count,
        stopped_member_count=stats.stopped_ad_count,
        unknown_status_member_count=stats.unknown_status_count,
        distinct_fanpage_count=stats.distinct_fanpage_count,
        exact_creative_member_count=stats.exact_creative_count,
        similar_creative_member_count=stats.similar_creative_count,
        first_observed_at=stats.first_seen_at,
        last_observed_at=stats.last_seen_at,
        members=tuple(
            MemberPersistenceSpec(
                advertisement_id=m.advertisement_id,
                classification=m.classification,
                similarity_score=m.similarity_score,
                match_method=m.match_method,
                matched_creative_id=m.matched_creative_id,
                hamming_distance=m.hamming_distance,
                is_representative=m.is_representative,
                evidence=m.evidence,
            )
            for m in snapshot.members
        ),
    )


def _persisted_detail_to_snapshot(
    detail: PersistedGroupDetail,
    *,
    evaluated_at: datetime,
) -> CreativeGroupSnapshot:
    grp = detail.group
    domain_subjects = [_to_domain_subject(item.subject) for item in detail.members]
    member_classes = [
        cast(GroupClassification, item.member.classification)
        for item in detail.members
    ]
    missing_flags = [
        not s.creatives
        or any(
            not validate_creative_fingerprint(c).has_usable_visual_hash
            for c in s.creatives
        )
        for s in domain_subjects
    ]
    stats = build_group_statistics(
        subjects=domain_subjects,
        member_classifications=member_classes,
        missing_fingerprint_flags=missing_flags,
        grouping_method=grp.classification.lower(),
        algorithm_version=grp.algorithm_version,
        evaluated_at=evaluated_at,
        observed_scope="authorized_local_warehouse",
    )
    members_out = tuple(
        ClusterMemberAssignment(
            advertisement_id=item.member.advertisement_id,
            platform=item.subject.platform,
            library_id=item.subject.library_id,
            classification=cast(GroupClassification, item.member.classification),
            similarity_score=item.member.similarity_score,
            match_method=cast(MatchMethod, item.member.match_method),
            matched_creative_id=item.member.matched_creative_id,
            hamming_distance=item.member.hamming_distance,
            is_representative=item.member.is_representative,
            evidence=item.member.evidence,
            reason_codes=tuple(item.member.evidence.get("reason_codes", ())),
        )
        for item in detail.members
    )
    return CreativeGroupSnapshot(
        group_id=grp.id,
        group_key=grp.group_key,
        representative_advertisement_id=(
            grp.representative_advertisement_id
            or detail.members[0].member.advertisement_id
        ),
        media_type=cast(MediaKind, grp.media_type),
        classification=cast(GroupClassification, grp.classification),
        algorithm_version=grp.algorithm_version,
        matching_evidence=grp.matching_evidence,
        representative_sha256=grp.representative_sha256,
        representative_perceptual_hash=grp.representative_perceptual_hash,
        representative_perceptual_hash_algorithm=(
            grp.representative_perceptual_hash_algorithm
        ),
        confidence_score=grp.confidence_score,
        members=members_out,
        statistics=stats,
    )


def _to_group_history_snapshots(
    *,
    groups: Sequence[CreativeGroupSnapshot],
    group_ids_by_key: dict[str, UUID],
    neighborhood_rows: Sequence[StoredAdvertisementSubject],
    evaluated_at: datetime,
) -> list[CreativeGroupSnapshotUpsert]:
    subject_by_id = {row.id: row for row in neighborhood_rows}
    snap_date = evaluated_at.astimezone(UTC).date()
    snapshots: list[CreativeGroupSnapshotUpsert] = []
    for grp in groups:
        gid = group_ids_by_key.get(grp.group_key)
        if gid is None or len(grp.members) < 2:
            continue
        members: list[CreativeGroupSnapshotMemberInput] = []
        sig_members: list[tuple[str, str, str, str]] = []
        for m in sorted(grp.members, key=lambda item: item.advertisement_id):
            subj = subject_by_id.get(m.advertisement_id)
            ad_status = subj.status if subj is not None else "unknown"
            ad_platform = subj.platform if subj is not None else m.platform
            ad_page_id = subj.page_id if subj is not None else None
            members.append(
                CreativeGroupSnapshotMemberInput(
                    advertisement_id=m.advertisement_id,
                    classification=m.classification,
                    match_method=m.match_method,
                    ad_status=ad_status,
                    platform=ad_platform,
                    page_id=ad_page_id,
                    is_representative=m.is_representative,
                )
            )
            sig_members.append(
                (str(m.advertisement_id), m.classification, m.match_method, ad_status)
            )

        fp_payload = {
            "observed_group_id": str(gid),
            "group_key": grp.group_key,
            "algorithm_version": grp.algorithm_version,
            "classification": grp.classification,
            "media_type": grp.media_type,
            "members": sig_members,
        }
        state_fp = hashlib.sha256(
            json.dumps(fp_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        snapshots.append(
            CreativeGroupSnapshotUpsert(
                observed_group_id=gid,
                group_key=grp.group_key,
                algorithm_version=grp.algorithm_version,
                classification=grp.classification,
                media_type=grp.media_type,
                representative_advertisement_id=grp.representative_advertisement_id,
                snapshot_date=snap_date,
                observed_at=evaluated_at,
                matching_evidence=grp.matching_evidence,
                state_fingerprint=state_fp,
                members=tuple(members),
            )
        )
    return snapshots
