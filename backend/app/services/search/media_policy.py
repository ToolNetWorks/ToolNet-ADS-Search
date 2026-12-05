"""Source-policy media projection shared by live search paths."""

from __future__ import annotations

from backend.app.schemas.ads import AdMedia
from backend.app.services.collector.policy import SourceStoragePolicy
from backend.app.utils.url_safety import (
    cdn_media_url_for_storage,
    is_approved_cdn_media_url,
    public_url_for_storage,
)


def permitted_media_url(value: str | None, policy: SourceStoragePolicy) -> str | None:
    """Return a display-authorized media URL, or ``None`` when policy denies it."""
    if value is None:
        return None
    if is_approved_cdn_media_url(value):
        if not policy.allow_cdn_media_urls:
            return None
        try:
            return cdn_media_url_for_storage(value)
        except ValueError:
            return None
    return public_url_for_storage(value)


def permitted_temporary_media(
    media: list[AdMedia], policy: SourceStoragePolicy
) -> list[AdMedia]:
    """Project media URLs through one source's display/Cdn permissions."""
    if not policy.allow_creative_urls:
        return []
    permitted: list[AdMedia] = []
    for creative in media:
        url = permitted_media_url(creative.url, policy)
        if url is None:
            continue
        thumbnail_url = permitted_media_url(creative.thumbnail_url, policy)
        permitted.append(
            creative.model_copy(update={"url": url, "thumbnail_url": thumbnail_url})
        )
    return permitted
