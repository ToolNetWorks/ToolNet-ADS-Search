from backend.app.core.exceptions import ToolNetError


class GatewayError(ToolNetError):
    code = "ADS_GATEWAY_ERROR"
    status_code = 502
    message = "ADS API gateway request failed"


class GatewayAuthenticationError(GatewayError):
    code = "ADS_GATEWAY_AUTHENTICATION_FAILED"
    status_code = 401
    message = "ADS API gateway authentication failed"


class GatewayPermissionError(GatewayError):
    code = "ADS_GATEWAY_PERMISSION_DENIED"
    status_code = 403
    message = "ADS API gateway permission denied"


class GatewayBusyError(GatewayError):
    code = "CACHE_BUSY"
    status_code = 409
    message = "An identical ADS API request is already in progress"
    retryable = True


class GatewayConflictError(GatewayError):
    code = "ADS_GATEWAY_CONFLICT"
    status_code = 409
    message = "ADS API gateway request conflicted"


class GatewayHTTPError(GatewayError):
    """A sanitized, non-retryable response from the ADS API gateway."""

    code = "ADS_GATEWAY_HTTP_ERROR"
    message = "ADS API gateway rejected the request"

    def __init__(self, status_code: int):
        super().__init__()
        self.status_code = status_code


class GatewayTimeoutError(GatewayError):
    code = "ADS_GATEWAY_TIMEOUT"
    status_code = 504
    message = "ADS API gateway timed out"
    retryable = True


class GatewayUnavailableError(GatewayError):
    code = "ADS_GATEWAY_UNAVAILABLE"
    status_code = 503
    message = "ADS API gateway is unavailable"
    retryable = True


class GatewayQuotaExceededError(GatewayError):
    code = "QUOTA_EXCEEDED"
    status_code = 429
    message = "ADS API request quota exceeded"


class GatewayProviderUnavailableError(GatewayUnavailableError):
    code = "PROVIDER_UNAVAILABLE"
    message = "ADS data provider is unavailable"


class GatewayResponseError(GatewayError):
    code = "ADS_GATEWAY_INVALID_RESPONSE"
    status_code = 502
    message = "ADS API gateway returned an invalid response"
