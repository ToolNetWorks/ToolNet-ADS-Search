import pytest
from pydantic import ValidationError

from backend.app.providers.gateway.schemas import NormalizedAd
from backend.app.services.matching import (
    MatchingInputError,
    ProductProfile,
    ProductProfileNormalizer,
    VisualFingerprint,
)
from backend.app.services.matching.text import (
    normalize_model,
    set_similarity,
    text_similarity,
)
from backend.app.services.search.schemas import SearchQuery
from tests.fixtures.matching import (
    DHASH,
    IMAGE_SHA,
    image_result,
    product,
    video_result,
)


@pytest.mark.parametrize("query", [" DÉP   nam ", SearchQuery(keyword="Dép nam", mode="product")])
def test_keyword_entry_reuses_search_normalization_without_guessing_attributes(query):
    profile = ProductProfileNormalizer.from_keyword(query)
    assert profile.name == "dep nam" and profile.origin == "keyword"
    assert profile.brand is profile.model is profile.category is None
    assert profile.visuals == ()


@pytest.mark.parametrize("query", ["", " ", "!!!", "x" * 251])
def test_invalid_keywords_are_rejected_by_search_contract(query):
    with pytest.raises(ValidationError):
        ProductProfileNormalizer.from_keyword(query)


def test_canonical_profile_is_idempotent_preserves_model_identifiers_and_deduplicates():
    profile = ProductProfile(
        name=" BÌNH giữ nhiệt ", brand=" Atlas ", model=" Ｔ-５００ ",
        colors=("Xanh navy", "xanh NAVY"), materials=("không xác định từ ảnh",),
        features=("Nắp vặn", "NẮP VẶN"),
    )
    assert profile.name == "binh giu nhiet" and profile.model == "t-500"
    assert profile.colors == ("xanh navy",) and profile.materials == ()
    assert profile.features == ("nap van",)
    assert ProductProfile.model_validate(profile.model_dump()) == profile
    assert normalize_model("T500") != profile.model


@pytest.mark.parametrize("value", ["unknown", "UNKNOWN from image", "n/a", "không rõ", "không xác định từ ảnh", "???"])
def test_unknown_attributes_are_missing_instead_of_invented_values(value):
    profile = ProductProfile(name=value, brand=value, model=value, category=value, colors=(value,))
    assert profile.name is profile.brand is profile.model is profile.category is None
    assert profile.colors == ()


def test_image_result_uses_existing_normalized_sha_and_only_supplied_dhash():
    result = image_result()
    profile = ProductProfileNormalizer().from_image(result, perceptual_hash=DHASH)
    assert profile.origin == "image_recognition" and profile.model == "t-500"
    assert profile.visuals[0].sha256 == result.image_sha256
    assert profile.visuals[0].perceptual_hash == DHASH
    assert ProductProfileNormalizer().from_image(result).visuals[0].perceptual_hash is None
    assert "dep sandal" not in str(profile.model_dump())  # Ignore alternative keywords.


def test_video_result_uses_frames_not_whole_video_hash():
    result = video_result()
    profile = ProductProfileNormalizer().from_video(result, perceptual_hashes={IMAGE_SHA: DHASH})
    assert profile.origin == "video_recognition"
    assert [item.sha256 for item in profile.visuals] == [item.sha256 for item in result.analyzed_frames]
    assert all(item.kind == "video_frame" and item.sha256 != result.video_sha256 for item in profile.visuals)
    assert profile.visuals[0].perceptual_hash is None and profile.visuals[1].perceptual_hash == DHASH
    with pytest.raises(MatchingInputError):
        ProductProfileNormalizer().from_video(result, perceptual_hashes={result.video_sha256: DHASH})


@pytest.mark.parametrize("factory", [image_result, video_result])
@pytest.mark.parametrize("name", [None, "unknown", "không xác định từ ảnh"])
def test_null_primary_product_does_not_promote_overlay_or_keyword_suggestions(factory, name):
    result = factory(product_name=name, brand="Overlay Seller", primary_keyword="Buy now")
    normalizer = ProductProfileNormalizer()
    profile = normalizer.from_image(result) if factory is image_result else normalizer.from_video(result)
    assert profile.name is profile.brand is profile.model is profile.category is None
    assert profile.colors == profile.features == () and profile.visuals


def test_ads_only_use_known_text_contract_and_bound_each_field():
    ad = NormalizedAd(
        provider="fixture", library_id="1", title="Bình giữ nhiệt", body="x" * 5000,
        page_name="Atlas", brand="fabricated-extra", model="fabricated-extra",
        media=[{"type": "image", "url": "https://media.test/private?sig=secret"}],
    )
    before = ad.model_dump()
    candidate = ProductProfileNormalizer.from_ad(ad)
    assert candidate.profile.name is candidate.profile.brand is candidate.profile.model is None
    assert candidate.profile.texts == ("binh giu nhiet", "x" * 4000)
    assert candidate.profile.visuals == () and "sig=" not in candidate.model_dump_json()
    assert ad.model_dump() == before
    enriched = ProductProfileNormalizer.from_ad(ad, evidence=product())
    assert enriched.profile.brand == "atlas" and enriched.profile.evidence_reference


@pytest.mark.parametrize("changes", [
    {"sha256": "not-a-hash"}, {"perceptual_hash": "0" * 17},
    {"kind": "video"}, {"algorithm": "phash64"}, {},
])
def test_malformed_or_incompatible_fingerprints_are_rejected(changes):
    with pytest.raises(ValidationError):
        VisualFingerprint(**changes)


@pytest.mark.parametrize("changes", [
    {"name": "x" * 251}, {"texts": ("x" * 4001,)}, {"colors": ("red",) * 21},
    {"visuals": (VisualFingerprint(sha256=IMAGE_SHA),) * 5},
    {"recognition_confidence": float("nan")}, {"surprise": "ignored?"},
])
def test_profile_limits_fail_before_scoring(changes):
    with pytest.raises(ValidationError):
        ProductProfile(**changes)


@pytest.mark.parametrize("first,second,expected", [
    ("Dép nam", "DEP NAM", 100), ("dép", "đẹp", 100),
    ("bình giữ nhiệt", "túi giữ nhiệt", 200 / 3), ("dep", "depot", 0),
    ("abc", "xyz", 0), (None, "abc", None), ("???", "abc", None),
])
def test_text_similarity_has_token_boundaries_and_explicit_missing_values(first, second, expected):
    result = text_similarity(first, second)
    if expected is None:
        assert result is None
        return
    assert result == pytest.approx(expected)


def test_set_similarity_does_not_double_count_repeated_features():
    assert set_similarity(("red", "red"), ("red",)) == 100
    assert set_similarity((), ("red",)) is None
