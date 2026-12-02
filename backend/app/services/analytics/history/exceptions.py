"""Typed domain exceptions for advertisement tracking and growth history."""

from backend.app.core.exceptions import (
    NotFoundError,
    ToolNetError,
    ValidationError,
)


class HistoryError(ToolNetError):
    code = "HISTORY_ANALYTICS_ERROR"
    status_code = 500
    message = "Unable to compute advertisement tracking or growth history"


class InvalidHistoryQueryError(ValidationError):
    code = "INVALID_HISTORY_QUERY"
    status_code = 422
    message = "Invalid history window, timezone, identifier, or pagination cursor"


class HistoryTargetNotFoundError(NotFoundError):
    code = "HISTORY_TARGET_NOT_FOUND"
    status_code = 404
    message = "Authorized tracking history target was not found"
