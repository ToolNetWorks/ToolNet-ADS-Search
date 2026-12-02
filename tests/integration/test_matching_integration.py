import pytest

from backend.app.providers.gateway.client import GatewayClient
from backend.app.providers.gateway.schemas import NormalizedAd
from backend.app.services.matching import (
    MatchingInputError,
    ProductMatchingService,
    ProductProfile,
    ProductProfileNormalizer,
)
from backend.app.services.media.recognition import VideoProductRecognitionService
from backend.app.services.media.video import VideoProcessingService
from backend.app.services.search.schemas import PaginationState, SearchAd, SearchResults
from backend.app.services.search.service import SearchService
from backend.app.services.vision.client import OpenAICompatibleVisionClient
from backend.app.services.vision.service import ProductRecognitionService
from tests.fixtures.matching import (
    DHASH,
    IMAGE_SHA,
    candidate,
    image_result,
    product,
    video_result,
)


@pytest.fixture(autouse=True)
def forbid_engine_or_upstream_calls(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Matching must not execute recognition, media processing, search or Gateway IO")

    for cls, methods in (
        (GatewayClient, ("search_ads", "get_ad_details", "get_page_ads")),
        (SearchService, ("search", "next_page", "get_ad_details")),
        (OpenAICompatibleVisionClient, ("analyze", "analyze_frames")),
        (ProductRecognitionService, ("recognize",)),
        (VideoProductRecognitionService, ("recognize",)),
        (VideoProcessingService, ("process",)),
    ):
        for method in methods:
            monkeypatch.setattr(cls, method, forbidden)


@pytest.mark.parametrize("source", ["keyword", "image", "video"])
def test_three_independent_inputs_rank_existing_ads_without_io(source):
    normalizer = ProductProfileNormalizer()
    if source == "keyword":
        profile = normalizer.from_keyword("Bình giữ nhiệt Atlas T-500")
    elif source == "image":
        profile = normalizer.from_image(image_result(), perceptual_hash=DHASH)
    else:
        profile = normalizer.from_video(video_result(), perceptual_hashes={IMAGE_SHA: DHASH})
    ads = [
        NormalizedAd(provider="fixture", library_id="2", title="Giày thể thao"),
        NormalizedAd(provider="fixture", library_id="1", title="Bình giữ nhiệt Atlas T-500"),
    ]
    result = ProductMatchingService().match_ads(profile, ads)
    assert [item.library_id for item in result.items] == ["1", "2"]
    assert result.items[0].classification == "RELATED_PRODUCT"
    assert result.items[0].visual_score is None  # Ad URL alone is not image evidence.
    enriched = ProductMatchingService().match_ads(profile, ads, evidence={("fixture", "1"): product()})
    assert enriched.items[0].classification == ("RELATED_PRODUCT" if source == "keyword" else "SAME_PRODUCT_CANDIDATE")
    assert len(enriched.items) == 2


def test_existing_search_result_items_are_consumed_without_changing_pagination():
    page = SearchResults(
        provider="fixture", count=2, items=[
            SearchAd(provider="fixture", library_id="1", title="Dép nam"),
            SearchAd(provider="fixture", library_id="2", body="Thịt trâu gác bếp"),
        ], has_next_page=True, next_cursor="caller-owned-cursor",
        pagination=PaginationState(query_fingerprint="a" * 64, next_cursor="caller-owned-cursor"),
    )
    before = page.model_dump()
    result = ProductMatchingService().match_ads(ProductProfileNormalizer.from_keyword("Dép nam"), page.items)
    assert result.scope == "provided_candidates" and result.items[0].library_id == "1"
    assert page.model_dump() == before and page.has_next_page


def test_ad_payload_urls_and_bodies_do_not_leak_to_explanations_or_logs(caplog):
    ad = NormalizedAd(
        provider="fixture", library_id="1", title="Bình giữ nhiệt",
        body="private customer body", page_url="https://source.test/private",
        media=[{"type": "video", "url": "https://media.test/private?sig=private-signature"}],
    )
    result = ProductMatchingService().match_ads(product(), [ad])
    serialized = result.model_dump_json() + repr(result) + caplog.text
    assert not any(value in serialized for value in ("private", "sig=", "https://", "base64"))


def test_empty_inputs_bounded_batches_and_unknown_evidence_keys():
    service = ProductMatchingService()
    assert service.match(ProductProfile(), []).items == ()
    assert service.match_ads(ProductProfile(), []).items == ()
    with pytest.raises(MatchingInputError):
        service.match(product(), [candidate()] * 1001)
    with pytest.raises(MatchingInputError):
        service.match_ads(product(), [NormalizedAd(provider="fixture", library_id="1")] * 1001)
    with pytest.raises(MatchingInputError):
        service.match_ads(product(), [], evidence={("wrong", "1"): product()})
    boundary = service.match(product(), [candidate()] * 1000)
    assert boundary.duplicate_count == 999


def test_duplicate_records_keep_first_without_merging_conflicting_evidence():
    result = ProductMatchingService().match(product(), [
        candidate(profile=ProductProfile()), candidate(),
    ])
    assert result.items[0].classification == "INSUFFICIENT_DATA"
    assert result.duplicate_count == 1
