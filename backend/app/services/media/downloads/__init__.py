"""Ultra-lightweight ADS media downloader contracts and service (TASK 04.4)."""

from backend.app.services.media.downloads.exceptions import (
    MediaDownloadConcurrencyError,
    MediaDownloadEntitlementError,
    MediaDownloadQuotaExceededError,
    MediaDownloadSizeLimitError,
    MediaDownloadUnavailableError,
    MediaDownloadValidationError,
)
from backend.app.services.media.downloads.ledger import InMemoryMediaDownloadLedger
from backend.app.services.media.downloads.schemas import (
    AdDownloadCapabilities,
    CdnHostGrant,
    MediaCandidateDescriptor,
    MediaDownloadRequest,
    MediaDownloadResolution,
)
from backend.app.services.media.downloads.service import AdMediaDownloadService

__all__ = [
    "AdDownloadCapabilities",
    "AdMediaDownloadService",
    "CdnHostGrant",
    "InMemoryMediaDownloadLedger",
    "MediaCandidateDescriptor",
    "MediaDownloadConcurrencyError",
    "MediaDownloadEntitlementError",
    "MediaDownloadQuotaExceededError",
    "MediaDownloadRequest",
    "MediaDownloadResolution",
    "MediaDownloadSizeLimitError",
    "MediaDownloadUnavailableError",
    "MediaDownloadValidationError",
]
