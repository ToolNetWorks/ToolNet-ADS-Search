"""Pure URL classification, open-redirect safety, expiry detection, and filename builder."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

from backend.app.schemas.ads import AdMedia, NormalizedAd
from backend.app.schemas.media_download import (
    MediaDownloadAssetKind,
    MediaUrlClassification,
)
from backend.app.services.media.sources.exceptions import VideoSourceError
from backend.app.services.media.sources.resolver import (
    FACEBOOK_HOSTS,
    INSTAGRAM_HOSTS,
    TIKTOK_HOSTS,
)
from backend.app.services.media.sources.security import parse_https_url

_CREDENTIAL_QUERY_KEYS = frozenset(
    {
        "access_token",
        "api_key",
        "apikey",
        "x-api-key",
        "x_api_key",
        "x-internal-api-key",
        "authorization",
        "auth_token",
        "bearer",
        "client_secret",
        "password",
    }
)
_SOCIAL_PERMALINK_HOSTS = FACEBOOK_HOSTS | INSTAGRAM_HOSTS | TIKTOK_HOSTS
_EXTENSION_ALLOWLIST = {
    "video": frozenset({"mp4", "mov", "webm", "m4v"}),
    "image": frozenset({"jpg", "jpeg", "png", "webp"}),
    "thumbnail": frozenset({"jpg", "jpeg", "png", "webp"}),
}
_DEFAULT_EXTENSION = {
    "video": "mp4",
    "image": "jpg",
    "thumbnail": "jpg",
}


@dataclass(frozen=True)
class ClassifiedMediaAsset:
    """Internal classified media entry keeping raw validated URL out of public logs."""

    candidate_index: int
    asset_kind: MediaDownloadAssetKind
    classification: MediaUrlClassification
    quality_label: str
    quality_rank: int
    url: str
    host: str | None
    expires_at: datetime | None
    is_expired: bool
    safe_filename: str | None
    unsafe_reason_code: str | None = None
    unsafe_reason: str | None = None


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_")[:40] or "ad"


def build_safe_filename(
    *,
    provider: str,
    library_id: str,
    asset_kind: MediaDownloadAssetKind,
    creative_index: int,
    url: str,
) -> str:
    """Build a traversal-safe ASCII filename preserving container extension when known."""
    ext = _DEFAULT_EXTENSION[asset_kind]
    try:
        path = urlsplit(url).path.rsplit("/", 1)[-1]
        if "." in path:
            candidate_ext = path.rsplit(".", 1)[-1].casefold()
            if candidate_ext in _EXTENSION_ALLOWLIST[asset_kind]:
                ext = "jpg" if candidate_ext == "jpeg" else candidate_ext
    except ValueError:
        pass
    name = f"{_slug(provider)}_{_slug(library_id)}_{asset_kind}_{creative_index}.{ext}"
    return name[:120]


def _extract_url_expiry(
    url: str, explicit_expires_at: object = None
) -> datetime | None:
    if isinstance(explicit_expires_at, datetime):
        return (
            explicit_expires_at.astimezone(UTC)
            if explicit_expires_at.tzinfo is not None
            else explicit_expires_at.replace(tzinfo=UTC)
        )
    if isinstance(explicit_expires_at, str) and explicit_expires_at.strip():
        try:
            parsed = datetime.fromisoformat(explicit_expires_at.strip())
            return (
                parsed.astimezone(UTC)
                if parsed.tzinfo is not None
                else parsed.replace(tzinfo=UTC)
            )
        except ValueError:
            pass
    try:
        query = parse_qs(urlsplit(url).query, max_num_fields=100)
    except ValueError:
        return None
    for key in ("expires", "exp"):
        values = query.get(key)
        if values and values[0].isdigit() and len(values[0]) <= 12:
            ts = int(values[0])
            if 1_500_000_000 <= ts <= 4_102_444_800:
                return datetime.fromtimestamp(ts, tz=UTC)
    oe_values = query.get("oe")
    if oe_values and re.fullmatch(r"[0-9a-fA-F]{8}", oe_values[0]):
        ts = int(oe_values[0], 16)
        if 1_500_000_000 <= ts <= 4_102_444_800:
            return datetime.fromtimestamp(ts, tz=UTC)
    return None


def _is_snapshot_url(url: str, host: str) -> bool:
    path = urlsplit(url).path.casefold()
    return (
        host in FACEBOOK_HOSTS
        and ("/ads/archive/render_ad" in path or "/ad_snapshot" in path)
    ) or "/render_ad" in path


def _has_embedded_credentials(url: str) -> bool:
    try:
        query = parse_qs(urlsplit(url).query, max_num_fields=200)
    except ValueError:
        return True
    for key in query:
        if key.casefold() in _CREDENTIAL_QUERY_KEYS:
            return True
    return False


def _classify_url_candidate(
    *,
    raw_url: str,
    candidate_index: int,
    expected_kind: MediaDownloadAssetKind,
    quality_label: str,
    quality_rank: int,
    provider: str,
    library_id: str,
    now: datetime,
    is_explicit_snapshot: bool = False,
    explicit_expires_at: object = None,
) -> ClassifiedMediaAsset:
    if is_explicit_snapshot:
        return ClassifiedMediaAsset(
            candidate_index=candidate_index,
            asset_kind=expected_kind,
            classification="snapshot_url",
            quality_label=quality_label,
            quality_rank=quality_rank,
            url=raw_url,
            host=None,
            expires_at=None,
            is_expired=False,
            safe_filename=None,
            unsafe_reason_code="SNAPSHOT_URL_NOT_DIRECT_MEDIA",
            unsafe_reason="ad_snapshot_url is an HTML archive page, not a direct media file.",
        )

    try:
        normalized_url, host = parse_https_url(raw_url)
    except VideoSourceError:
        return ClassifiedMediaAsset(
            candidate_index=candidate_index,
            asset_kind=expected_kind,
            classification="invalid_or_unsafe_url",
            quality_label=quality_label,
            quality_rank=quality_rank,
            url="",
            host=None,
            expires_at=None,
            is_expired=False,
            safe_filename=None,
            unsafe_reason_code="UNSAFE_OR_OPEN_REDIRECT_URL",
            unsafe_reason="Media URL must be a valid HTTPS URL without userinfo or local hosts.",
        )

    if _is_snapshot_url(normalized_url, host):
        return ClassifiedMediaAsset(
            candidate_index=candidate_index,
            asset_kind=expected_kind,
            classification="snapshot_url",
            quality_label=quality_label,
            quality_rank=quality_rank,
            url="",
            host=host,
            expires_at=None,
            is_expired=False,
            safe_filename=None,
            unsafe_reason_code="SNAPSHOT_URL_NOT_DIRECT_MEDIA",
            unsafe_reason="ad_snapshot_url cannot be treated as a direct video or image URL.",
        )

    if host in _SOCIAL_PERMALINK_HOSTS:
        return ClassifiedMediaAsset(
            candidate_index=candidate_index,
            asset_kind=expected_kind,
            classification="social_post_or_reel_url",
            quality_label=quality_label,
            quality_rank=quality_rank,
            url="",
            host=host,
            expires_at=None,
            is_expired=False,
            safe_filename=None,
            unsafe_reason_code="SOCIAL_PERMALINK_NOT_DIRECT_MEDIA",
            unsafe_reason="Social post/Reel permalink URL requires a verified direct CDN media URL.",
        )

    if _has_embedded_credentials(normalized_url):
        return ClassifiedMediaAsset(
            candidate_index=candidate_index,
            asset_kind=expected_kind,
            classification="invalid_or_unsafe_url",
            quality_label=quality_label,
            quality_rank=quality_rank,
            url="",
            host=host,
            expires_at=None,
            is_expired=False,
            safe_filename=None,
            unsafe_reason_code="UNSAFE_OR_OPEN_REDIRECT_URL",
            unsafe_reason="Media URL contains sensitive token parameters and cannot be exposed.",
        )

    classification: MediaUrlClassification = {
        "video": "direct_video_url",
        "image": "direct_image_url",
        "thumbnail": "thumbnail_url",
    }[expected_kind]  # type: ignore[assignment]
    expires_at = _extract_url_expiry(normalized_url, explicit_expires_at)
    is_expired = expires_at is not None and expires_at <= now
    return ClassifiedMediaAsset(
        candidate_index=candidate_index,
        asset_kind=expected_kind,
        classification=classification,
        quality_label=quality_label,
        quality_rank=quality_rank,
        url=normalized_url,
        host=host,
        expires_at=expires_at,
        is_expired=is_expired,
        safe_filename=build_safe_filename(
            provider=provider,
            library_id=library_id,
            asset_kind=expected_kind,
            creative_index=candidate_index,
            url=normalized_url,
        ),
    )


_MEDIA_VARIANT_KEYS: dict[
    str, tuple[MediaDownloadAssetKind, str, str, str]
] = {
    "video": ("video", "video_hd_url", "video_sd_url", "hd"),
    "image": ("image", "original_image_url", "resized_image_url", "original"),
}


def _media_variants(
    item: AdMedia,
) -> list[tuple[MediaDownloadAssetKind, str, int, str, object]]:
    extras = item.model_extra or {}
    expiry = extras.get("expires_at")
    kind, high_key, std_key, high_label = _MEDIA_VARIANT_KEYS[item.type]
    variants: list[tuple[MediaDownloadAssetKind, str, int, str, object]] = []
    high_url = extras.get(high_key)
    std_url = extras.get(std_key)
    primary_url = item.url.strip()

    if isinstance(high_url, str) and high_url.strip():
        high_clean = high_url.strip()
        variants.append((kind, high_label, 0, high_clean, expiry))
    else:
        high_clean = None

    if primary_url and primary_url != high_clean:
        variants.append(
            (kind, "sd" if high_clean else "original", 1 if high_clean else 0, primary_url, expiry)
        )
    if (
        isinstance(std_url, str)
        and std_url.strip()
        and std_url.strip() not in {high_clean, primary_url}
    ):
        variants.append((kind, "sd", 1, std_url.strip(), expiry))
    if item.thumbnail_url and item.thumbnail_url.strip():
        variants.append(
            ("thumbnail", "thumbnail", 2, item.thumbnail_url.strip(), expiry)
        )
    return variants


def collect_ad_media_assets(
    ad: NormalizedAd, *, now: datetime
) -> list[ClassifiedMediaAsset]:
    """Collect, classify, and quality-order all media candidates from one ad."""
    assets: list[ClassifiedMediaAsset] = []
    index = 0
    for item in ad.media:
        for asset_kind, quality_label, quality_rank, raw_url, expiry in _media_variants(
            item
        ):
            assets.append(
                _classify_url_candidate(
                    raw_url=raw_url,
                    candidate_index=index,
                    expected_kind=asset_kind,
                    quality_label=quality_label,
                    quality_rank=quality_rank,
                    provider=ad.provider,
                    library_id=ad.library_id,
                    now=now,
                    explicit_expires_at=expiry,
                )
            )
            index += 1

    ad_extras = ad.model_extra or {}
    for key in ("ad_snapshot_url", "snapshot_url"):
        snap = ad_extras.get(key)
        if isinstance(snap, str) and snap.strip():
            assets.append(
                _classify_url_candidate(
                    raw_url=snap.strip(),
                    candidate_index=index,
                    expected_kind="video",
                    quality_label="unknown",
                    quality_rank=10,
                    provider=ad.provider,
                    library_id=ad.library_id,
                    now=now,
                    is_explicit_snapshot=True,
                )
            )
            index += 1
    return assets
