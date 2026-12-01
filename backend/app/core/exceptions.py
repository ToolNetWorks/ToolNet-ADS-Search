class ToolNetError(Exception):
    code = "INTERNAL_ERROR"
    status_code = 500
    message = "Internal system error"
    retryable = False

    def __init__(self):
        super().__init__(self.message)


class ConfigurationError(ToolNetError):
    code = "CONFIGURATION_ERROR"
    status_code = 503
    message = "Service configuration is incomplete"


class ValidationError(ToolNetError):
    code = "VALIDATION_ERROR"
    status_code = 422
    message = "Invalid request data"


class NotFoundError(ToolNetError):
    code = "NOT_FOUND"
    status_code = 404
    message = "Requested resource was not found"


class AuthenticationError(ToolNetError):
    code = "AUTHENTICATION_ERROR"
    status_code = 401
    message = "Authentication required"


class PermissionDeniedError(ToolNetError):
    code = "PERMISSION_DENIED"
    status_code = 403
    message = "Permission denied"


class ProviderError(ToolNetError):
    code = "PROVIDER_ERROR"
    status_code = 502
    message = "ADS data provider returned an error"


class GatewayRequiredError(ToolNetError):
    code = "GATEWAY_REQUIRED"
    status_code = 503
    message = "Provider requests must use the ADS API gateway"


class ProviderAuthenticationError(ProviderError):
    code = "PROVIDER_AUTH_ERROR"
    message = "ADS provider authentication failed"


class ProviderTimeoutError(ProviderError):
    code = "PROVIDER_TIMEOUT"
    status_code = 504
    message = "ADS data provider timed out"
    retryable = True


class ProviderUnavailableError(ProviderError):
    code = "PROVIDER_UNAVAILABLE"
    status_code = 503
    message = "ADS data provider is unavailable"
    retryable = True


class ProviderResponseError(ProviderError):
    code = "PROVIDER_INVALID_RESPONSE"
    message = "ADS provider returned invalid data"


class RateLimitError(ToolNetError):
    code = "RATE_LIMIT_EXCEEDED"
    status_code = 429
    message = "Request limit exceeded"


class InsufficientCreditsError(ToolNetError):
    code = "INSUFFICIENT_CREDITS"
    status_code = 402
    message = "Insufficient credits"


class LiveRequestsDisabledError(ToolNetError):
    code = "LIVE_REQUESTS_DISABLED"
    status_code = 503
    message = "Live ADS provider requests are disabled"


class MediaProcessingError(ToolNetError):
    code = "MEDIA_PROCESSING_ERROR"
    status_code = 422
    message = "Unable to process media"


class UnsupportedMediaError(ToolNetError):
    code = "UNSUPPORTED_MEDIA"
    status_code = 415
    message = "Unsupported media format"


class SearchError(ToolNetError):
    code = "SEARCH_ERROR"
    status_code = 500
    message = "Unable to complete search"


class DatabaseError(ToolNetError):
    code = "DATABASE_ERROR"
    status_code = 503
    message = "Database service is unavailable"
    retryable = True
