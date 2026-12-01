from backend.app.services.matching.exceptions import MatchingInputError
from backend.app.services.matching.normalization import ProductProfileNormalizer
from backend.app.services.matching.schemas import (
    MatchCandidate,
    MatchingResults,
    ProductMatch,
    ProductProfile,
    VisualFingerprint,
)
from backend.app.services.matching.scoring import FORMULA_VERSION, WEIGHTS
from backend.app.services.matching.service import ProductMatchingService

__all__ = [
    "FORMULA_VERSION", "WEIGHTS", "MatchCandidate", "MatchingInputError", "MatchingResults",
    "ProductMatch", "ProductMatchingService", "ProductProfile", "ProductProfileNormalizer",
    "VisualFingerprint",
]
