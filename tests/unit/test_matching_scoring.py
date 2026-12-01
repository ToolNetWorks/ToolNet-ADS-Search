import itertools

import pytest

from backend.app.services.matching import (
    ProductMatchingService,
    ProductProfile,
    VisualFingerprint,
)
from backend.app.services.matching.scoring import (
    FORMULA_VERSION,
    WEIGHTS,
    score_candidate,
)
from backend.app.services.matching.visual import compare_visuals
from tests.fixtures.matching import DHASH, IMAGE_SHA, OTHER_SHA, candidate, product


def test_full_evidence_exact_product_is_only_a_candidate_and_formula_is_reproducible():
    match = score_candidate(product(), candidate())
    assert match.classification == "SAME_PRODUCT_CANDIDATE"
    assert match.matching_score == match.base_score == 100
    assert match.evidence_weight == sum(WEIGHTS.values()) == 100
    assert match.formula_version == FORMULA_VERSION
    assert match.penalty == 0 and match.contradictions == ()
    assert sum(signal.contribution for signal in match.signals) == 100
    assert "HEURISTIC_NOT_PROBABILITY" in match.reason_codes
    with pytest.raises(TypeError):
        WEIGHTS["text"] = 99


@pytest.mark.parametrize("name", ["Bình giữ nhiệt", "Dép", "Apple"])
def test_keyword_identity_alone_never_means_same_product(name):
    query = ProductProfile(origin="keyword", name=name)
    result = score_candidate(query, candidate(profile=query))
    assert result.matching_score == 30 and result.classification == "RELATED_PRODUCT"
    assert result.visual_score is None and result.evidence_weight == 30
    assert all(signal.score is None and signal.contribution is None for signal in result.signals[1:])


@pytest.mark.parametrize("changes,field,penalty,cap", [
    ({"brand": "Other"}, "brand", 25, 39),
    ({"model": "T-501"}, "model", 20, 59),
    ({"category": "Túi xách"}, "category", 25, 29),
    ({"colors": ("đỏ",)}, "colors", 5, 79),
    ({"materials": ("nhựa",)}, "materials", 10, 69),
])
def test_contradictions_block_same_even_with_identical_image(changes, field, penalty, cap):
    result = score_candidate(product(), candidate(**changes))
    contradiction = result.contradictions[0]
    assert contradiction.field == field and contradiction.penalty == penalty
    assert result.matching_score <= cap and result.visual_score == 100
    assert result.matching_score == min(max(0, result.base_score - penalty), cap)
    assert result.classification != "SAME_PRODUCT_CANDIDATE"


def test_different_products_with_shared_keyword_are_unrelated_with_category_evidence():
    first = ProductProfile(name="Bình giữ nhiệt", category="Bình đựng nước")
    second = ProductProfile(name="Túi giữ nhiệt", category="Túi xách")
    result = score_candidate(first, candidate(profile=second))
    assert result.text_score > 60 and result.classification == "UNRELATED_PRODUCT"
    assert result.contradictions[0].code == "CATEGORY_MISMATCH"


def test_subcategory_disagreement_is_not_hidden_by_shared_parent():
    first = product(subcategory="bình trẻ em")
    second = candidate(subcategory="cốc du lịch")
    assert score_candidate(first, second).classification == "UNRELATED_PRODUCT"


def test_same_brand_different_model_can_be_similar_but_not_same():
    result = score_candidate(product(), candidate(model="T-501"))
    assert result.classification == "SIMILAR_PRODUCT" and result.matching_score == 59


def test_unbranded_products_with_multiple_matching_attributes_can_be_similar():
    profile = product(brand=None, model=None)
    result = score_candidate(profile, candidate(profile=profile))
    assert result.classification == "SIMILAR_PRODUCT" and result.matching_score == 65


@pytest.mark.parametrize("query,other", [
    (ProductProfile(), ProductProfile()),
    (ProductProfile(brand="Atlas"), ProductProfile(brand="Atlas")),
    (ProductProfile(name="Bình"), ProductProfile()),
])
def test_missing_evidence_remains_insufficient_and_unknown_scores_are_null(query, other):
    result = score_candidate(query, candidate(profile=other))
    assert result.classification == "INSUFFICIENT_DATA" and result.visual_score is None
    if query.brand is None:
        assert result.matching_score is None


def test_known_different_names_have_real_zero_scores():
    result = score_candidate(ProductProfile(name="Bình"), candidate(profile=ProductProfile(name="Giày")))
    assert result.classification == "UNRELATED_PRODUCT" and result.matching_score == 0


@pytest.mark.parametrize("sha,dhash", [(IMAGE_SHA, None), (None, DHASH)])
def test_visual_identity_alone_is_insufficient(sha, dhash):
    profile = ProductProfile(visuals=(VisualFingerprint(sha256=sha, perceptual_hash=dhash),))
    result = score_candidate(profile, candidate(profile=profile))
    assert result.classification == "INSUFFICIENT_DATA" and result.visual_score == 100
    assert result.matching_score == 10


@pytest.mark.parametrize("distance,expected", [(0, 100), (1, 98.4375), (6, 90.625), (7, 0), (64, 0)])
def test_dhash_uses_existing_64_bit_distance_and_six_bit_threshold(distance, expected):
    first = VisualFingerprint(perceptual_hash="0" * 16)
    second = VisualFingerprint(perceptual_hash=f"{(1 << distance) - 1:016x}")
    visual = compare_visuals((first,), (second,))
    assert visual.score == expected and visual.hamming_distance == distance


def test_different_sha_values_without_dhash_do_not_invent_a_negative_visual_score():
    visual = compare_visuals((VisualFingerprint(sha256=IMAGE_SHA),), (VisualFingerprint(sha256=OTHER_SHA),))
    assert visual.score is None and visual.method == "unavailable"
    assert compare_visuals((), ()).score is None


def test_best_frame_pair_is_traceable_and_sha_takes_priority_over_dhash():
    query = (VisualFingerprint(perceptual_hash="0" * 16), VisualFingerprint(sha256=IMAGE_SHA))
    other = (VisualFingerprint(perceptual_hash="0" * 16), VisualFingerprint(sha256=IMAGE_SHA))
    visual = compare_visuals(query, other)
    assert visual.method == "sha256" and visual.query_index == visual.candidate_index == 1


def test_confidence_is_preserved_as_metadata_but_never_increases_matching_score():
    first = score_candidate(product(recognition_confidence=0.1), candidate())
    second = score_candidate(product(recognition_confidence=1), candidate())
    assert first == second
    uncertain = score_candidate(product(uncertainties=("model có thể đọc sai",)), candidate())
    assert uncertain.matching_score == first.matching_score
    assert "RECOGNITION_HAS_UNCERTAINTIES" in uncertain.reason_codes


def test_ranking_is_deterministic_dedup_is_only_provider_and_library_identity():
    query = product()
    records = [
        candidate("5", name="Giày", category="Giày"),
        candidate("4", profile=ProductProfile()),
        candidate("3", profile=ProductProfile(name=query.name)),
        candidate("2", model="T-501"), candidate("1"),
    ]
    service = ProductMatchingService()
    for order in itertools.permutations(records[:3]):
        result = service.match(query, [*order, *records[3:], records[3]])
        assert [item.library_id for item in result.items] == ["1", "2", "3", "4", "5"]
        assert result.input_count == 6 and result.duplicate_count == 1
    distinct_ads = service.match(query, [candidate("1"), candidate("2"), candidate("1", provider="other")])
    assert len(distinct_ads.items) == 3  # Same product/image does not deduplicate creatives.
    assert [(item.provider, item.library_id) for item in distinct_ads.items] == [
        ("fixture", "1"), ("fixture", "2"), ("other", "1"),
    ]


def test_all_attribute_conflicts_are_bounded_and_missing_signals_do_not_get_renormalized():
    result = score_candidate(product(), candidate(brand="other", model="other", category="other", colors=("other",), materials=("other",)))
    assert result.matching_score == 0 and len(result.contradictions) == 5
    sparse = score_candidate(product(visuals=()), candidate(visuals=()))
    assert sparse.matching_score == 90 and sparse.visual_score is None
