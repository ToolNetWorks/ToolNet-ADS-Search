"""Explainable Burst Index & Scaling Score analytics package."""

from backend.app.services.analytics.scoring.calculator import calculate_ad_scores
from backend.app.services.analytics.scoring.eligibility import (
    EligibilityDecision,
    are_observation_scopes_compatible,
    evaluate_future_tab_eligibility,
    evaluate_scoring_eligibility,
)
from backend.app.services.analytics.scoring.exceptions import (
    InvalidScoringQueryError,
    ScoringError,
    ScoringTargetNotFoundError,
)
from backend.app.services.analytics.scoring.schemas import (
    BURST_ALGORITHM_VERSION,
    DEFAULT_SCORING_LIMITATIONS,
    SCALING_ALGORITHM_VERSION,
    SCORING_ALGORITHM_VERSION,
    SCORING_CONFIG_VERSION,
    AdScoringResult,
    BatchScoringResult,
    BurstIndexWeights,
    EntityScoringSummary,
    EvidenceReference,
    ScalingScoreWeights,
    ScoreComponent,
    ScoringAlgorithmConfig,
    ScoringCandidateInputs,
    ScoringDataCoverage,
    ScoringStatus,
    TabEligibilityAssessment,
)
from backend.app.services.analytics.scoring.service import AdScoringService

__all__ = [
    "BURST_ALGORITHM_VERSION",
    "DEFAULT_SCORING_LIMITATIONS",
    "SCALING_ALGORITHM_VERSION",
    "SCORING_ALGORITHM_VERSION",
    "SCORING_CONFIG_VERSION",
    "AdScoringResult",
    "AdScoringService",
    "BatchScoringResult",
    "BurstIndexWeights",
    "EligibilityDecision",
    "EntityScoringSummary",
    "EvidenceReference",
    "InvalidScoringQueryError",
    "ScalingScoreWeights",
    "ScoreComponent",
    "ScoringAlgorithmConfig",
    "ScoringCandidateInputs",
    "ScoringDataCoverage",
    "ScoringError",
    "ScoringStatus",
    "ScoringTargetNotFoundError",
    "TabEligibilityAssessment",
    "are_observation_scopes_compatible",
    "calculate_ad_scores",
    "evaluate_future_tab_eligibility",
    "evaluate_scoring_eligibility",
]
