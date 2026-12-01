from dataclasses import replace

import pytest
from pydantic import SecretStr

from backend.app.core.config import Settings
from backend.app.services.media.sources import VideoSourceRegistry, VideoURLResolver
from backend.app.services.media.sources.adapters.direct import DirectVideoAdapter
from backend.app.services.media.sources.exceptions import (
    VideoSourceContractError,
    VideoSourceError,
    VideoSourceSecurityError,
    VideoURLDisabledError,
)
from tests.fixtures.video_sources import fixture_contract, source_settings


@pytest.mark.parametrize(
    "url,platform,kind,video_id,canonical",
    [
        (
            "https://facebook.com/reel/123?fbclid=private#comments",
            "facebook",
            "reel",
            "123",
            "https://www.facebook.com/reel/123/",
        ),
        (
            "https://m.facebook.com/reels/456/",
            "facebook",
            "reel",
            "456",
            "https://www.facebook.com/reel/456/",
        ),
        (
            "https://www.facebook.com/watch/?v=789&utm_source=fixture",
            "facebook",
            "video",
            "789",
            "https://www.facebook.com/watch/?v=789",
        ),
        (
            "https://facebook.com/Page.Name/videos/12345/",
            "facebook",
            "video",
            "12345",
            "https://www.facebook.com/watch/?v=12345",
        ),
        (
            "https://www.tiktok.com/@fixture.user/video/123456?share_id=private",
            "tiktok",
            "video",
            "123456",
            "https://www.tiktok.com/@fixture.user/video/123456",
        ),
        (
            "https://www.instagram.com/reel/AbC_123-/?igsh=private",
            "instagram",
            "reel",
            "AbC_123-",
            "https://www.instagram.com/reel/AbC_123-/",
        ),
    ],
)
def test_classify_only_known_video_paths_and_strip_social_tracking(
    url, platform, kind, video_id, canonical
):
    result = VideoURLResolver().resolve(url)
    assert result.source_platform == platform
    assert result.video_kind == kind
    assert result.source_video_id == video_id
    assert result.normalized_source_url == canonical
    assert result.fetch_url == canonical
    assert "private" not in repr(result)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not a URL",
        "http://facebook.com/reel/123",
        "file:///etc/passwd",
        "https://user:password@facebook.com/reel/123",
        "https://@facebook.com/reel/123",
        "https://facebook.com:8443/reel/123",
        "https://facebook.com:bad/reel/123",
        "https://facebook.com.evil.test/reel/123",
        "https://evilfacebook.com/reel/123",
        "https://facebook.com./reel/123",
        "https://facebook.com%2eevil.test/reel/123",
        "https://facebook.com\\@evil.test/reel/123",
        "https://facebook.com/reel/12\n3",
        "https://localhost/video.mp4",
        "https://127.0.0.1/video.mp4",
        "https://[::1]/video.mp4",
        "https://[fe80::1%25eth0]/video.mp4",
        "https://2130706433/video.mp4",
        "https://0x7f000001/video.mp4",
        "https://metadata.google.internal/video.mp4",
        "https://facebook.com/reel/not-an-id",
        "https://facebook.com/watch/?v=1&v=2",
        "https://facebook.com/some-page",
        "https://www.tiktok.com/@fixture/live",
        "https://instagram.com/p/AbC_123/",
        "https://unknown.test/file.mp4",
        "https://facebook.com/%GG",
        "https://fácebook.com/reel/123",
        "https://facebook.com/watch/?" + "a=1&" * 101,
    ],
)
def test_unsupported_or_malicious_url_never_resolves(url):
    with pytest.raises(VideoSourceError):
        VideoURLResolver().resolve(url)


def test_signed_direct_query_and_path_are_preserved_for_fetch_but_never_in_repr():
    url = "https://MEDIA.test/private-path-token/video.mp4?sig=A%2Fb%2B%3D&expires=10&x=1&x=2#private-fragment"
    result = VideoURLResolver(direct_hosts=frozenset({"media.test"})).resolve(url)
    assert result.fetch_url == url.replace("MEDIA.test", "media.test").split("#", 1)[0]
    assert result.normalized_source_url == "https://media.test/[media]"
    assert result.source_video_id is None
    assert "sig=" not in repr(result) and "private-path-token" not in repr(result)


def test_gateway_media_classification_does_not_invent_a_video_id_or_permission():
    result = VideoURLResolver().resolve(
        "https://cdn.test/private/file?sig=fixture", ads_media=True
    )
    assert result.source_platform == "ads_api" and result.video_kind == "ad_video"
    assert result.source_video_id is None
    assert result.normalized_source_url == "https://cdn.test/[media]"
    with pytest.raises(VideoSourceContractError):
        VideoSourceRegistry(source_settings()).get("ads_api")


@pytest.mark.parametrize(
    "platform", ["facebook", "instagram", "tiktok", "direct", "ads_api"]
)
def test_all_adapters_are_disabled_by_default(platform):
    with pytest.raises(VideoURLDisabledError):
        VideoSourceRegistry(Settings(_env_file=None)).get(platform)


@pytest.mark.parametrize(
    "platform", ["facebook", "instagram", "tiktok", "direct", "ads_api"]
)
def test_flags_alone_do_not_create_a_contract(platform):
    settings = source_settings(
        video_source_facebook_enabled=True,
        video_source_instagram_enabled=True,
        video_source_tiktok_enabled=True,
    )
    with pytest.raises(VideoSourceContractError):
        VideoSourceRegistry(settings).get(platform)


def test_registry_does_not_enable_a_social_downloader_from_a_contract_shaped_object():
    with pytest.raises(VideoSourceContractError):
        VideoSourceRegistry(
            source_settings(), contracts=[fixture_contract(platform="facebook")]
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"contract_reference": ""},
        {"permission_reference": ""},
        {"allowed_media_hosts": frozenset()},
        {"allowed_media_hosts": frozenset({"*.test"})},
        {"allowed_media_hosts": frozenset({"localhost"})},
        {"allowed_media_hosts": frozenset({"127.0.0.1"})},
        {"headers": (("Cookie", SecretStr("fixture-only-cookie")),)},
        {"headers": (("Host", SecretStr("internal.test")),)},
        {"headers": (("Authorization", SecretStr("fixture")),)},
        {
            "credential_host": "media.test",
            "headers": (("Authorization", SecretStr("fixture\r\ninjected")),),
        },
    ],
)
def test_direct_contract_requires_explicit_exact_hosts_permissions_and_safe_headers(
    changes,
):
    with pytest.raises(VideoSourceError):
        DirectVideoAdapter(replace(fixture_contract(), **changes))


@pytest.mark.asyncio
async def test_direct_adapter_checks_grant_instead_of_treating_url_knowledge_as_permission():
    resolver = VideoURLResolver(direct_hosts=frozenset({"media.test", "other.test"}))
    contract = fixture_contract()
    adapter = DirectVideoAdapter(contract)
    source = resolver.resolve("https://media.test/file.mp4?sig=fixture")
    media = await adapter.resolve(source)
    assert media.url == source.fetch_url
    with pytest.raises(VideoSourceSecurityError):
        await adapter.resolve(resolver.resolve("https://other.test/file.mp4"))
    with pytest.raises(VideoSourceContractError):
        await DirectVideoAdapter().resolve(source)
    with pytest.raises(VideoSourceContractError):
        DirectVideoAdapter(fixture_contract(platform="ads_api"))


def test_defaults_and_download_limits_are_bounded():
    settings = Settings(_env_file=None)
    assert not settings.video_url_enabled
    assert settings.video_download_timeout == 60
    assert settings.video_download_max_redirects == 3
    assert settings.video_download_max_concurrent_jobs == 1
    assert not any(
        [
            settings.video_source_facebook_enabled,
            settings.video_source_instagram_enabled,
            settings.video_source_tiktok_enabled,
            settings.video_source_direct_enabled,
        ]
    )
    assert settings.video_max_bytes == 104857600 and settings.video_max_duration == 180
    for values in [
        {"video_download_timeout": 0},
        {"video_download_timeout": float("inf")},
        {"video_download_max_redirects": 6},
        {"video_download_max_concurrent_jobs": 0},
    ]:
        with pytest.raises(ValueError):
            Settings(_env_file=None, **values)
