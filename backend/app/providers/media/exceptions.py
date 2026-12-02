"""Sanitized provider exceptions for external social media source backends."""

from backend.app.core.exceptions import (
    ConfigurationError,
    ProviderError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)


class MediaProviderError(ProviderError):
    """Base error for external video source API clients; never exposes tokens or URLs."""

    code = "MEDIA_PROVIDER_ERROR"
    status_code = 502
    message = "Media source backend returned an error"


class MediaProviderConfigurationError(ConfigurationError):
    code = "MEDIA_PROVIDER_CONFIGURATION_ERROR"
    status_code = 503
    message = "Media source backend configuration is incomplete"


class MediaProviderAuthError(MediaProviderError):
    code = "MEDIA_PROVIDER_AUTH_ERROR"
    status_code = 502
    message = "Media source backend authentication failed"


class MediaProviderPrivateError(MediaProviderError):
    code = "MEDIA_PROVIDER_PRIVATE"
    status_code = 403
    message = "Media source is private or restricted"


class MediaProviderNotFoundError(MediaProviderError):
    code = "MEDIA_PROVIDER_NOT_FOUND"
    status_code = 404
    message = "Requested media source was not found"


class MediaProviderRateLimitError(MediaProviderError):
    code = "MEDIA_PROVIDER_RATE_LIMIT"
    status_code = 429
    message = "Media source backend rate limit exceeded"
    retryable = True


class MediaProviderTimeoutError(MediaProviderError, ProviderTimeoutError):
    code = "MEDIA_PROVIDER_TIMEOUT"
    status_code = 504
    message = "Media source backend request timed out"
    retryable = True


class MediaProviderUnavailableError(MediaProviderError, ProviderUnavailableError):
    code = "MEDIA_PROVIDER_UNAVAILABLE"
    status_code = 503
    message = "Media source backend is unavailable"
    retryable = True


class MediaProviderResponseError(MediaProviderError, ProviderResponseError):
    code = "MEDIA_PROVIDER_INVALID_RESPONSE"
    status_code = 502
    message = "Media source backend returned an invalid response"
