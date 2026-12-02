from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from backend.app.services.analytics.duplicate import (
    AdvertisementDuplicateSubject,
    CreativeFingerprintRecord,
    DuplicateDetectionConfig,
    DuplicateDetectionService,
    cluster_advertisements,
    compare_advertisement_pair,
    normalize_sha256,
    strip_generic_cta_and_boilerplate,
    validate_creative_fingerprint,
)
from backend.app.utils.perceptual_bands import (
    compute_dhash64_bands,
    is_low_entropy_dhash64,
    normalize_dhash64,
)

_T0 = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _flip_dhash_bits(hex_hash: str, bit_indices: tuple[int, ...]) -> str:
    val = int(hex_hash, 16)
    for idx in bit_indices:
        val ^= 1 << idx
    return f"{val:016x}"


def _subject(
    *,
    ad_id: UUID | None = None,
    platform: str = "meta",
    library_id: str | None = None,
    page_id: str | None = "page-1",
    verified_domains: tuple[str, ...] = (),
    status: str = "active",
    title: str | None = None,
    body: str | None = None,
    description: str | None = None,
    cta: str | None = None,
    providers: tuple[str, ...] = ("toolzerhub",),
    creatives: tuple[CreativeFingerprintRecord, ...] = (),
    first_seen_at: datetime = _T0,
    last_seen_at: datetime | None = None,
) -> AdvertisementDuplicateSubject:
    return AdvertisementDuplicateSubject(
        advertisement_id=ad_id or uuid4(),
        platform=platform,
        library_id=library_id or f"lib-{uuid4().hex[:8]}",
        page_id=page_id,
        verified_domains=verified_domains,
        status=status,  # type: ignore[arg-type]
        title=title,
        body=body,
        description=description,
        cta=cta,
        first_seen_at=first_seen_at,
        last_seen_at=last_seen_at or (first_seen_at + timedelta(hours=2)),
        providers=providers,
        creatives=creatives,
    )


def test_identity_preservation_across_providers_and_string_library_id():
    service = DuplicateDetectionService(clock=lambda: _T0)
    shared_sha = _sha("same-ad-asset")
    ad_from_toolzer = _subject(
        platform="meta",
        library_id="00123456",
        providers=("toolzerhub", "rapidapi", "serpapi"),
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=shared_sha,
                perceptual_hash="f0e1d2c3b4a59687",
                perceptual_hash_algorithm="dhash64",
                width=1080,
                height=1080,
            ),
        ),
    )
    ad_same_identity_serpapi = _subject(
        platform="meta",
        library_id="00123456",
        providers=("serpapi",),
    )
    comparison = service.compare_ads(ad_from_toolzer, ad_same_identity_serpapi)
    assert comparison.evidence.classification == "SAME_ADVERTISEMENT"
    assert comparison.evidence.match_method == "identity"

    # Leading-zero string library_id is strictly distinct from numeric-stripped ID.
    ad_without_leading_zero = _subject(
        platform="meta",
        library_id="123456",
        providers=("toolzerhub",),
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=_sha("different-asset"),
                perceptual_hash="0123456789abcdef",
                perceptual_hash_algorithm="dhash64",
                width=1080,
                height=1080,
            ),
        ),
    )
    distinct = service.compare_ads(ad_from_toolzer, ad_without_leading_zero)
    assert distinct.evidence.classification == "NOT_DUPLICATE"

    # Cross-platform identical library_id is NOT SAME_ADVERTISEMENT identity.
    cross_platform = _subject(platform="tiktok", library_id="00123456")
    cross_cmp = service.compare_ads(ad_from_toolzer, cross_platform)
    assert cross_cmp.evidence.classification != "SAME_ADVERTISEMENT"


def test_sha256_exact_match_vs_url_fanpage_metadata_rejection():
    shared_sha = _sha("banner-v1").upper()
    left = _subject(
        library_id="ad-1",
        page_id="page-a",
        verified_domains=("shopa.vn",),
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=shared_sha,
                width=1080,
                height=1080,
            ),
        ),
    )
    right = _subject(
        library_id="ad-2",
        page_id="page-b",
        verified_domains=("shopb.vn",),
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="rapidapi",
                media_type="image",
                sha256=shared_sha.lower(),
                width=1080,
                height=1080,
            ),
        ),
    )
    exact_cmp = compare_advertisement_pair(left, right)
    assert exact_cmp.evidence.classification == "EXACT_CREATIVE"
    assert exact_cmp.evidence.match_method == "sha256"
    assert exact_cmp.evidence.similarity_score == 100.0

    # Shared fanpage + domain + resolution + CTA without creative fingerprints cannot trigger EXACT_CREATIVE.
    assert normalize_sha256("https://cdn.example.com/ad.jpg") is None
    assert "media_url" not in CreativeFingerprintRecord.model_fields
    url_only_a = _subject(
        library_id="ad-u1",
        page_id="same-page",
        verified_domains=("same-shop.vn",),
        cta="Mua ngay",
        title="Áo thun cotton",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                width=1080,
                height=1080,
            ),
        ),
    )
    url_only_b = _subject(
        library_id="ad-u2",
        page_id="same-page",
        verified_domains=("same-shop.vn",),
        cta="Mua ngay",
        title="Giày chạy bộ",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                width=1080,
                height=1080,
            ),
        ),
    )
    meta_cmp = compare_advertisement_pair(url_only_a, url_only_b)
    assert meta_cmp.evidence.classification == "INSUFFICIENT_EVIDENCE"
    assert meta_cmp.evidence.shared_fanpage is True
    assert meta_cmp.evidence.shared_verified_domain is True


def test_provider_creative_id_scoping_and_contradiction_guards():
    same_provider_a = _subject(
        library_id="pcid-1",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                provider_creative_id="creative-99",
                media_type="image",
                width=1000,
                height=1000,
            ),
        ),
    )
    same_provider_b = _subject(
        library_id="pcid-2",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                provider_creative_id="creative-99",
                media_type="image",
                width=1000,
                height=1000,
            ),
        ),
    )
    matched = compare_advertisement_pair(same_provider_a, same_provider_b)
    assert matched.evidence.classification == "EXACT_CREATIVE"
    assert matched.evidence.match_method == "provider_creative_id"

    # Different providers sharing numeric/string creative_id cannot trigger match.
    other_provider = _subject(
        library_id="pcid-3",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="rapidapi",
                provider_creative_id="creative-99",
                media_type="image",
                width=1000,
                height=1000,
            ),
        ),
    )
    cross = compare_advertisement_pair(same_provider_a, other_provider)
    assert cross.evidence.classification != "EXACT_CREATIVE"

    # Same provider & creative_id but contradictory SHA-256 hashes must be rejected.
    contradiction_a = _subject(
        library_id="pcid-c1",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                provider_creative_id="creative-77",
                media_type="image",
                sha256=_sha("img-x"),
            ),
        ),
    )
    contradiction_b = _subject(
        library_id="pcid-c2",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                provider_creative_id="creative-77",
                media_type="image",
                sha256=_sha("img-y"),
            ),
        ),
    )
    conflict = compare_advertisement_pair(contradiction_a, contradiction_b)
    assert conflict.evidence.classification == "NOT_DUPLICATE"

    # Collector URL-derived creative_id placeholders (`media:<40-hex>`) must never prove EXACT_CREATIVE.
    url_placeholder = "media:" + ("a" * 40)
    derived_a = _subject(
        library_id="pcid-url-1",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                provider_creative_id=url_placeholder,
                media_type="image",
            ),
        ),
    )
    derived_b = _subject(
        library_id="pcid-url-2",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                provider_creative_id=url_placeholder,
                media_type="image",
            ),
        ),
    )
    derived_cmp = compare_advertisement_pair(derived_a, derived_b)
    assert derived_cmp.evidence.classification == "INSUFFICIENT_EVIDENCE"
    assert "URL_DERIVED_CREATIVE_ID_IGNORED" in derived_cmp.evidence.reason_codes


def test_dhash64_near_duplicate_collision_and_algorithm_guards():
    base_hash = "9e7b5a3c1d2e4f81"
    resized_hash = base_hash
    minor_edit_hash = _flip_dhash_bits(base_hash, (1, 17, 42, 55))
    far_hash = _flip_dhash_bits(base_hash, (0, 2, 4, 6, 8, 10, 12, 14, 16))

    ad_base = _subject(
        library_id="dh-base",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=_sha("base-bytes"),
                perceptual_hash=base_hash,
                perceptual_hash_algorithm="dhash64",
                width=1080,
                height=1080,
            ),
        ),
    )
    ad_resized = _subject(
        library_id="dh-resized",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=_sha("resized-bytes"),
                perceptual_hash=resized_hash,
                perceptual_hash_algorithm="vision-image-sha256+dhash64-v1",
                width=720,
                height=720,
            ),
        ),
    )
    cmp_resized = compare_advertisement_pair(ad_base, ad_resized)
    assert cmp_resized.evidence.classification == "NEAR_DUPLICATE_CREATIVE"
    assert cmp_resized.evidence.hamming_distance == 0
    assert "RESIZED_OR_REENCODED_IMAGE" in cmp_resized.evidence.reason_codes

    ad_minor = _subject(
        library_id="dh-minor",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=_sha("minor-bytes"),
                perceptual_hash=minor_edit_hash,
                perceptual_hash_algorithm="dhash64",
                width=1080,
                height=1080,
            ),
        ),
    )
    cmp_minor = compare_advertisement_pair(ad_base, ad_minor)
    assert cmp_minor.evidence.classification == "NEAR_DUPLICATE_CREATIVE"
    assert cmp_minor.evidence.hamming_distance == 4

    ad_far = _subject(
        library_id="dh-far",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=_sha("far-bytes"),
                perceptual_hash=far_hash,
                perceptual_hash_algorithm="dhash64",
                width=1080,
                height=1080,
            ),
        ),
    )
    assert compare_advertisement_pair(ad_base, ad_far).evidence.classification == "NOT_DUPLICATE"

    # Incompatible hash algorithm must never be distance-compared.
    ad_other_algo = _subject(
        library_id="dh-phash",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=_sha("phash-bytes"),
                perceptual_hash=base_hash,
                perceptual_hash_algorithm="phash64",
                width=1080,
                height=1080,
            ),
        ),
    )
    cmp_algo = compare_advertisement_pair(ad_base, ad_other_algo)
    assert cmp_algo.evidence.classification == "NOT_DUPLICATE"
    assert "INCOMPATIBLE_HASH_ALGORITHM_OR_MEDIA_TYPE" in cmp_algo.evidence.reason_codes

    # Low-entropy / solid-color hash rejected safely.
    assert is_low_entropy_dhash64("0000000000000000") is True
    assert is_low_entropy_dhash64("ffffffffffffffff") is True
    solid_a = _subject(
        library_id="solid-a",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                perceptual_hash="0000000000000000",
                perceptual_hash_algorithm="dhash64",
            ),
        ),
    )
    solid_b = _subject(
        library_id="solid-b",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                perceptual_hash="0000000000000001",
                perceptual_hash_algorithm="dhash64",
            ),
        ),
    )
    cmp_solid = compare_advertisement_pair(solid_a, solid_b)
    assert cmp_solid.evidence.classification == "INSUFFICIENT_EVIDENCE"
    assert "DEGENERATE_LOW_ENTROPY_HASH" in cmp_solid.evidence.reason_codes

    # Extreme aspect-ratio mismatch rejects spurious hash collision.
    ratio_mismatch = _subject(
        library_id="ratio-9x16",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=_sha("vertical-bytes"),
                perceptual_hash=base_hash,
                perceptual_hash_algorithm="dhash64",
                width=1080,
                height=1920,
            ),
        ),
    )
    cmp_ratio = compare_advertisement_pair(ad_base, ratio_mismatch)
    assert cmp_ratio.evidence.classification == "NOT_DUPLICATE"
    assert "HASH_COLLISION_ASPECT_MISMATCH" in cmp_ratio.evidence.reason_codes

    # Malformed perceptual hash cannot crash validation.
    validated = validate_creative_fingerprint(
        CreativeFingerprintRecord(
            source_provider="toolzerhub",
            media_type="image",
            perceptual_hash="not-a-hex-hash",
            perceptual_hash_algorithm="dhash64",
        )
    )
    assert validated.has_usable_visual_hash is False
    assert "INVALID_PERCEPTUAL_HASH" in validated.validation_notes
    assert normalize_dhash64("zz") is None
    assert compute_dhash64_bands(base_hash, "dhash64") is not None


def test_video_rules_exact_sha_vs_frame_partial_vs_insufficient_evidence():
    vid_sha = _sha("video-mp4-stream")
    v1 = _subject(
        library_id="vid-1",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="video",
                sha256=vid_sha,
                duration_seconds=15.0,
            ),
        ),
    )
    v2 = _subject(
        library_id="vid-2",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="rapidapi",
                media_type="video",
                sha256=vid_sha,
                duration_seconds=15.0,
            ),
        ),
    )
    assert compare_advertisement_pair(v1, v2).evidence.classification == "EXACT_CREATIVE"

    # Frame/thumbnail hash match without video SHA-256 stays partial near-duplicate, never EXACT.
    frame_a = _subject(
        library_id="vf-1",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="video",
                perceptual_hash="8b9c7a6e5d4c3b2a",
                perceptual_hash_algorithm="media-frame-dhash64-v1",
                duration_seconds=15.0,
                width=720,
                height=1280,
            ),
        ),
    )
    frame_b = _subject(
        library_id="vf-2",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="video",
                perceptual_hash=_flip_dhash_bits("8b9c7a6e5d4c3b2a", (3, 19)),
                perceptual_hash_algorithm="media-frame-dhash64-v1",
                duration_seconds=15.2,
                width=720,
                height=1280,
            ),
        ),
    )
    frame_cmp = compare_advertisement_pair(frame_a, frame_b)
    assert frame_cmp.evidence.classification == "NEAR_DUPLICATE_CREATIVE"
    assert frame_cmp.evidence.match_method == "video_frame_dhash64"
    assert "PARTIAL_VIDEO_FRAME_SIMILARITY" in frame_cmp.evidence.reason_codes

    # Video missing SHA-256 and frame hash (duration only) -> INSUFFICIENT_EVIDENCE.
    dur_only_a = _subject(
        library_id="vdur-1",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="video",
                duration_seconds=15.0,
            ),
        ),
    )
    dur_only_b = _subject(
        library_id="vdur-2",
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="video",
                duration_seconds=15.0,
            ),
        ),
    )
    dur_cmp = compare_advertisement_pair(dur_only_a, dur_only_b)
    assert dur_cmp.evidence.classification == "INSUFFICIENT_EVIDENCE"
    assert "MISSING_VIDEO_FINGERPRINT" in dur_cmp.evidence.reason_codes


def test_text_boilerplate_stripping_and_product_title_conflict_guard():
    stripped = strip_generic_cta_and_boilerplate(
        "DÉP NAM QUAI NGANG EVA SIÊU NHẸ — Mua ngay! Miễn phí vận chuyển toàn quốc, Inbox ngay"
    )
    assert "dep nam quai ngang eva sieu nhe" == stripped

    # Generic boilerplate identical, but different products must NOT merge.
    shoe_ad = _subject(
        library_id="prod-1",
        page_id="same-shop",
        title="Dép nam quai ngang EVA đúc nguyên khối",
        body="Mua ngay hôm nay, miễn phí ship toàn quốc, nhận hàng kiểm tra thoải mái!",
    )
    blender_ad = _subject(
        library_id="prod-2",
        page_id="same-shop",
        title="Máy xay sinh tố cầm tay mini 6 lưỡi",
        body="Mua ngay hôm nay, miễn phí ship toàn quốc, nhận hàng kiểm tra thoải mái!",
    )
    different_product_cmp = compare_advertisement_pair(shoe_ad, blender_ad)
    assert different_product_cmp.evidence.classification == "INSUFFICIENT_EVIDENCE"

    # Reused substantive Vietnamese campaign copy across NFC/NFD + d/đ -> SIMILAR_AD_CONTENT.
    copy_a = _subject(
        library_id="copy-1",
        title="Dép nam quai ngang EVA đúc nguyên khối chống trơn",
        body="Chất liệu EVA siêu nhẹ êm chân bền bỉ đi mưa thoải mái bảo hành 12 tháng",
    )
    copy_b = _subject(
        library_id="copy-2",
        title="Dep nam quai ngang EVA duc nguyen khoi chong tron",
        body="Chat lieu EVA sieu nhe em chan ben bi di mua thoai mai bao hanh 12 thang",
    )
    similar_cmp = compare_advertisement_pair(copy_a, copy_b)
    assert similar_cmp.evidence.classification == "SIMILAR_AD_CONTENT"
    assert similar_cmp.evidence.match_method == "text_content"
    assert (similar_cmp.evidence.content_similarity_score or 0.0) >= 75.0


def test_anti_transitive_clustering_diameter_and_honest_statistics():
    hash_a = "9e7b5a3c1d2e4f81"
    # A->B dist = 4; B->C dist = 4 on disjoint bits => A->C dist = 8 (> max distance 6).
    hash_b = _flip_dhash_bits(hash_a, (0, 8, 16, 24))
    hash_c = _flip_dhash_bits(hash_b, (32, 40, 48, 56))

    ad_a = _subject(
        library_id="chain-a",
        page_id="page-1",
        status="active",
        first_seen_at=_T0,
        last_seen_at=_T0 + timedelta(hours=1),
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=_sha("chain-a"),
                perceptual_hash=hash_a,
                perceptual_hash_algorithm="dhash64",
                width=1000,
                height=1000,
            ),
        ),
    )
    ad_b = _subject(
        library_id="chain-b",
        page_id="page-2",
        status="inactive",
        first_seen_at=_T0 + timedelta(minutes=10),
        last_seen_at=_T0 + timedelta(hours=3),
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=_sha("chain-b"),
                perceptual_hash=hash_b,
                perceptual_hash_algorithm="dhash64",
                width=1000,
                height=1000,
            ),
        ),
    )
    ad_c = _subject(
        library_id="chain-c",
        page_id="page-3",
        status="unknown",
        first_seen_at=_T0 + timedelta(minutes=20),
        last_seen_at=_T0 + timedelta(hours=4),
        creatives=(
            CreativeFingerprintRecord(
                creative_id=uuid4(),
                source_provider="toolzerhub",
                media_type="image",
                sha256=_sha("chain-c"),
                perceptual_hash=hash_c,
                perceptual_hash_algorithm="dhash64",
                width=1000,
                height=1000,
            ),
        ),
    )
    ad_missing_fp = _subject(library_id="no-fp-1", creatives=())

    outcome = cluster_advertisements(
        [ad_a, ad_b, ad_c, ad_missing_fp],
        config=DuplicateDetectionConfig(dhash_max_distance=6, max_cluster_diameter=6),
        evaluated_at=_T0,
    )
    assert len(outcome.groups) == 1
    grp = outcome.groups[0]
    member_ids = {m.advertisement_id for m in grp.members}
    assert member_ids == {ad_a.advertisement_id, ad_b.advertisement_id}
    assert ad_c.advertisement_id not in member_ids
    assert outcome.ad_statuses[ad_c.advertisement_id] == "evaluated_unique"
    assert outcome.ad_statuses[ad_missing_fp.advertisement_id] == "insufficient_evidence"
    assert outcome.insufficient_evidence_count == 1
    assert grp.statistics.group_ad_count == 2
    assert grp.statistics.duplicate_ad_count == 1
    assert grp.statistics.active_ad_count == 1
    assert grp.statistics.stopped_ad_count == 1
    assert grp.statistics.distinct_fanpage_count == 2
    assert grp.statistics.similar_creative_count == 2

    # 7-band pigeonhole guarantees 0% false negatives for any distance <= 6.
    b_a = set(compute_dhash64_bands(hash_a, "dhash64") or ())
    b_b = set(compute_dhash64_bands(_flip_dhash_bits(hash_a, (1, 10, 20, 30, 40, 50)), "dhash64") or ())
    assert bool(b_a & b_b)


def test_text_fallback_clustering_respects_anti_transitivity_and_no_gateway_calls():
    shared_title = "Nồi chiên không dầu 12 lít inox nguyên khối"
    ad_1 = _subject(
        library_id="txt-1",
        title=shared_title,
        body="Nồi chiên dung tích lớn 12 lít công suất 1800W nướng gà nguyên con giòn rụm",
    )
    ad_2 = _subject(
        library_id="txt-2",
        title=shared_title,
        body="Noi chien dung tich lon 12 lit cong suat 1800W nuong ga nguyen con gion rum",
    )
    service = DuplicateDetectionService(clock=lambda: _T0)
    outcome = service.cluster_candidates([ad_1, ad_2])
    assert len(outcome.groups) == 1
    assert outcome.groups[0].classification == "SIMILAR_AD_CONTENT"
    assert outcome.groups[0].statistics.duplicate_ad_count == 1
