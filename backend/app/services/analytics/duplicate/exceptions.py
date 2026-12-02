"""Domain exceptions for ADS duplicate detection and creative clustering."""

from backend.app.core.exceptions import (
    NotFoundError,
    ToolNetError,
    ValidationError,
)


class DuplicateDetectionError(ToolNetError):
    code = "DUPLICATE_DETECTION_ERROR"
    status_code = 500
    message = "Unable to evaluate advertisement duplicates"


class DuplicateInputError(ValidationError):
    code = "DUPLICATE_INVALID_INPUT"
    status_code = 422
    message = "Invalid duplicate detection input"


class DuplicateGroupNotFoundError(NotFoundError):
    code = "DUPLICATE_GROUP_NOT_FOUND"
    status_code = 404
    message = "Creative duplicate group was not found"
