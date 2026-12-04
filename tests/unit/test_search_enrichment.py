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
    assert merged.media_sources == {media.url: "toolzerhub" for media in secondary.media}
    assert merged.eu_total_reach == primary.eu_total_reach
    assert merged.field_sources["eu_total_reach"] == "meta_official"
    assert not {"media", "cta", "landing_page", "variants"} & missing_groups(merged)
