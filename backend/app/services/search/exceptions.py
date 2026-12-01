from backend.app.core.exceptions import NotFoundError, ValidationError


class UnsupportedProviderError(ValidationError):
    code = "UNSUPPORTED_SEARCH_PROVIDER"
    message = "Search capabilities are not configured for this provider"


class UnsupportedFilterError(ValidationError):
    code = "UNSUPPORTED_SEARCH_FILTER"

    def __init__(self, field: str):
        self.field = field
        self.message = f"Provider does not support the requested {field}"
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
