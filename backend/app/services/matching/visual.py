from backend.app.services.matching.schemas import VisualComparison, VisualFingerprint
from backend.app.services.media.fingerprint import hamming_distance, is_similar


def compare_visuals(
    query: tuple[VisualFingerprint, ...], candidates: tuple[VisualFingerprint, ...]
) -> VisualComparison:
    nearest: tuple[int, int, int] | None = None
    for query_index, first in enumerate(query):
        for candidate_index, second in enumerate(candidates):
            if first.sha256 is not None and first.sha256 == second.sha256:
                return VisualComparison(
                    score=100, method="sha256", query_index=query_index,
                    candidate_index=candidate_index,
                )
            if first.perceptual_hash is None or second.perceptual_hash is None:
                continue
            distance = hamming_distance(first.perceptual_hash, second.perceptual_hash)
            pair = (distance, query_index, candidate_index)
            if nearest is None or pair < nearest:
                nearest = pair
    if nearest is None:
        # Different SHA-256 values say nothing about visual product similarity.
        return VisualComparison()
    distance, query_index, candidate_index = nearest
    first, second = query[query_index], candidates[candidate_index]
    assert first.perceptual_hash is not None and second.perceptual_hash is not None
    score = (
        100 * (1 - distance / 64)
        if is_similar(first.perceptual_hash, second.perceptual_hash) else 0
    )
    return VisualComparison(
        score=score, method="dhash64", hamming_distance=distance,
        query_index=query_index, candidate_index=candidate_index,
    )
