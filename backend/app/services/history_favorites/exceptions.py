"""Typed sanitized exceptions for Search History & Favorites (TASK 14)."""

from __future__ import annotations

from backend.app.core.exceptions import (
    NotFoundError,
    PermissionDeniedError,
    ToolNetError,
    ValidationError,
)


class HistoryFavoritesError(ToolNetError):
    code = "HISTORY_FAVORITES_ERROR"
    status_code = 500
    message = "Unable to complete history or favorites operation"


class HistoryEntryNotFoundError(NotFoundError):
    code = "SEARCH_HISTORY_NOT_FOUND"
    status_code = 404
    message = "Search history entry was not found"


class HistoryInvalidQueryError(ValidationError):
    code = "SEARCH_HISTORY_INVALID"
    status_code = 422
    message = "Search history request is invalid"


class HistoryEntitlementError(PermissionDeniedError):
    code = "SEARCH_HISTORY_ENTITLEMENT_REQUIRED"
    status_code = 403
    message = "Current subscription plan does not permit this search history action"


class FavoriteNotFoundError(NotFoundError):
    code = "FAVORITE_NOT_FOUND"
    status_code = 404
    message = "Favorite advertisement was not found"


class FavoriteCollectionNotFoundError(NotFoundError):
    code = "FAVORITE_COLLECTION_NOT_FOUND"
    status_code = 404
    message = "Favorite collection was not found"


class FavoriteCollectionConflictError(ValidationError):
    code = "FAVORITE_COLLECTION_CONFLICT"
    status_code = 409
    message = "A collection with this name already exists"


class FavoriteInvalidInputError(ValidationError):
    code = "FAVORITE_INVALID_INPUT"
    status_code = 422
    message = "Favorites request parameters are invalid"


class FavoriteEntitlementError(PermissionDeniedError):
    code = "FAVORITE_ENTITLEMENT_REQUIRED"
    status_code = 403
    message = "Current subscription plan does not permit this favorites action"


class SavedAdSourceUnavailableError(PermissionDeniedError):
    code = "SAVED_AD_SOURCE_UNAVAILABLE"
    status_code = 403
    message = "Saved advertisement source has been revoked or its retention expired"
