from backend.app.core.exceptions import ToolNetError


class VisionError(ToolNetError):
    code = "VISION_ERROR"
    status_code = 502
    message = "Product recognition could not be completed"


class VisionValidationError(VisionError):
    code = "VISION_VALIDATION_ERROR"
    status_code = 422
    message = "Product image or recognition input is invalid"


class VisionUnsupportedImageError(VisionValidationError):
    code = "VISION_UNSUPPORTED_IMAGE"
    status_code = 415
    message = "Image must contain JPEG, PNG or WebP data"


class VisionImageTooLargeError(VisionValidationError):
    code = "VISION_IMAGE_TOO_LARGE"
    status_code = 413
    message = "Image exceeds the configured size or pixel limit"


class VisionImageProcessingError(VisionValidationError):
    code = "VISION_IMAGE_PROCESSING_ERROR"
    message = "Image could not be safely decoded or normalized"


class VisionVideoFramesError(VisionValidationError):
    code = "VISION_INVALID_VIDEO_FRAMES"
    message = "Provide one to four distinct prepared frames in chronological order"


class VisionVideoFrameBudgetError(VisionValidationError):
    code = "VISION_VIDEO_FRAME_BUDGET_EXCEEDED"
    status_code = 413
    message = "Combined video frames exceed the configured image byte budget"


class VisionConfigurationError(VisionError):
    code = "VISION_CONFIGURATION_ERROR"
    status_code = 503
    message = "AI vision provider is not configured"


class VisionLiveRequestsDisabledError(VisionError):
    code = "VISION_LIVE_REQUESTS_DISABLED"
    status_code = 503
    message = "Live AI vision requests are disabled"


class VisionAuthenticationError(VisionError):
    code = "VISION_AUTHENTICATION_FAILED"
    status_code = 502
    message = "AI vision provider authentication failed"


class VisionRateLimitError(VisionError):
    code = "VISION_RATE_LIMITED"
    status_code = 429
    message = "AI vision provider rate limit or quota was exceeded"


class VisionTimeoutError(VisionError):
    code = "VISION_TIMEOUT"
    status_code = 504
    message = "AI vision provider request timed out"
    retryable = True


class VisionUnavailableError(VisionError):
    code = "VISION_UNAVAILABLE"
    status_code = 503
    message = "AI vision provider is unavailable"
    retryable = True


class VisionResponseError(VisionError):
    code = "VISION_INVALID_RESPONSE"
    status_code = 502
    message = "AI vision provider returned an invalid response"
