"""Deterministic 64-bit dHash validation, entropy checks, and multi-index bands."""

from __future__ import annotations

import re

_DHASH64_HEX_RE = re.compile(r"^[0-9a-f]{16}$")

# Explicit versioned algorithm families compatible for 64-bit dHash comparisons.
COMPATIBLE_DHASH64_ALGORITHMS: frozenset[str] = frozenset(
    {
        "dhash64",
        "dhash64-v1",
        "vision-image-sha256+dhash64-v1",
        "media-frame-dhash64-v1",
    }
)

# Partition 64 bits into 7 disjoint slices (6x9-bit + 1x10-bit = 64 bits).
# By the Pigeonhole Principle, any two hashes with Hamming distance <= 6 share
# at least one identical band token (0% false negatives at threshold <= 6).
_BAND_WIDTHS: tuple[int, ...] = (9, 9, 9, 9, 9, 9, 10)
_BAND_SHIFTS_AND_MASKS: tuple[tuple[int, int, int], ...] = (
    (0, 55, (1 << 9) - 1),
    (1, 46, (1 << 9) - 1),
    (2, 37, (1 << 9) - 1),
    (3, 28, (1 << 9) - 1),
    (4, 19, (1 << 9) - 1),
    (5, 10, (1 << 9) - 1),
    (6, 0, (1 << 10) - 1),
)


def normalize_dhash64(value: str | None) -> str | None:
    """Validate and canonicalize a 64-bit hex perceptual hash, or return None."""

    if not value or not isinstance(value, str):
        return None
    normalized = value.strip().casefold()
    if not _DHASH64_HEX_RE.fullmatch(normalized):
        return None
    return normalized


def is_compatible_dhash64_algorithm(algorithm: str | None) -> bool:
    """Return True only for known compatible 64-bit dHash algorithm identifiers."""

    if not algorithm or not isinstance(algorithm, str):
        return False
    return algorithm.strip().casefold() in COMPATIBLE_DHASH64_ALGORITHMS


def is_low_entropy_dhash64(dhash_hex: str) -> bool:
    """Detect degenerate solid/blank/low-transition dHash64 values prone to collisions."""

    normalized = normalize_dhash64(dhash_hex)
    if normalized is None:
        return True
    bits = int(normalized, 16)
    popcount = bits.bit_count()
    if popcount <= 2 or popcount >= 62:
        return True

    # Count horizontal bit transitions across the 64-bit vector; uniform gradients
    # or checkerboard artifacts with <= 2 transitions collide easily across ads.
    transitions = (bits ^ (bits >> 1)).bit_count()
    return transitions <= 2


def compute_dhash64_bands(
    perceptual_hash: str | None,
    algorithm: str | None,
) -> list[int] | None:
    """Compute indexed multi-index hashing band tokens for compatible, high-entropy dHash64."""

    normalized = normalize_dhash64(perceptual_hash)
    if normalized is None or not is_compatible_dhash64_algorithm(algorithm):
        return None
    if is_low_entropy_dhash64(normalized):
        return None

    bits = int(normalized, 16)
    return [
        (band_index << 10) | ((bits >> shift) & mask)
        for band_index, shift, mask in _BAND_SHIFTS_AND_MASKS
    ]
