from backend.app.providers.gateway.schemas import SearchRequest
from backend.app.schemas.ads import META_PUBLISHER_PLATFORMS, NormalizedAd


def test_normalized_ad_accepts_legacy_platforms_and_emits_canonical_field() -> None:
    ad = NormalizedAd.model_validate(
        {
            "provider": "toolzerhub",
            "library_id": "legacy-platforms-001",
            "platforms": [
                "Facebook",
                "Instagram",
                "WhatsApp",
                "Messenger",
                "Threads",
                "Audience_Network",
                "Facebook",
            ],
            "message_destination_app": "whatsapp",
        }
    )

    assert ad.publisher_platforms == list(META_PUBLISHER_PLATFORMS)
    assert ad.platforms == ad.publisher_platforms
    payload = ad.model_dump()
    assert payload["publisher_platforms"] == list(META_PUBLISHER_PLATFORMS)
    assert "platforms" not in payload
    assert payload["message_destination_app"] == "whatsapp"
    assert payload["messaging_destinations"] == []


def test_normalized_ad_prefers_canonical_platforms_when_both_names_are_present() -> None:
    ad = NormalizedAd.model_validate(
        {
            "provider": "toolzerhub",
            "library_id": "canonical-platforms-001",
            "publisher_platforms": ["instagram"],
            "platforms": ["facebook"],
        }
    )

    assert ad.publisher_platforms == ["instagram"]
    assert "platforms" not in ad.model_dump()


def test_placement_platform_does_not_infer_a_message_destination() -> None:
    ad = NormalizedAd.model_validate(
        {
            "provider": "toolzerhub",
            "library_id": "placement-is-not-destination-001",
            "publisher_platforms": ["whatsapp"],
            "landing_url": "https://wa.me/84900000000",
        }
    )

    assert ad.publisher_platforms == ["whatsapp"]
    assert ad.messaging_destinations == []
    assert ad.message_destination_app is None


def test_gateway_search_platform_filter_accepts_multi_platform_contract() -> None:
    request = SearchRequest(
        keyword="shoes",
        publisher_platforms=" Facebook,instagram,facebook ",
    )

    assert request.publisher_platforms == ["facebook", "instagram"]
    assert request.get_publisher_platforms_param() == "facebook,instagram"
