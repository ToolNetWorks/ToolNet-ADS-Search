"""Shared error translation and schema-verified media URL extraction for social adapters."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.app.core.exceptions import LiveRequestsDisabledError
from backend.app.providers.media.exceptions import (
    MediaProviderAuthError,
    MediaProviderConfigurationError,
    MediaProviderError,
    MediaProviderNotFoundError,
    MediaProviderPrivateError,
    MediaProviderRateLimitError,
    MediaProviderResponseError,
    MediaProviderTimeoutError,
    MediaProviderUnavailableError,
)
from backend.app.services.media.sources.exceptions import (
    VideoDownloadTimeoutError,
    VideoSourceAuthenticationError,
    VideoSourceContractError,
    VideoSourceError,
    VideoSourceLiveRequestsDisabledError,
    VideoSourceNotFoundError,
    VideoSourcePrivateError,
    VideoSourceRateLimitError,
    VideoSourceResponseError,
    VideoSourceUnavailableError,
)


def map_media_provider_error(exc: Exception) -> VideoSourceError:
    """Translate provider transport/status failures into sanitized domain errors."""
    if isinstance(exc, LiveRequestsDisabledError):
        return VideoSourceLiveRequestsDisabledError()
    if isinstance(exc, MediaProviderConfigurationError):
        return VideoSourceContractError()
    if isinstance(exc, MediaProviderAuthError):
        return VideoSourceAuthenticationError()
    if isinstance(exc, MediaProviderPrivateError):
        return VideoSourcePrivateError()
    if isinstance(exc, MediaProviderNotFoundError):
        return VideoSourceNotFoundError()
    if isinstance(exc, MediaProviderRateLimitError):
        return VideoSourceRateLimitError()
    if isinstance(exc, MediaProviderTimeoutError):
        return VideoDownloadTimeoutError()
    if isinstance(exc, MediaProviderUnavailableError):
        return VideoSourceUnavailableError()
    if isinstance(exc, MediaProviderResponseError):
        return VideoSourceResponseError()
    if isinstance(exc, MediaProviderError):
        return VideoSourceError()
    return VideoSourceError()


def extract_media_url_from_path(
    payload: Mapping[str, Any], media_url_path: tuple[str, ...]
) -> str:
    """Walk an explicitly verified JSON field path without guessing unknown keys."""
    if not media_url_path or any(not part.strip() for part in media_url_path):
        raise VideoSourceContractError()
    current: Any = payload
    for key in media_url_path:
        if not isinstance(current, Mapping) or key not in current:
            raise VideoSourceResponseError()
        current = current[key]
    if not isinstance(current, str) or not current.strip():
        raise VideoSourceResponseError()
    return current.strip()
