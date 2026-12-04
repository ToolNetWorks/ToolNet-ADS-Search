"""Offline tests for missing-field detection and identity-safe source merging."""

from __future__ import annotations

from backend.app.schemas.ads import AdMedia, NormalizedAd
from backend.app.services.search.enrichment import (
    GROUPS,
    merge_official_ad,
    missing_groups,
)


def make_ad(
    *, provider: str = "meta_official", library_id: str = "1001", page_id: str = "2001",
    **overrides,
) -> NormalizedAd:
    payload = {
        "provider": provider,
        "library_id": library_id,
        "page_id": page_id,
        "page_name": "Shop",
        "page_likes": 0,
        "title": "Shoes",
        "body": "Leather shoes",
        "description": "Free shipping",
        "cta_text": "Shop now",
        "landing_url": "https://shop.example/product",
        "media": [AdMedia(type="image", url="https://cdn.example/image.jpg")],
        "creative_variants": [{"title": "Shoes"}],
        "target_gender": "all",
        "target_ages": ["18-65"],
        "target_locations": ["DE"],
        "eu_total_reach": 100,
        "age_country_gender_reach_breakdown": [{"country": "DE", "reach": 100}],
        "beneficiary_payers": [{"beneficiary": "Shop"}],
        "impressions": {"lower": 1000, "upper": 2000},
        "spend": {"lower": 10, "upper": 20},
        "field_sources": {"library_id": provider, "page_id": provider},
    }
    payload.update(overrides)
    return NormalizedAd(**payload)

def test_complete_ad_has_no_missing_groups():
    assert missing_groups(make_ad()) == set()

def test_missing_groups_are_reported_per_business_area():
    ad = NormalizedAd(provider="meta_official", library_id="1", page_id="2")
    assert missing_groups(ad) == set(GROUPS)

def test_zero_and_false_values_are_supplied_but_empty_collections_are_missing():
    ad = make_ad(
        eu_total_reach=0,
        target_locations=[],
        media=[],
        creative_variants=[],
    )
    missing = missing_groups(ad)
    assert "reach" not in missing
    assert "targeting" not in missing  # target_gender remains supplied
    assert "media" in missing
    assert "variants" in missing

def test_merge_requires_the_same_library_id_and_page_id():
    primary = make_ad(media=[])
    other_page = make_ad(provider="toolzerhub", page_id="9999", media=[
        AdMedia(type="image", url="https://cdn.example/wrong.jpg"),
    ])
    assert merge_official_ad(primary, other_page) is primary

def test_merge_adds_only_missing_fields_and_never_overwrites_known_values():
    primary = make_ad(media=[], title="Official title")
    secondary = make_ad(
        provider="toolzerhub",
        title="Gateway title",
        media=[AdMedia(type="image", url="https://cdn.example/rich.jpg")],
        landing_url=None,
    )

    merged = merge_official_ad(primary, secondary)

    assert merged.provider == "auto"
    assert merged.title == "Official title"
    assert merged.landing_url == "https://shop.example/product"
    assert merged.media[0].url == "https://cdn.example/rich.jpg"
    assert merged.field_sources["title"] == "meta_official"
    assert merged.field_sources["media"] == "toolzerhub"
    assert merged.data_sources == ["meta_official", "toolzerhub"]

def test_merge_returns_primary_when_secondary_adds_nothing():
    primary = make_ad()
    assert merge_official_ad(primary, make_ad(provider="toolzerhub")) is primary


def test_gateway_supplements_image_video_cta_landing_and_creatives_with_source_ownership():
    primary = make_ad(media=[], cta_text=None, landing_url=None, creative_variants=None)
    secondary = make_ad(
        provider="toolzerhub",
        media=[
            AdMedia(type="image", url="https://cdn.example/image.jpg"),
            AdMedia(type="video", url="https://cdn.example/video.mp4", thumbnail_url="https://cdn.example/thumb.jpg"),
        ],
        cta_text="Shop now",
        landing_url="https://shop.example/product",
        creative_variants=[{"title": "Cotton shirt", "landing_url": "https://shop.example/variant"}],
        eu_total_reach=999,
    )

    merged = merge_official_ad(primary, secondary)

    for field in ("media", "cta_text", "landing_url", "creative_variants"):
        assert getattr(merged, field) == getattr(secondary, field)
        assert merged.field_sources[field] == "toolzerhub"
    assert all(merged.media_sources[media.url] == "toolzerhub" for media in secondary.media)
    assert merged.media_sources[secondary.media[-1].thumbnail_url] == "toolzerhub"
    assert merged.eu_total_reach == primary.eu_total_reach
    assert merged.field_sources["eu_total_reach"] == "meta_official"
    assert not {"media", "cta", "landing_page", "variants"} & missing_groups(merged)


def test_partial_video_and_page_profile_require_supplementation():
    ad = make_ad(display_format="VIDEO", page_likes=None, creative_variants=None, creative_count=3)
    assert {"media", "fanpage", "variants"} <= missing_groups(ad)
    video = ad.model_copy(update={"media": [AdMedia(type="video", url="https://cdn.example/ad.mp4")]})
    assert "thumbnails" in missing_groups(video)


def test_repeated_merge_preserves_existing_sources_and_adds_missing_video_thumbnail():
    from backend.app.services.search.orchestration import storage_records
    from backend.app.services.search.schemas import SearchAd

    primary = make_ad(media=[AdMedia(type="video", url="https://cdn.example/ad.mp4")], cta_text=None)
    first = merge_official_ad(primary, make_ad(provider="toolzerhub", cta_text="Buy now"))
    second = merge_official_ad(first, make_ad(provider="serpapi", media=[
        AdMedia(type="video", url="https://cdn.example/ad.mp4", thumbnail_url="https://cdn.example/thumb.jpg"),
    ], page_avatar_url="https://cdn.example/avatar.jpg"))
    assert second.field_sources["title"] == "meta_official"
    assert second.field_sources["cta_text"] == "toolzerhub"
    assert second.field_sources["page_avatar_url"] == "serpapi"
    assert second.media_sources["https://cdn.example/ad.mp4"] == "meta_official"
    assert second.media_sources["https://cdn.example/thumb.jpg"] == "serpapi"
    parts = {part.provider: part for part in storage_records(SearchAd.model_validate(second.model_dump()),
             frozenset({"meta_official", "toolzerhub", "serpapi"}))}
    assert parts["meta_official"].media[0].thumbnail_url is None
    assert parts["serpapi"].media[0].thumbnail_url == "https://cdn.example/thumb.jpg"
    assert parts["toolzerhub"].cta_text == "Buy now"
