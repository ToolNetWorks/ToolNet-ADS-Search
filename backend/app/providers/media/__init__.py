"""External social media source backend HTTP clients and verified wire schemas."""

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
from backend.app.providers.media.facebook import FacebookMediaProvider
from backend.app.providers.media.instagram import InstagramMediaProvider
from backend.app.providers.media.schemas import (
    FacebookIdentityRequest,
    FacebookIdentityResponse,
    FacebookPageDetailsResponse,
    FacebookPageReelsResponse,
    FacebookPagination,
    FacebookReelItem,
    FacebookReelsRequest,
    FacebookReelsResponse,
    FacebookScanDetails,
    InstagramInput,
    InstagramProviderMode,
    InstagramReelsInput,
)

__all__ = [
    "FacebookIdentityRequest",
    "FacebookIdentityResponse",
    "FacebookMediaProvider",
    "FacebookPageDetailsResponse",
    "FacebookPageReelsResponse",
    "FacebookPagination",
    "FacebookReelItem",
    "FacebookReelsRequest",
    "FacebookReelsResponse",
    "FacebookScanDetails",
    "InstagramInput",
    "InstagramMediaProvider",
    "InstagramProviderMode",
    "InstagramReelsInput",
    "MediaProviderAuthError",
    "MediaProviderConfigurationError",
    "MediaProviderError",
    "MediaProviderNotFoundError",
    "MediaProviderPrivateError",
    "MediaProviderRateLimitError",
    "MediaProviderResponseError",
    "MediaProviderTimeoutError",
    "MediaProviderUnavailableError",
]
