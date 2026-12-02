from backend.app.core.exceptions import (
    ConfigurationError,
    DatabaseError,
    NotFoundError,
    ValidationError,
)


class UnsupportedProviderError(ValidationError):
    code = "UNSUPPORTED_SEARCH_PROVIDER"
    message = "Search capabilities are not configured for this provider"


class UnsupportedFilterError(ValidationError):
    code = "UNSUPPORTED_SEARCH_FILTER"

    def __init__(self, field: str):
        self.field = field
        self.message = f"Provider does not support the requested {field}"
        super().__init__()


class UnsupportedSortError(ValidationError):
    code = "UNSUPPORTED_SEARCH_SORT"

    def __init__(self, sort_by: str):
        self.sort_by = sort_by
        self.message = f"Search does not support sorting by {sort_by}"
        super().__init__()


class InvalidPaginationError(ValidationError):
    code = "INVALID_SEARCH_PAGINATION"
    message = "Pagination state does not match this search and cursor"


class NoNextPageError(ValidationError):
    code = "NO_NEXT_SEARCH_PAGE"
    message = "There is no next search page"


class PageContextRequiredError(ValidationError):
    code = "PAGE_CONTEXT_REQUIRED"
    message = "Provide page_id or search for this Library ID first"


class AdNotFoundError(NotFoundError):
    code = "AD_NOT_FOUND"
    message = "The requested ad was not found"


class LocalSearchDisabledError(ConfigurationError):
    code = "LOCAL_SEARCH_DISABLED"
    message = "Local database search is disabled"


class LocalSearchTimeoutError(DatabaseError):
    code = "LOCAL_SEARCH_TIMEOUT"
    status_code = 504
    message = "Local search query timed out"
