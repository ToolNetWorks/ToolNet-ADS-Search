"""Deterministic, anti-transitive creative clustering and statistics builder."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from backend.app.services.analytics.duplicate.fingerprint import (
    are_algorithms_compatible,
    have_compatible_media_type,
    validate_creative_fingerprint,
)
from backend.app.services.analytics.duplicate.schemas import (
    AdvertisementDuplicateSubject,
    ClusterMemberAssignment,
    CompletenessStatus,
    CreativeGroupSnapshot,
    DuplicateDetectionConfig,
    DuplicateEvidenceStatus,
    DuplicateGroupStatistics,
    GroupClassification,
    MatchMethod,
    MediaKind,
    ValidatedCreativeFingerprint,
)
from backend.app.services.analytics.duplicate.similarity import (
    compare_advertisement_pair,
    compare_validated_creatives,
    strip_generic_cta_and_boilerplate,
)
from backend.app.services.media.fingerprint import hamming_distance

_STOP_BUCKET_RATIO = 0.6


@dataclass
class _PreparedAd:
    subject: AdvertisementDuplicateSubject
    creatives: tuple[ValidatedCreativeFingerprint, ...]
    sha_keys: tuple[tuple[str, str], ...]
    provider_cid_keys: tuple[tuple[str, str, str], ...]
    informative_tokens: frozenset[str]
    content_digest: str | None
    has_usable_creative_fp: bool
    has_missing_fingerprint: bool


@dataclass
class _MemberDraft:
    prep: _PreparedAd
    classification: GroupClassification
    similarity_score: float | None
    match_method: MatchMethod
    matched_creative_id: UUID | None
    hamming_distance: int | None
    reason_codes: tuple[str, ...]


@dataclass
class _ClusterDraft:
    classification: GroupClassification
    group_key: str
    media_type: MediaKind
    rep_sha256: str | None
    rep_phash: str | None
    rep_phash_algo: str | None
    rep_creative: ValidatedCreativeFingerprint | None
    members: list[_MemberDraft] = field(default_factory=list)
    member_hashes: list[ValidatedCreativeFingerprint] = field(default_factory=list)
    ad_ids: set[UUID] = field(default_factory=set)


@dataclass(frozen=True)
class ClusteringOutcome:
    """In-memory deterministic clustering output with per-ad status accounting."""

    groups: tuple[CreativeGroupSnapshot, ...]
    ad_statuses: dict[UUID, DuplicateEvidenceStatus]
    candidate_comparisons: int
    unique_ad_count: int
    insufficient_evidence_count: int


def _prepare_subjects(
    subjects: Sequence[AdvertisementDuplicateSubject],
) -> list[_PreparedAd]:
    by_identity: dict[tuple[str, str], AdvertisementDuplicateSubject] = {}
    for subj in subjects:
        key = (subj.platform, subj.library_id)
        existing = by_identity.get(key)
        if existing is None:
            by_identity[key] = subj
            continue
        merged_creatives = tuple(
            {
                (
                    c.source_provider,
                    c.provider_creative_id or "",
                    c.sha256 or "",
                    c.perceptual_hash or "",
                    c.media_type,
                ): c
                for c in (*existing.creatives, *subj.creatives)
            }.values()
        )
        by_identity[key] = existing.model_copy(
            update={
                "first_seen_at": min(existing.first_seen_at, subj.first_seen_at),
                "last_seen_at": max(existing.last_seen_at, subj.last_seen_at),
                "providers": tuple(sorted(set(existing.providers) | set(subj.providers))),
                "verified_domains": tuple(
                    sorted(set(existing.verified_domains) | set(subj.verified_domains))
                ),
                "creatives": merged_creatives,
            }
        )

    prepared: list[_PreparedAd] = []
    for subj in by_identity.values():
        validated = tuple(validate_creative_fingerprint(c) for c in subj.creatives)
        sha_keys = tuple(
            sorted(
                {
                    (c.media_type, c.sha256)
                    for c in validated
                    if c.sha256 is not None
                }
            )
        )
        pcid_keys = tuple(
            sorted(
                {
                    (c.source_provider, c.media_type, c.provider_creative_id)
                    for c in validated
                    if c.provider_creative_id is not None and c.media_type != "unknown"
                }
            )
        )
        text_parts = [
            strip_generic_cta_and_boilerplate(t)
            for t in (subj.title, subj.body, subj.description)
        ]
        combined_norm = " ".join(part for part in text_parts if part)
        tokens = frozenset(combined_norm.split())
        digest = (
            hashlib.sha256(combined_norm.encode("utf-8")).hexdigest()
            if combined_norm
            else None
        )
        has_usable = any(
            c.has_usable_visual_hash or c.provider_creative_id is not None
            for c in validated
        )
        has_missing = not validated or any(
            not c.has_usable_visual_hash for c in validated
        )
        prepared.append(
            _PreparedAd(
                subject=subj,
                creatives=validated,
                sha_keys=sha_keys,
                provider_cid_keys=pcid_keys,
                informative_tokens=tokens,
                content_digest=digest,
                has_usable_creative_fp=has_usable,
                has_missing_fingerprint=has_missing,
            )
        )

    prepared.sort(
        key=lambda item: (
            0 if item.sha_keys else 1,
            0 if any(c.has_usable_visual_hash for c in item.creatives) else 1,
            item.subject.first_seen_at.astimezone(UTC),
            item.subject.platform,
            item.subject.library_id,
        )
    )
    return prepared


def cluster_advertisements(
    subjects: Sequence[AdvertisementDuplicateSubject],
    *,
    config: DuplicateDetectionConfig | None = None,
    evaluated_at: datetime | None = None,
    observed_scope: str = "authorized_local_warehouse",
) -> ClusteringOutcome:
    """Group authorized advertisements with bounded anti-transitive clustering."""

    cfg = config or DuplicateDetectionConfig()
    now_utc = (evaluated_at or datetime.now(UTC)).astimezone(UTC)
    prepared = _prepare_subjects(subjects)
    if not prepared:
        return ClusteringOutcome(
            groups=(),
            ad_statuses={},
            candidate_comparisons=0,
            unique_ad_count=0,
            insufficient_evidence_count=0,
        )

    comparisons = 0
    clusters: list[_ClusterDraft] = []
    assigned_ad_ids: set[UUID] = set()

    # Phase 1A: Exact SHA-256 equivalence cliques (only compatible media types).
    sha_buckets: dict[tuple[str, str], list[_PreparedAd]] = defaultdict(list)
    for item in prepared:
        for media_type, sha_val in item.sha_keys:
            sha_buckets[(media_type, sha_val)].append(item)

    for (media_type, sha_val), items in sorted(sha_buckets.items()):
        unassigned = [it for it in items if it.subject.advertisement_id not in assigned_ad_ids]
        if len(unassigned) < 2:
            continue
        rep_creative = next(
            (c for c in unassigned[0].creatives if c.sha256 == sha_val),
            None,
        )
        draft = _ClusterDraft(
            classification="EXACT_CREATIVE",
            group_key=f"sha256:{media_type}:{sha_val}",
            media_type=_to_media_kind(media_type),
            rep_sha256=sha_val,
            rep_phash=rep_creative.perceptual_hash if rep_creative else None,
            rep_phash_algo=(
                rep_creative.perceptual_hash_algorithm if rep_creative else None
            ),
            rep_creative=rep_creative,
        )
        for idx, member in enumerate(unassigned):
            comparisons += 1
            matched_c = next((c for c in member.creatives if c.sha256 == sha_val), None)
            if (
                idx > 0
                and rep_creative is not None
                and matched_c is not None
                and not have_compatible_media_type(rep_creative, matched_c)
            ):
                continue
            draft.members.append(
                _MemberDraft(
                    prep=member,
                    classification="EXACT_CREATIVE",
                    similarity_score=100.0,
                    match_method="sha256",
                    matched_creative_id=matched_c.creative_id if matched_c else None,
                    hamming_distance=None,
                    reason_codes=("SHA256_EXACT_MATCH",),
                )
            )
            draft.ad_ids.add(member.subject.advertisement_id)
            assigned_ad_ids.add(member.subject.advertisement_id)
            for vc in member.creatives:
                if vc.is_phash_compatible and not vc.is_phash_low_entropy:
                    draft.member_hashes.append(vc)
        if len(draft.members) >= 2:
            clusters.append(draft)
        else:
            assigned_ad_ids.difference_update(draft.ad_ids)

    # Phase 1B: Provider-scoped Creative ID exact cliques (contradictions rejected).
    pcid_buckets: dict[tuple[str, str, str], list[_PreparedAd]] = defaultdict(list)
    for item in prepared:
        if item.subject.advertisement_id in assigned_ad_ids:
            continue
        for p_key in item.provider_cid_keys:
            pcid_buckets[p_key].append(item)

    for (provider, media_type, pcid), items in sorted(pcid_buckets.items()):
        unassigned = [it for it in items if it.subject.advertisement_id not in assigned_ad_ids]
        if len(unassigned) < 2:
            continue
        anchor = unassigned[0]
        anchor_c = next(
            (
                c
                for c in anchor.creatives
                if c.source_provider == provider
                and c.media_type == media_type
                and c.provider_creative_id == pcid
            ),
            None,
        )
        if anchor_c is None:
            continue
        pcid_digest = hashlib.sha256(pcid.encode("utf-8")).hexdigest()[:32]
        draft = _ClusterDraft(
            classification="EXACT_CREATIVE",
            group_key=f"pcid:{provider}:{media_type}:{pcid_digest}",
            media_type=_to_media_kind(media_type),
            rep_sha256=anchor_c.sha256,
            rep_phash=anchor_c.perceptual_hash,
            rep_phash_algo=anchor_c.perceptual_hash_algorithm,
            rep_creative=anchor_c,
        )
        for member in unassigned:
            cand_c = next(
                (
                    c
                    for c in member.creatives
                    if c.source_provider == provider
                    and c.media_type == media_type
                    and c.provider_creative_id == pcid
                ),
                None,
            )
            if cand_c is None:
                continue
            comparisons += 1
            cls_val, method, score, _, reasons = compare_validated_creatives(
                anchor_c, cand_c, config=cfg
            )
            if member is not anchor and cls_val != "EXACT_CREATIVE":
                continue
            draft.members.append(
                _MemberDraft(
                    prep=member,
                    classification="EXACT_CREATIVE",
                    similarity_score=score or 100.0,
                    match_method=method if method != "unavailable" else "provider_creative_id",
                    matched_creative_id=cand_c.creative_id,
                    hamming_distance=None,
                    reason_codes=tuple(dict.fromkeys(reasons)),
                )
            )
            draft.ad_ids.add(member.subject.advertisement_id)
        if len(draft.members) >= 2:
            assigned_ad_ids.update(draft.ad_ids)
            for m in draft.members:
                for vc in m.prep.creatives:
                    if vc.is_phash_compatible and not vc.is_phash_low_entropy:
                        draft.member_hashes.append(vc)
            clusters.append(draft)

    # Phase 2: Anti-transitive Perceptual Hash clustering using multi-index 7-band lookup.
    # First index compatible creatives from existing EXACT groups (e.g. resized cousin joining an exact SHA clique).
    band_index: dict[tuple[str, int], list[int]] = defaultdict(list)
    visual_clusters: list[_ClusterDraft] = list(clusters)

    for c_idx, vc_cluster in enumerate(visual_clusters):
        for vh in vc_cluster.member_hashes:
            if vh.media_type != "unknown" and vh.phash_bands:
                for band in vh.phash_bands:
                    band_index[(vh.media_type, band)].append(c_idx)

    for item in prepared:
        if item.subject.advertisement_id in assigned_ad_ids:
            continue
        usable_hashes = [
            vc
            for vc in item.creatives
            if vc.media_type != "unknown"
            and vc.is_phash_compatible
            and not vc.is_phash_low_entropy
            and vc.phash_bands
        ]
        if not usable_hashes:
            continue

        candidate_cluster_ids: set[int] = set()
        for vh in usable_hashes:
            for band in vh.phash_bands:
                for cid in band_index.get((vh.media_type, band), ()):
                    candidate_cluster_ids.add(cid)

        best_match: tuple[float, int, int, ValidatedCreativeFingerprint, ValidatedCreativeFingerprint, MatchMethod, list[str]] | None = None
        for cid in sorted(candidate_cluster_ids):
            target_cluster = visual_clusters[cid]
            matched_tuple, added_comps = _evaluate_cluster_diameter_fit(
                item_hashes=usable_hashes,
                cluster=target_cluster,
                config=cfg,
            )
            comparisons += added_comps
            if matched_tuple is None:
                continue
            score, dist, left_vh, right_vh, method, reasons = matched_tuple
            if best_match is None or score > best_match[0] or (
                score == best_match[0] and dist < best_match[1]
            ):
                best_match = (score, dist, cid, left_vh, right_vh, method, reasons)

        if best_match is not None:
            score, dist, cid, matched_vh, _, method, reasons = best_match
            target = visual_clusters[cid]
            target.members.append(
                _MemberDraft(
                    prep=item,
                    classification="NEAR_DUPLICATE_CREATIVE",
                    similarity_score=score,
                    match_method=method,
                    matched_creative_id=matched_vh.creative_id,
                    hamming_distance=dist,
                    reason_codes=tuple(dict.fromkeys(reasons)),
                )
            )
            target.ad_ids.add(item.subject.advertisement_id)
            assigned_ad_ids.add(item.subject.advertisement_id)
            for vh in usable_hashes:
                target.member_hashes.append(vh)
                for band in vh.phash_bands:
                    if cid not in band_index[(vh.media_type, band)]:
                        band_index[(vh.media_type, band)].append(cid)
            continue

        # Start a bounded candidate anchor cluster (pruned below if < 2 members).
        anchor_vh = usable_hashes[0]
        assert anchor_vh.perceptual_hash is not None
        lib_digest = hashlib.sha256(item.subject.library_id.encode("utf-8")).hexdigest()[:16]
        new_cid = len(visual_clusters)
        new_draft = _ClusterDraft(
            classification="NEAR_DUPLICATE_CREATIVE",
            group_key=(
                f"near:{anchor_vh.media_type}:{anchor_vh.perceptual_hash}:"
                f"{item.subject.platform}:{lib_digest}"
            ),
            media_type=_to_media_kind(anchor_vh.media_type),
            rep_sha256=anchor_vh.sha256,
            rep_phash=anchor_vh.perceptual_hash,
            rep_phash_algo=anchor_vh.perceptual_hash_algorithm,
            rep_creative=anchor_vh,
            members=[
                _MemberDraft(
                    prep=item,
                    classification="NEAR_DUPLICATE_CREATIVE",
                    similarity_score=100.0,
                    match_method=(
                        "video_frame_dhash64"
                        if anchor_vh.media_type == "video"
                        else "dhash64"
                    ),
                    matched_creative_id=anchor_vh.creative_id,
                    hamming_distance=0,
                    reason_codes=("CLUSTER_REPRESENTATIVE",),
                )
            ],
            member_hashes=list(usable_hashes),
            ad_ids={item.subject.advertisement_id},
        )
        visual_clusters.append(new_draft)
        for vh in usable_hashes:
            for band in vh.phash_bands:
                band_index[(vh.media_type, band)].append(new_cid)

    final_clusters: list[_ClusterDraft] = []
    assigned_ad_ids.clear()
    for draft in visual_clusters:
        if len(draft.members) >= 2:
            final_clusters.append(draft)
            assigned_ad_ids.update(draft.ad_ids)

    # Phase 3: Text-content clustering (never bridges visual clusters; anti-transitive).
    if cfg.allow_text_only_clustering:
        remaining = [
            it
            for it in prepared
            if it.subject.advertisement_id not in assigned_ad_ids
            and len(it.informative_tokens) >= cfg.min_informative_shared_tokens
        ]
        token_freq: dict[str, int] = defaultdict(int)
        for it in remaining:
            for tok in it.informative_tokens:
                token_freq[tok] += 1
        max_common = max(3, int(len(remaining) * _STOP_BUCKET_RATIO))
        content_buckets: dict[str, list[int]] = defaultdict(list)
        content_clusters: list[_ClusterDraft] = []

        for it in remaining:
            rare_tokens = [
                tok
                for tok in it.informative_tokens
                if 2 <= token_freq[tok] <= max_common
            ]
            cand_cids: dict[int, int] = defaultdict(int)
            for tok in rare_tokens:
                for cid in content_buckets.get(tok, ()):
                    cand_cids[cid] += 1

            sorted_cids = [
                cid
                for cid, overlap in sorted(
                    cand_cids.items(), key=lambda pair: (-pair[1], pair[0])
                )
                if overlap >= 2
            ][: cfg.candidate_limit]

            chosen_cid: int | None = None
            chosen_score = 0.0
            chosen_reasons: tuple[str, ...] = ()
            for cid in sorted_cids:
                c_draft = content_clusters[cid]
                ok = True
                scores: list[float] = []
                last_reasons: tuple[str, ...] = ()
                for existing_member in c_draft.members[:32]:
                    comparisons += 1
                    pair = compare_advertisement_pair(
                        it.subject, existing_member.prep.subject, config=cfg
                    )
                    if pair.evidence.classification != "SIMILAR_AD_CONTENT":
                        ok = False
                        break
                    if pair.evidence.content_similarity_score is not None:
                        scores.append(pair.evidence.content_similarity_score)
                    last_reasons = pair.evidence.reason_codes
                if ok and scores:
                    avg_score = round(sum(scores) / len(scores), 4)
                    if avg_score > chosen_score:
                        chosen_score = avg_score
                        chosen_cid = cid
                        chosen_reasons = last_reasons

            if chosen_cid is not None:
                c_draft = content_clusters[chosen_cid]
                c_draft.members.append(
                    _MemberDraft(
                        prep=it,
                        classification="SIMILAR_AD_CONTENT",
                        similarity_score=chosen_score,
                        match_method="text_content",
                        matched_creative_id=None,
                        hamming_distance=None,
                        reason_codes=chosen_reasons,
                    )
                )
                c_draft.ad_ids.add(it.subject.advertisement_id)
                for tok in rare_tokens:
                    if chosen_cid not in content_buckets[tok]:
                        content_buckets[tok].append(chosen_cid)
                continue

            new_cid = len(content_clusters)
            lib_digest = hashlib.sha256(it.subject.library_id.encode("utf-8")).hexdigest()[:16]
            content_digest = (it.content_digest or lib_digest)[:24]
            content_clusters.append(
                _ClusterDraft(
                    classification="SIMILAR_AD_CONTENT",
                    group_key=f"content:{it.subject.platform}:{lib_digest}:{content_digest}",
                    media_type=_infer_group_media_type([_MemberDraft(prep=it, classification="SIMILAR_AD_CONTENT", similarity_score=100.0, match_method="text_content", matched_creative_id=None, hamming_distance=None, reason_codes=())]),
                    rep_sha256=None,
                    rep_phash=None,
                    rep_phash_algo=None,
                    rep_creative=None,
                    members=[
                        _MemberDraft(
                            prep=it,
                            classification="SIMILAR_AD_CONTENT",
                            similarity_score=100.0,
                            match_method="text_content",
                            matched_creative_id=None,
                            hamming_distance=None,
                            reason_codes=("CONTENT_CLUSTER_REPRESENTATIVE",),
                        )
                    ],
                    ad_ids={it.subject.advertisement_id},
                )
            )
            for tok in rare_tokens:
                content_buckets[tok].append(new_cid)

        for c_draft in content_clusters:
            if len(c_draft.members) >= 2:
                c_draft.media_type = _infer_group_media_type(c_draft.members)
                final_clusters.append(c_draft)
                assigned_ad_ids.update(c_draft.ad_ids)

    snapshots = tuple(
        _finalize_group_snapshot(
            draft,
            config=cfg,
            evaluated_at=now_utc,
            observed_scope=observed_scope,
        )
        for draft in final_clusters
    )

    ad_statuses: dict[UUID, DuplicateEvidenceStatus] = {}
    unique_count = 0
    insufficient_count = 0
    for item in prepared:
        ad_id = item.subject.advertisement_id
        if ad_id in assigned_ad_ids:
            ad_statuses[ad_id] = "clustered"
        elif item.has_usable_creative_fp:
            ad_statuses[ad_id] = "evaluated_unique"
            unique_count += 1
        else:
            ad_statuses[ad_id] = "insufficient_evidence"
            insufficient_count += 1

    return ClusteringOutcome(
        groups=snapshots,
        ad_statuses=ad_statuses,
        candidate_comparisons=comparisons,
        unique_ad_count=unique_count,
        insufficient_evidence_count=insufficient_count,
    )


def _evaluate_cluster_diameter_fit(
    *,
    item_hashes: list[ValidatedCreativeFingerprint],
    cluster: _ClusterDraft,
    config: DuplicateDetectionConfig,
) -> tuple[
    tuple[float, int, ValidatedCreativeFingerprint, ValidatedCreativeFingerprint, MatchMethod, list[str]] | None,
    int,
]:
    if not cluster.member_hashes:
        return None, 0

    max_dist = min(config.dhash_max_distance, config.max_cluster_diameter)
    comparisons = 0
    best_candidate: tuple[float, int, ValidatedCreativeFingerprint, ValidatedCreativeFingerprint, MatchMethod, list[str]] | None = None

    anchor_hashes = (
        [cluster.rep_creative]
        if cluster.rep_creative is not None and cluster.rep_creative.is_phash_compatible and not cluster.rep_creative.is_phash_low_entropy
        else cluster.member_hashes[:1]
    )
    anchor_hashes = [h for h in anchor_hashes if h is not None]
    if not anchor_hashes:
        return None, 0

    for item_vh in item_hashes:
        for anchor_vh in anchor_hashes:
            comparisons += 1
            cls_val, method, score, dist, reasons = compare_validated_creatives(
                item_vh, anchor_vh, config=config
            )
            if cls_val not in {"EXACT_CREATIVE", "NEAR_DUPLICATE_CREATIVE"}:
                continue
            eff_dist = 0 if dist is None else dist
            if eff_dist > max_dist:
                continue

            # Anti-transitivity complete-linkage diameter guard against cluster members.
            diameter_ok = True
            worst_dist = eff_dist
            for member_vh in cluster.member_hashes[:32]:
                if not are_algorithms_compatible(item_vh, member_vh):
                    diameter_ok = False
                    break
                assert item_vh.perceptual_hash is not None and member_vh.perceptual_hash is not None
                comparisons += 1
                m_dist = hamming_distance(item_vh.perceptual_hash, member_vh.perceptual_hash)
                if m_dist > max_dist:
                    diameter_ok = False
                    break
                worst_dist = max(worst_dist, m_dist)

            if not diameter_ok:
                continue
            eff_score = score if score is not None else round(100.0 * (1.0 - worst_dist / 64.0), 4)
            if best_candidate is None or eff_score > best_candidate[0]:
                best_candidate = (eff_score, eff_dist, item_vh, anchor_vh, method, reasons)

    return best_candidate, comparisons


def _finalize_group_snapshot(
    draft: _ClusterDraft,
    *,
    config: DuplicateDetectionConfig,
    evaluated_at: datetime,
    observed_scope: str,
) -> CreativeGroupSnapshot:
    cls_priority = {
        "EXACT_CREATIVE": 0,
        "NEAR_DUPLICATE_CREATIVE": 1,
        "SIMILAR_AD_CONTENT": 2,
    }
    ordered_members = sorted(
        draft.members,
        key=lambda m: (
            cls_priority[m.classification],
            0 if m.prep.sha_keys else 1,
            m.prep.subject.first_seen_at.astimezone(UTC),
            m.prep.subject.platform,
            m.prep.subject.library_id,
        ),
    )
    rep = ordered_members[0]
    rep_ad_id = rep.prep.subject.advertisement_id

    members_out = tuple(
        ClusterMemberAssignment(
            advertisement_id=m.prep.subject.advertisement_id,
            platform=m.prep.subject.platform,
            library_id=m.prep.subject.library_id,
            classification=m.classification,
            similarity_score=m.similarity_score,
            match_method=m.match_method,
            matched_creative_id=m.matched_creative_id,
            hamming_distance=m.hamming_distance,
            is_representative=(m.prep.subject.advertisement_id == rep_ad_id),
            evidence={
                "algorithm_version": config.algorithm_version,
                "match_method": m.match_method,
                "reason_codes": list(m.reason_codes),
            },
            reason_codes=m.reason_codes,
        )
        for m in ordered_members
    )

    stats = build_group_statistics(
        subjects=[m.prep.subject for m in ordered_members],
        member_classifications=[m.classification for m in ordered_members],
        missing_fingerprint_flags=[m.prep.has_missing_fingerprint for m in ordered_members],
        grouping_method=draft.classification.lower(),
        algorithm_version=config.algorithm_version,
        evaluated_at=evaluated_at,
        observed_scope=observed_scope,
    )
    scores = [m.similarity_score for m in ordered_members if m.similarity_score is not None]
    confidence_score = round(sum(scores) / len(scores), 4) if scores else None

    return CreativeGroupSnapshot(
        group_key=draft.group_key,
        representative_advertisement_id=rep_ad_id,
        media_type=draft.media_type,
        classification=draft.classification,
        algorithm_version=config.algorithm_version,
        matching_evidence={
            "algorithm_version": config.algorithm_version,
            "classification": draft.classification,
            "dhash_max_distance": config.dhash_max_distance,
            "max_cluster_diameter": config.max_cluster_diameter,
            "content_similarity_threshold": config.content_similarity_threshold,
            "completeness_status": stats.completeness_status,
        },
        representative_sha256=draft.rep_sha256,
        representative_perceptual_hash=draft.rep_phash,
        representative_perceptual_hash_algorithm=draft.rep_phash_algo,
        confidence_score=confidence_score,
        members=members_out,
        statistics=stats,
    )


def build_group_statistics(
    *,
    subjects: Sequence[AdvertisementDuplicateSubject],
    member_classifications: Sequence[GroupClassification],
    missing_fingerprint_flags: Sequence[bool],
    grouping_method: str,
    algorithm_version: str,
    evaluated_at: datetime,
    observed_scope: str,
) -> DuplicateGroupStatistics:
    """Compute observed identity-deduplicated statistics without fake zeroes."""

    unique_count = len(subjects)
    active = sum(1 for s in subjects if s.status == "active")
    stopped = sum(1 for s in subjects if s.status in {"inactive", "paused"})
    unknown = sum(1 for s in subjects if s.status == "unknown")
    exact_count = sum(1 for c in member_classifications if c == "EXACT_CREATIVE")
    similar_count = sum(
        1 for c in member_classifications if c == "NEAR_DUPLICATE_CREATIVE"
    )
    distinct_fanpages = len(
        {(s.platform, s.page_id) for s in subjects if s.page_id is not None}
    )
    missing_fp_count = sum(1 for flag in missing_fingerprint_flags if flag)

    completeness: CompletenessStatus
    if missing_fp_count == 0 and unique_count > 0:
        completeness = "complete_observed"
    elif missing_fp_count < unique_count:
        completeness = "partial_missing_fingerprints"
    else:
        completeness = "insufficient_evidence"

    # When zero usable visual/creative evidence exists across an unverified singleton,
    # never fabricate duplicate_ad_count = 0.
    duplicate_ad_count: int | None = (
        None
        if unique_count == 0 or (unique_count == 1 and completeness == "insufficient_evidence")
        else max(0, unique_count - 1)
    )

    first_seen = (
        min(s.first_seen_at for s in subjects) if subjects else evaluated_at
    )
    last_seen = (
        max(s.last_seen_at for s in subjects) if subjects else evaluated_at
    )
    return DuplicateGroupStatistics(
        group_ad_count=unique_count,
        duplicate_ad_count=duplicate_ad_count,
        active_ad_count=active,
        stopped_ad_count=stopped,
        unknown_status_count=unknown,
        exact_creative_count=exact_count,
        similar_creative_count=similar_count,
        distinct_fanpage_count=distinct_fanpages,
        missing_fingerprint_count=missing_fp_count,
        first_seen_at=first_seen,
        last_seen_at=last_seen,
        computed_at=evaluated_at,
        observed_scope=observed_scope,
        grouping_method=grouping_method,
        algorithm_version=algorithm_version,
        completeness_status=completeness,
    )


def _to_media_kind(value: str) -> MediaKind:
    if value in {"image", "video", "mixed"}:
        return value  # type: ignore[return-value]
    return "unknown"


def _infer_group_media_type(members: Sequence[_MemberDraft]) -> MediaKind:
    types = {
        c.media_type
        for m in members
        for c in m.prep.creatives
        if c.media_type in {"image", "video"}
    }
    if not types:
        return "unknown"
    if len(types) > 1:
        return "mixed"
    return next(iter(types))  # type: ignore[return-value]
