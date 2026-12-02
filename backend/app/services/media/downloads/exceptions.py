"""Sanitized exceptions for ultra-lightweight ADS media download authorization."""

from __future__ import annotations

from backend.app.core.exceptions import (
    MediaProcessingError,
    PermissionDeniedError,
    RateLimitError,
)
from backend.app.schemas.media_download import MediaDownloadConcurrencyError

__all__ = [
    "MediaDownloadConcurrencyError",
    "MediaDownloadEntitlementError",
    "MediaDownloadQuotaExceededError",
    "MediaDownloadSizeLimitError",
    "MediaDownloadUnavailableError",
    "MediaDownloadValidationError",
]


class MediaDownloadUnavailableError(MediaProcessingError):
    """Returned whenever direct CDN download or HTTP 302 redirect is unavailable.

    Never exposes raw signed URLs, API tokens, or upstream response payloads.
    """

    code = "DOWNLOAD_UNAVAILABLE"
    status_code = 422
    message = "Direct media download or redirect is unavailable for this advertisement"

    def __init__(self, reason_code: str, reason: str) -> None:
        self.reason_code = reason_code
        self.reason = reason
        super().__init__()


class MediaDownloadEntitlementError(PermissionDeniedError):
    code = "DOWNLOAD_ENTITLEMENT_REQUIRED"
    status_code = 403
    message = "Current subscription plan does not allow this media download"


class MediaDownloadQuotaExceededError(RateLimitError):
    code = "DOWNLOAD_DAILY_QUOTA_EXCEEDED"
    status_code = 429
    message = "Daily media download request limit exceeded"


class MediaDownloadSizeLimitError(MediaProcessingError):
    code = "DOWNLOAD_FILE_SIZE_LIMIT_EXCEEDED"
    status_code = 413
    message = "Media file exceeds the configured download size limit"


class MediaDownloadValidationError(MediaProcessingError):
    code = "DOWNLOAD_REQUEST_INVALID"
    status_code = 422
    message = "Media download request parameters are invalid"
