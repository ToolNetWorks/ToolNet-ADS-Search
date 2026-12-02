"""Creative fingerprint validation, normalization, and algorithm compatibility."""

from __future__ import annotations

import re

from backend.app.services.analytics.duplicate.schemas import (
    CreativeFingerprintRecord,
    ValidatedCreativeFingerprint,
)
from backend.app.utils.perceptual_bands import (
    compute_dhash64_bands,
    is_compatible_dhash64_algorithm,
    is_low_entropy_dhash64,
    normalize_dhash64,
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_URL_DERIVED_CREATIVE_ID_RE = re.compile(r"^media:[0-9a-f]{40}$")

_VIDEO_FRAME_ALGORITHMS: frozenset[str] = frozenset(
    {
        "media-frame-dhash64-v1",
        "dhash64",
        "dhash64-v1",
    }
)
_IMAGE_DHASH_ALGORITHMS: frozenset[str] = frozenset(
    {
        "dhash64",
        "dhash64-v1",
        "vision-image-sha256+dhash64-v1",
    }
)


def normalize_sha256(value: str | None) -> str | None:
    """Validate lowercase 64-hex SHA-256 digest without ever hashing URLs."""

    if not value or not isinstance(value, str):
        return None
    normalized = value.strip().casefold()
    if not _SHA256_RE.fullmatch(normalized):
        return None
    return normalized


def validate_creative_fingerprint(
    raw: CreativeFingerprintRecord,
) -> ValidatedCreativeFingerprint:
    """Validate SHA-256, dHash64 algorithm compatibility, and collision entropy."""

    notes: list[str] = []

    provider_creative_id = raw.provider_creative_id
    if provider_creative_id is not None and _URL_DERIVED_CREATIVE_ID_RE.fullmatch(
        provider_creative_id.strip().casefold()
    ):
        provider_creative_id = None
        notes.append("URL_DERIVED_CREATIVE_ID_IGNORED")

    sha256 = normalize_sha256(raw.sha256)
    if raw.sha256 is not None and sha256 is None:
        notes.append("INVALID_SHA256")

    phash = normalize_dhash64(raw.perceptual_hash)
    if raw.perceptual_hash is not None and phash is None:
        notes.append("INVALID_PERCEPTUAL_HASH")

    algo = (
        raw.perceptual_hash_algorithm.strip().casefold()
        if raw.perceptual_hash_algorithm and raw.perceptual_hash_algorithm.strip()
        else None
    )

    is_compatible = False
    is_low_entropy = False
    bands: tuple[int, ...] = ()

    if phash is not None:
        if not is_compatible_dhash64_algorithm(algo):
            notes.append("INCOMPATIBLE_OR_UNKNOWN_HASH_ALGORITHM")
        elif is_low_entropy_dhash64(phash):
            is_compatible = True
            is_low_entropy = True
            notes.append("DEGENERATE_LOW_ENTROPY_HASH")
        else:
            is_compatible = True
            computed = compute_dhash64_bands(phash, algo)
            if computed is not None:
                bands = tuple(computed)

    if raw.media_type == "video" and sha256 is None and not (is_compatible and not is_low_entropy):
        notes.append("MISSING_VIDEO_FINGERPRINT")
    elif sha256 is None and not (is_compatible and not is_low_entropy):
        notes.append("MISSING_CREATIVE_FINGERPRINT")

    has_usable_visual = sha256 is not None or (
        phash is not None and is_compatible and not is_low_entropy
    )

    return ValidatedCreativeFingerprint(
        creative_id=raw.creative_id,
        source_provider=raw.source_provider,
        provider_creative_id=provider_creative_id,
        media_type=raw.media_type,
        width=raw.width,
        height=raw.height,
        duration_seconds=raw.duration_seconds,
        sha256=sha256,
        perceptual_hash=phash,
        perceptual_hash_algorithm=algo,
        phash_bands=bands,
        is_phash_compatible=is_compatible,
        is_phash_low_entropy=is_low_entropy,
        has_usable_visual_hash=has_usable_visual,
        validation_notes=tuple(dict.fromkeys(notes)),
    )


def are_algorithms_compatible(
    left: ValidatedCreativeFingerprint,
    right: ValidatedCreativeFingerprint,
) -> bool:
    """Ensure two perceptual hashes belong to compatible media and algorithm families."""

    if not left.is_phash_compatible or not right.is_phash_compatible:
        return False
    if left.media_type == "unknown" or right.media_type == "unknown":
        return False
    if left.media_type != right.media_type:
        return False
    assert left.perceptual_hash_algorithm is not None
    assert right.perceptual_hash_algorithm is not None

    if left.media_type == "video":
        return (
            left.perceptual_hash_algorithm in _VIDEO_FRAME_ALGORITHMS
            and right.perceptual_hash_algorithm in _VIDEO_FRAME_ALGORITHMS
        )
    return (
        left.perceptual_hash_algorithm in _IMAGE_DHASH_ALGORITHMS
        and right.perceptual_hash_algorithm in _IMAGE_DHASH_ALGORITHMS
    )


def have_compatible_media_type(
    left: ValidatedCreativeFingerprint,
    right: ValidatedCreativeFingerprint,
) -> bool:
    """Reject cross-type exact matches such as image vs video."""

    if left.media_type == "unknown" or right.media_type == "unknown":
        return True
    return left.media_type == right.media_type
