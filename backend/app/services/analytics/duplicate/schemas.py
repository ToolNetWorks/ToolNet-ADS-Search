"""Contracts and versioned parameters for ADS duplicate detection & clustering."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.models.duplicate import DUPLICATE_ALGORITHM_VERSION

ALGORITHM_VERSION = DUPLICATE_ALGORITHM_VERSION

DuplicateClassification = Literal[
    "SAME_ADVERTISEMENT",
    "EXACT_CREATIVE",
    "NEAR_DUPLICATE_CREATIVE",
    "SIMILAR_AD_CONTENT",
    "INSUFFICIENT_EVIDENCE",
    "NOT_DUPLICATE",
]
GroupClassification = Literal[
    "EXACT_CREATIVE",
    "NEAR_DUPLICATE_CREATIVE",
    "SIMILAR_AD_CONTENT",
]
DuplicateEvidenceStatus = Literal[
    "clustered",
    "evaluated_unique",
    "insufficient_evidence",
]
MatchMethod = Literal[
    "identity",
    "sha256",
    "provider_creative_id",
    "dhash64",
    "video_frame_dhash64",
    "text_content",
    "representative",
    "unavailable",
]
MediaKind = Literal["image", "video", "mixed", "unknown"]
CompletenessStatus = Literal[
    "complete_observed",
    "partial_missing_fingerprints",
    "insufficient_evidence",
]


class DuplicateDetectionConfig(BaseModel):
    """Explicit, versioned thresholds for visual and content duplicate analysis."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    algorithm_version: str = ALGORITHM_VERSION
    dhash_max_distance: int = Field(default=6, ge=0, le=16)
    max_cluster_diameter: int = Field(default=6, ge=0, le=16)
    content_similarity_threshold: float = Field(default=75.0, ge=0.0, le=100.0)
    min_informative_shared_tokens: int = Field(default=4, ge=1, le=50)
    max_aspect_ratio_deviation: float = Field(default=0.35, gt=0.0, le=1.0)
    candidate_limit: int = Field(default=200, ge=1, le=1000)
    allow_text_only_clustering: bool = True


class CreativeFingerprintRecord(BaseModel):
    """Creative metadata eligible for duplicate analysis (URLs excluded as proof)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    creative_id: UUID | None = None
    source_provider: str = Field(min_length=1, max_length=64)
    provider_creative_id: str | None = Field(default=None, max_length=255)
    media_type: Literal["image", "video", "unknown"] = "unknown"
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    duration_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    sha256: str | None = None
    perceptual_hash: str | None = None
    perceptual_hash_algorithm: str | None = Field(default=None, max_length=32)
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None

    @field_validator("source_provider", mode="before")
    @classmethod
    def normalize_provider(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("source_provider must not be blank.")
        return value.strip().casefold()

    @field_validator("provider_creative_id", mode="before")
    @classmethod
    def strip_optional_creative_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = str(value).strip()
        return stripped or None


class ValidatedCreativeFingerprint(BaseModel):
    """Normalized, collision-guarded creative fingerprint representation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    creative_id: UUID | None = None
    source_provider: str
    provider_creative_id: str | None = None
    media_type: Literal["image", "video", "unknown"]
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    sha256: str | None = None
    perceptual_hash: str | None = None
    perceptual_hash_algorithm: str | None = None
    phash_bands: tuple[int, ...] = ()
    is_phash_compatible: bool = False
    is_phash_low_entropy: bool = False
    has_usable_visual_hash: bool = False
    validation_notes: tuple[str, ...] = ()


class AdvertisementDuplicateSubject(BaseModel):
    """Provider-neutral local advertisement record evaluated for clustering."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    advertisement_id: UUID
    platform: str = Field(default="meta", min_length=1, max_length=32)
    # Keep Library ID strictly as string; never cast to integer.
    library_id: str = Field(min_length=1, max_length=255)
    page_id: str | None = Field(default=None, max_length=255)
    verified_domains: tuple[str, ...] = ()
    status: Literal["active", "inactive", "paused", "unknown"] = "unknown"
    title: str | None = None
    body: str | None = None
    description: str | None = None
    cta: str | None = None
    first_seen_at: datetime
    last_seen_at: datetime
    providers: tuple[str, ...] = ()
    creatives: tuple[CreativeFingerprintRecord, ...] = ()

    @field_validator("platform", mode="before")
    @classmethod
    def normalize_platform(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("platform must not be blank.")
        return value.strip().casefold()

    @field_validator("library_id", mode="before")
    @classmethod
    def require_string_library_id(cls, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("library_id must be a non-empty string.")
        return value.strip()


class PairwiseCreativeEvidence(BaseModel):
    """Explainable visual and textual comparison outcome between two ads."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    classification: DuplicateClassification
    creative_classification: DuplicateClassification
    match_method: MatchMethod
    similarity_score: float | None = Field(default=None, ge=0.0, le=100.0)
    content_similarity_score: float | None = Field(default=None, ge=0.0, le=100.0)
    hamming_distance: int | None = Field(default=None, ge=0, le=64)
    left_creative_id: UUID | None = None
    right_creative_id: UUID | None = None
    shared_fanpage: bool = False
    shared_verified_domain: bool = False
    reason_codes: tuple[str, ...] = ()
    algorithm_version: str = ALGORITHM_VERSION
    confidence_note: str = (
        "Uncalibrated heuristic comparison; not Ad Set, Campaign, "
        "or full Meta Ads Library proof."
    )


class PairwiseDuplicateComparison(BaseModel):
    """Pairwise comparison between two advertisement subjects."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    left_advertisement_id: UUID
    left_platform: str
    left_library_id: str
    right_advertisement_id: UUID
    right_platform: str
    right_library_id: str
    evidence: PairwiseCreativeEvidence


class ClusterMemberAssignment(BaseModel):
    """Single advertisement assignment inside a clustered creative group."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    advertisement_id: UUID
    platform: str
    library_id: str
    classification: GroupClassification
    similarity_score: float | None = Field(default=None, ge=0.0, le=100.0)
    match_method: MatchMethod
    matched_creative_id: UUID | None = None
    hamming_distance: int | None = Field(default=None, ge=0, le=64)
    is_representative: bool = False
    evidence: dict[str, Any] = Field(default_factory=dict)
    reason_codes: tuple[str, ...] = ()


class DuplicateGroupStatistics(BaseModel):
    """Observed group statistics across distinct authorized advertisement identities."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    group_ad_count: int = Field(ge=0)
    duplicate_ad_count: int | None = Field(default=None, ge=0)
    active_ad_count: int = Field(ge=0)
    stopped_ad_count: int = Field(ge=0)
    unknown_status_count: int = Field(ge=0)
    exact_creative_count: int = Field(ge=0)
    similar_creative_count: int = Field(ge=0)
    distinct_fanpage_count: int = Field(ge=0)
    missing_fingerprint_count: int = Field(ge=0)
    first_seen_at: datetime
    last_seen_at: datetime
    computed_at: datetime
    observed_scope: str
    grouping_method: str
    algorithm_version: str = ALGORITHM_VERSION
    completeness_status: CompletenessStatus
    disclaimer: str = (
        "Counts reflect distinct authorized local advertisement identities only; "
        "never Ad Set, Campaign, budget, or full Meta Ads Library counts."
    )


class CreativeGroupSnapshot(BaseModel):
    """Complete cluster state, evidence, members, and observed statistics."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    group_id: UUID | None = None
    group_key: str = Field(min_length=1, max_length=160)
    representative_advertisement_id: UUID
    media_type: MediaKind
    classification: GroupClassification
    algorithm_version: str = ALGORITHM_VERSION
    matching_evidence: dict[str, Any] = Field(default_factory=dict)
    representative_sha256: str | None = None
    representative_perceptual_hash: str | None = None
    representative_perceptual_hash_algorithm: str | None = None
    confidence_score: float | None = Field(default=None, ge=0.0, le=100.0)
    members: tuple[ClusterMemberAssignment, ...]
    statistics: DuplicateGroupStatistics


class DuplicateAnalysisBatchResult(BaseModel):
    """Idempotent persistence & reconciliation outcome for one batch run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    evaluated_at: datetime
    algorithm_version: str = ALGORITHM_VERSION
    analyzed_ad_count: int = Field(ge=0)
    candidate_pool_size: int = Field(ge=0)
    candidate_comparisons: int = Field(ge=0)
    groups_persisted: int = Field(ge=0)
    groups_merged: int = Field(ge=0)
    groups_split_or_removed: int = Field(ge=0)
    unique_ads_marked: int = Field(ge=0)
    insufficient_evidence_ads: int = Field(ge=0)
    groups: list[CreativeGroupSnapshot] = Field(default_factory=list)
    disclaimer: str = (
        "Bounded batch clustering over authorized local advertisements only; "
        "does not trigger Gateway, AI, or media downloads."
    )


class DuplicateGroupListPage(BaseModel):
    """Keyset-paginated listing of persisted authorized creative duplicate groups."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    items: list[CreativeGroupSnapshot]
    returned_count: int = Field(ge=0)
    has_more: bool
    next_cursor: str | None = None
    algorithm_version: str = ALGORITHM_VERSION
    evaluated_at: datetime
