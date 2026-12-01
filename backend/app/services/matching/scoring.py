from types import MappingProxyType

from backend.app.services.matching.schemas import (
    Contradiction,
    MatchCandidate,
    MatchClass,
    MatchSignal,
    ProductMatch,
    ProductProfile,
    SignalName,
)
from backend.app.services.matching.text import set_similarity, text_similarity
from backend.app.services.matching.visual import compare_visuals

FORMULA_VERSION = "product-match-v1.0"
WEIGHTS = MappingProxyType({
    "text": 30, "brand": 15, "model": 20, "category": 10,
    "colors": 5, "materials": 5, "features": 5, "visual": 10,
})
_CONTRADICTIONS: tuple[tuple[SignalName, int, int], ...] = (
    ("brand", 25, 39), ("model", 20, 59), ("category", 25, 29),
    ("colors", 5, 79), ("materials", 10, 69),
)
_CORROBORATION_FIELDS: tuple[SignalName, ...] = ("brand", "category", "features")
_RELATED_FIELDS: tuple[SignalName, ...] = ("brand", "model", "category")


def _equal(first: str | None, second: str | None) -> float | None:
    if first is None or second is None:
        return None
    return 100.0 if first == second else 0.0


def _text(first: ProductProfile, second: ProductProfile) -> float | None:
    comparisons = [
        score for left in (first.name, *first.texts)
        for right in (second.name, *second.texts)
        if (score := text_similarity(left, right)) is not None
    ]
    return max(comparisons) if comparisons else None


def _classify(
    scores: dict[SignalName, float | None], total: float | None,
    contradictions: tuple[Contradiction, ...],
) -> MatchClass:
    text = scores["text"]
    if total is None or text is None:
        return "INSUFFICIENT_DATA"
    conflicts = {item.field for item in contradictions}
    if "category" in conflicts:
        return "UNRELATED_PRODUCT"
    if (
        not conflicts and total >= 65 and text >= 80
        and scores["brand"] == 100 and scores["model"] == 100
    ):
        return "SAME_PRODUCT_CANDIDATE"
    corroborated = any(
        (value := scores[field]) is not None and value >= 50
        for field in _CORROBORATION_FIELDS
    )
    if "brand" not in conflicts and total >= 40 and text >= 60 and corroborated:
        return "SIMILAR_PRODUCT"
    if text >= 35 or any(scores[field] == 100 for field in _RELATED_FIELDS):
        return "RELATED_PRODUCT"
    return "UNRELATED_PRODUCT"


def score_candidate(query: ProductProfile, candidate: MatchCandidate) -> ProductMatch:
    other = candidate.profile
    visual = compare_visuals(query.visuals, other.visuals)
    scores: dict[SignalName, float | None] = {
        "text": _text(query, other), "brand": _equal(query.brand, other.brand),
        "model": _equal(query.model, other.model),
        "category": text_similarity(query.category, other.category),
        "colors": set_similarity(query.colors, other.colors),
        "materials": set_similarity(query.materials, other.materials),
        "features": set_similarity(query.features, other.features), "visual": visual.score,
    }
    # Subcategory corroborates within a shared parent; it is never substituted
    # for an unknown parent or used as another independent weighted signal.
    if scores["category"] == 100:
        subcategory = text_similarity(query.subcategory, other.subcategory)
        if subcategory is not None:
            scores["category"] = subcategory
    signals = tuple(
        MatchSignal(
            field=field, score=None if value is None else round(value, 4),
            weight=WEIGHTS[field],
            contribution=None if value is None else round(WEIGHTS[field] * value / 100, 4),
        )
        for field, value in scores.items()
    )
    evidence_weight = sum(signal.weight for signal in signals if signal.score is not None)
    base = (
        round(sum(signal.contribution or 0 for signal in signals), 4)
        if evidence_weight else None
    )
    contradictions = tuple(
        Contradiction(field=field, code=f"{field.upper()}_MISMATCH", penalty=penalty, score_cap=cap)
        for field, penalty, cap in _CONTRADICTIONS if scores[field] == 0
    )
    penalty = sum(item.penalty for item in contradictions)
    cap = min((item.score_cap for item in contradictions), default=None)
    total = (
        round(min(max(0, base - penalty), 100 if cap is None else cap), 4)
        if base is not None else None
    )
    classification = _classify(scores, total, contradictions)
    reasons = [
        "FIXED_WEIGHTS_MISSING_SIGNALS_UNSCORED", "HEURISTIC_NOT_PROBABILITY",
        "SAME_REQUIRES_BRAND_MODEL_TEXT_WITHOUT_CONTRADICTIONS", classification,
    ]
    if visual.score is not None:
        reasons.append("VISUAL_ASSET_SIMILARITY_IS_NOT_PRODUCT_IDENTITY")
    if query.uncertainties or other.uncertainties:
        reasons.append("RECOGNITION_HAS_UNCERTAINTIES")
    return ProductMatch(
        provider=candidate.provider, library_id=candidate.library_id,
        classification=classification, matching_score=total,
        text_score=scores["text"], visual_score=visual.score,
        formula_version=FORMULA_VERSION, query_origin=query.origin,
        candidate_origin=other.origin, signals=signals, visual=visual,
        evidence_weight=evidence_weight, base_score=base, penalty=penalty,
        score_cap=cap, contradictions=contradictions, reason_codes=tuple(reasons),
    )
