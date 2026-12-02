"""Domain exceptions for Burst Index & Scaling Score analytics."""

from backend.app.services.analytics.exceptions import (
    InvalidScoringQueryError,
    ScoringError,
    ScoringTargetNotFoundError,
)

__all__ = [
    "InvalidScoringQueryError",
    "ScoringError",
    "ScoringTargetNotFoundError",
]
