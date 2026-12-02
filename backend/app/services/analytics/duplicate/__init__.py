"""ADS duplicate detection and creative clustering domain."""

from backend.app.services.analytics.duplicate.clustering import (
    ClusteringOutcome,
    build_group_statistics,
    cluster_advertisements,
)
from backend.app.services.analytics.duplicate.exceptions import (
    DuplicateDetectionError,
    DuplicateGroupNotFoundError,
    DuplicateInputError,
)
from backend.app.services.analytics.duplicate.fingerprint import (
    are_algorithms_compatible,
    normalize_sha256,
    validate_creative_fingerprint,
)
from backend.app.services.analytics.duplicate.schemas import (
    ALGORITHM_VERSION,
    AdvertisementDuplicateSubject,
    ClusterMemberAssignment,
    CompletenessStatus,
    CreativeFingerprintRecord,
    CreativeGroupSnapshot,
    DuplicateAnalysisBatchResult,
    DuplicateClassification,
    DuplicateDetectionConfig,
    DuplicateEvidenceStatus,
    DuplicateGroupListPage,
    DuplicateGroupStatistics,
    GroupClassification,
    PairwiseCreativeEvidence,
    PairwiseDuplicateComparison,
    ValidatedCreativeFingerprint,
)
from backend.app.services.analytics.duplicate.service import DuplicateDetectionService
from backend.app.services.analytics.duplicate.similarity import (
    compare_advertisement_pair,
    compare_validated_creatives,
    strip_generic_cta_and_boilerplate,
)

__all__ = [
    "ALGORITHM_VERSION",
    "AdvertisementDuplicateSubject",
    "ClusterMemberAssignment",
    "ClusteringOutcome",
    "CompletenessStatus",
    "CreativeFingerprintRecord",
    "CreativeGroupSnapshot",
    "DuplicateAnalysisBatchResult",
    "DuplicateClassification",
    "DuplicateDetectionConfig",
    "DuplicateDetectionError",
    "DuplicateDetectionService",
    "DuplicateEvidenceStatus",
    "DuplicateGroupListPage",
    "DuplicateGroupNotFoundError",
    "DuplicateGroupStatistics",
    "DuplicateInputError",
    "GroupClassification",
    "PairwiseCreativeEvidence",
    "PairwiseDuplicateComparison",
    "ValidatedCreativeFingerprint",
    "are_algorithms_compatible",
    "build_group_statistics",
    "cluster_advertisements",
    "compare_advertisement_pair",
    "compare_validated_creatives",
    "normalize_sha256",
    "strip_generic_cta_and_boilerplate",
    "validate_creative_fingerprint",
]
