from collections.abc import Mapping, Sequence

from backend.app.providers.gateway.schemas import NormalizedAd
from backend.app.services.matching.exceptions import MatchingInputError
from backend.app.services.matching.normalization import ProductProfileNormalizer
from backend.app.services.matching.schemas import (
    MatchCandidate,
    MatchingResults,
    ProductMatch,
    ProductProfile,
)
from backend.app.services.matching.scoring import FORMULA_VERSION, score_candidate

_CLASS_ORDER = {
    "SAME_PRODUCT_CANDIDATE": 0, "SIMILAR_PRODUCT": 1, "RELATED_PRODUCT": 2,
    "INSUFFICIENT_DATA": 3, "UNRELATED_PRODUCT": 4,
}


def _rank_key(item: ProductMatch) -> tuple[int, float, int, str, str]:
    return (
        _CLASS_ORDER[item.classification],
        -(item.matching_score if item.matching_score is not None else -1),
        -item.evidence_weight, item.provider, item.library_id,
    )


class ProductMatchingService:
    """Pure offline ranking of already obtained candidates, with no IO or clients."""

    MAX_CANDIDATES = 1000

    def match(
        self, query: ProductProfile, candidates: Sequence[MatchCandidate]
    ) -> MatchingResults:
        if len(candidates) > self.MAX_CANDIDATES:
            raise MatchingInputError()
        seen: set[tuple[str, str]] = set()
        scored = []
        for candidate in candidates:
            key = (candidate.provider, candidate.library_id)
            if key in seen:
                continue
            seen.add(key)
            scored.append(score_candidate(query, candidate))
        return MatchingResults(
            items=tuple(sorted(scored, key=_rank_key)), input_count=len(candidates),
            duplicate_count=len(candidates) - len(seen), formula_version=FORMULA_VERSION,
        )

    def match_ads(
        self, query: ProductProfile, ads: Sequence[NormalizedAd], *,
        evidence: Mapping[tuple[str, str], ProductProfile] | None = None,
    ) -> MatchingResults:
        """Accept SearchResults.items directly; retain the caller's page/cursor scope."""
        if len(ads) > self.MAX_CANDIDATES:
            raise MatchingInputError()
        profiles = {} if evidence is None else evidence
        if set(profiles) - {(ad.provider, ad.library_id) for ad in ads}:
            raise MatchingInputError()
        return self.match(query, tuple(
            ProductProfileNormalizer.from_ad(
                ad, evidence=profiles.get((ad.provider, ad.library_id))
            ) for ad in ads
        ))
