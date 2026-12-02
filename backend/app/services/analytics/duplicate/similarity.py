"""Visual and textual similarity evaluators for duplicate detection (heuristic v1)."""

from __future__ import annotations

import re

from backend.app.services.analytics.duplicate.fingerprint import (
    are_algorithms_compatible,
    have_compatible_media_type,
    validate_creative_fingerprint,
)
from backend.app.services.analytics.duplicate.schemas import (
    AdvertisementDuplicateSubject,
    DuplicateClassification,
    DuplicateDetectionConfig,
    MatchMethod,
    PairwiseCreativeEvidence,
    PairwiseDuplicateComparison,
    ValidatedCreativeFingerprint,
)
from backend.app.services.matching.text import text_similarity
from backend.app.services.media.fingerprint import hamming_distance
from backend.app.utils.text_normalization import normalize_search_text

# Common generic promo/CTA phrases in Vietnamese and English stripped before
# measuring non-boilerplate ad copy overlap. Sorted longest-first when matched.
_GENERIC_PHRASES: tuple[str, ...] = (
    "mien phi van chuyen toan quoc",
    "giao hang mien phi toan quoc",
    "cam ket chinh hang",
    "mien phi van chuyen",
    "giao hang toan quoc",
    "nhan hang kiem tra",
    "giam gia cuc soc",
    "freeship toan quoc",
    "uu dai hom nay",
    "hang chinh hang",
    "mien phi ship",
    "dat hang ngay",
    "lien he ngay",
    "inbox ngay",
    "tu van ngay",
    "mua ngay",
    "xem them",
    "flash sale",
    "learn more",
    "order now",
    "shop now",
    "sign up",
    "buy now",
    "freeship",
    "khuyen mai",
    "giam gia",
    "lien he",
    "inbox",
)
_GENERIC_PHRASE_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(p) for p in _GENERIC_PHRASES) + r")\b"
)


def strip_generic_cta_and_boilerplate(raw: str | None) -> str:
    """Normalize text and strip common promo/CTA filler while preserving product words."""

    normalized = normalize_search_text(raw)
    if not normalized:
        return ""
    stripped = _GENERIC_PHRASE_RE.sub(" ", normalized)
    return " ".join(stripped.split())


def _has_aspect_ratio_conflict(
    left: ValidatedCreativeFingerprint,
    right: ValidatedCreativeFingerprint,
    *,
    max_deviation: float,
) -> bool:
    if (
        left.width is None
        or left.height is None
        or right.width is None
        or right.height is None
    ):
        return False
    left_ratio = left.width / left.height
    right_ratio = right.width / right.height
    largest = max(left_ratio, right_ratio)
    if largest <= 0:
        return False
    return abs(left_ratio - right_ratio) / largest > max_deviation


def _has_duration_conflict(
    left: ValidatedCreativeFingerprint,
    right: ValidatedCreativeFingerprint,
) -> bool:
    if left.duration_seconds is None or right.duration_seconds is None:
        return False
    largest = max(left.duration_seconds, right.duration_seconds)
    return abs(left.duration_seconds - right.duration_seconds) > max(2.0, 0.25 * largest)


def compare_validated_creatives(
    left: ValidatedCreativeFingerprint,
    right: ValidatedCreativeFingerprint,
    *,
    config: DuplicateDetectionConfig,
) -> tuple[DuplicateClassification, MatchMethod, float | None, int | None, list[str]]:
    """Compare two validated creatives strictly avoiding URL/metadata false positives."""

    reasons: list[str] = [*left.validation_notes, *right.validation_notes]

    # 1. Byte-identical SHA-256 verification.
    if left.sha256 is not None and left.sha256 == right.sha256:
        if not have_compatible_media_type(left, right):
            reasons.append("MEDIA_TYPE_CONFLICT_FOR_SHA256")
            return ("NOT_DUPLICATE", "unavailable", 0.0, None, reasons)
        return ("EXACT_CREATIVE", "sha256", 100.0, None, [*reasons, "SHA256_EXACT_MATCH"])

    # 2. Provider-scoped creative ID (only within same source provider, zero conflict).
    if (
        left.provider_creative_id is not None
        and left.provider_creative_id == right.provider_creative_id
        and left.source_provider == right.source_provider
    ):
        if left.media_type == "unknown" or right.media_type == "unknown" or left.media_type != right.media_type:
            reasons.append("PROVIDER_CREATIVE_ID_MEDIA_MISMATCH")
        elif left.sha256 is not None and right.sha256 is not None and left.sha256 != right.sha256:
            reasons.append("CONFLICTING_SHA256_FOR_CREATIVE_ID")
        elif _has_aspect_ratio_conflict(
            left, right, max_deviation=config.max_aspect_ratio_deviation
        ):
            reasons.append("CONFLICTING_DIMENSIONS_FOR_CREATIVE_ID")
        elif _has_duration_conflict(left, right):
            reasons.append("CONFLICTING_DURATION_FOR_CREATIVE_ID")
        else:
            return (
                "EXACT_CREATIVE",
                "provider_creative_id",
                100.0,
                None,
                [*reasons, "PROVIDER_SCOPED_CREATIVE_ID_MATCH"],
            )

    # 3. Compatible perceptual dHash64 comparison with collision & entropy guards.
    if left.perceptual_hash is not None and right.perceptual_hash is not None:
        if not are_algorithms_compatible(left, right):
            reasons.append("INCOMPATIBLE_HASH_ALGORITHM_OR_MEDIA_TYPE")
        elif left.is_phash_low_entropy or right.is_phash_low_entropy:
            reasons.append("DEGENERATE_LOW_ENTROPY_HASH")
        else:
            dist = hamming_distance(left.perceptual_hash, right.perceptual_hash)
            if dist <= config.dhash_max_distance:
                if _has_aspect_ratio_conflict(
                    left, right, max_deviation=config.max_aspect_ratio_deviation
                ):
                    reasons.append("HASH_COLLISION_ASPECT_MISMATCH")
                    return ("NOT_DUPLICATE", "unavailable", 0.0, dist, reasons)

                score = round(100.0 * (1.0 - dist / 64.0), 4)
                method: MatchMethod = (
                    "video_frame_dhash64" if left.media_type == "video" else "dhash64"
                )
                extra_reasons = list(reasons)
                if left.media_type == "video":
                    extra_reasons.append("PARTIAL_VIDEO_FRAME_SIMILARITY")
                elif dist == 0 and left.sha256 != right.sha256:
                    extra_reasons.append("RESIZED_OR_REENCODED_IMAGE")
                else:
                    extra_reasons.append("PERCEPTUAL_HASH_WITHIN_THRESHOLD")
                return ("NEAR_DUPLICATE_CREATIVE", method, score, dist, extra_reasons)

            score = round(100.0 * (1.0 - dist / 64.0), 4)
            return (
                "NOT_DUPLICATE",
                "video_frame_dhash64" if left.media_type == "video" else "dhash64",
                score,
                dist,
                [*reasons, "PERCEPTUAL_HASH_DISTANCE_EXCEEDED"],
            )

    if left.sha256 is not None and right.sha256 is not None and left.sha256 != right.sha256:
        reasons.append("DISTINCT_SHA256")
        return ("NOT_DUPLICATE", "sha256", 0.0, None, reasons)

    return ("INSUFFICIENT_EVIDENCE", "unavailable", None, None, reasons)


def _evaluate_text_content_similarity(
    left: AdvertisementDuplicateSubject,
    right: AdvertisementDuplicateSubject,
    *,
    config: DuplicateDetectionConfig,
) -> tuple[bool, float | None, list[str]]:
    reasons: list[str] = []

    l_title = strip_generic_cta_and_boilerplate(left.title)
    r_title = strip_generic_cta_and_boilerplate(right.title)
    l_body = strip_generic_cta_and_boilerplate(left.body)
    r_body = strip_generic_cta_and_boilerplate(right.body)
    l_desc = strip_generic_cta_and_boilerplate(left.description)
    r_desc = strip_generic_cta_and_boilerplate(right.description)

    title_sim = text_similarity(l_title, r_title)
    # Guard against merging two distinct products that merely reuse generic ad copy.
    if (
        len(l_title.split()) >= 2
        and len(r_title.split()) >= 2
        and title_sim is not None
        and title_sim < 25.0
    ):
        return (False, title_sim, ["CAPTION_TEMPLATE_ONLY_TITLE_CONFLICT"])

    l_combined = " ".join(part for part in (l_title, l_body, l_desc) if part)
    r_combined = " ".join(part for part in (r_title, r_body, r_desc) if part)
    l_tokens = set(l_combined.split())
    r_tokens = set(r_combined.split())
    shared_tokens = l_tokens & r_tokens
    if not l_tokens or not r_tokens:
        return (False, None, ["NO_INFORMATIVE_AD_TEXT"])

    body_sim = text_similarity(l_body, r_body)
    combined_sim = text_similarity(l_combined, r_combined)
    candidates = [s for s in (title_sim, body_sim, combined_sim) if s is not None]
    best_sim = max(candidates) if candidates else None

    if len(shared_tokens) < config.min_informative_shared_tokens:
        reasons.append("TOO_FEW_INFORMATIVE_SHARED_TOKENS")
        return (False, best_sim, reasons)

    if best_sim is not None and best_sim >= config.content_similarity_threshold:
        reasons.append("INFORMATIVE_AD_TEXT_MATCH")
        return (True, round(best_sim, 4), reasons)

    reasons.append("AD_TEXT_BELOW_THRESHOLD")
    return (False, None if best_sim is None else round(best_sim, 4), reasons)


def compare_advertisement_pair(
    left: AdvertisementDuplicateSubject,
    right: AdvertisementDuplicateSubject,
    *,
    config: DuplicateDetectionConfig | None = None,
) -> PairwiseDuplicateComparison:
    """Compare two advertisements cleanly separating identity, creative, and text signals."""

    cfg = config or DuplicateDetectionConfig()
    shared_fanpage = (
        left.page_id is not None
        and right.page_id is not None
        and left.platform == right.platform
        and left.page_id == right.page_id
    )
    shared_domain = bool(set(left.verified_domains) & set(right.verified_domains))

    # Identity equality: same platform + library_id across providers is ONE ad.
    if left.platform == right.platform and left.library_id == right.library_id:
        evidence = PairwiseCreativeEvidence(
            classification="SAME_ADVERTISEMENT",
            creative_classification="SAME_ADVERTISEMENT",
            match_method="identity",
            similarity_score=100.0,
            shared_fanpage=shared_fanpage,
            shared_verified_domain=shared_domain,
            reason_codes=("SAME_PLATFORM_AND_LIBRARY_ID",),
            algorithm_version=cfg.algorithm_version,
        )
        return PairwiseDuplicateComparison(
            left_advertisement_id=left.advertisement_id,
            left_platform=left.platform,
            left_library_id=left.library_id,
            right_advertisement_id=right.advertisement_id,
            right_platform=right.platform,
            right_library_id=right.library_id,
            evidence=evidence,
        )

    left_creatives = [validate_creative_fingerprint(c) for c in left.creatives]
    right_creatives = [validate_creative_fingerprint(c) for c in right.creatives]

    best_rank = -1
    best_creative_class: DuplicateClassification = "INSUFFICIENT_EVIDENCE"
    best_method: MatchMethod = "unavailable"
    best_score: float | None = None
    best_dist: int | None = None
    best_left_cid = None
    best_right_cid = None
    best_reasons: list[str] = []

    priority_map: dict[DuplicateClassification, int] = {
        "EXACT_CREATIVE": 4,
        "NEAR_DUPLICATE_CREATIVE": 3,
        "NOT_DUPLICATE": 2,
        "INSUFFICIENT_EVIDENCE": 1,
    }

    if not left_creatives or not right_creatives:
        best_reasons.append("MISSING_CREATIVE_RECORDS")
    else:
        for vc_l in left_creatives:
            for vc_r in right_creatives:
                cls_val, method, score, dist, reasons = compare_validated_creatives(
                    vc_l, vc_r, config=cfg
                )
                rank = priority_map.get(cls_val, 0)
                score_val = -1.0 if score is None else score
                best_score_val = -1.0 if best_score is None else best_score
                if rank > best_rank or (rank == best_rank and score_val > best_score_val):
                    best_rank = rank
                    best_creative_class = cls_val
                    best_method = method
                    best_score = score
                    best_dist = dist
                    best_left_cid = vc_l.creative_id
                    best_right_cid = vc_r.creative_id
                    best_reasons = reasons

    text_similar, text_score, text_reasons = _evaluate_text_content_similarity(
        left, right, config=cfg
    )

    reasons_out: list[str] = [*best_reasons, *text_reasons]
    if shared_fanpage:
        reasons_out.append("SHARED_FANPAGE_CORROBORATING_ONLY")
    if shared_domain:
        reasons_out.append("SHARED_VERIFIED_DOMAIN_CORROBORATING_ONLY")

    final_class: DuplicateClassification
    final_method: MatchMethod = best_method
    final_score = best_score

    if best_creative_class in {"EXACT_CREATIVE", "NEAR_DUPLICATE_CREATIVE"}:
        final_class = best_creative_class
    elif text_similar:
        final_class = "SIMILAR_AD_CONTENT"
        final_method = "text_content"
        final_score = text_score
        if best_creative_class == "NOT_DUPLICATE":
            reasons_out.append("DIFFERENT_MEDIA_SIMILAR_TEXT")
    elif best_creative_class == "NOT_DUPLICATE":
        final_class = "NOT_DUPLICATE"
    else:
        final_class = "INSUFFICIENT_EVIDENCE"

    evidence = PairwiseCreativeEvidence(
        classification=final_class,
        creative_classification=best_creative_class,
        match_method=final_method,
        similarity_score=final_score,
        content_similarity_score=text_score,
        hamming_distance=best_dist,
        left_creative_id=best_left_cid,
        right_creative_id=best_right_cid,
        shared_fanpage=shared_fanpage,
        shared_verified_domain=shared_domain,
        reason_codes=tuple(dict.fromkeys(reasons_out)),
        algorithm_version=cfg.algorithm_version,
    )
    return PairwiseDuplicateComparison(
        left_advertisement_id=left.advertisement_id,
        left_platform=left.platform,
        left_library_id=left.library_id,
        right_advertisement_id=right.advertisement_id,
        right_platform=right.platform,
        right_library_id=right.library_id,
        evidence=evidence,
    )
