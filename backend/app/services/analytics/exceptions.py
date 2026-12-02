"""Shared typed exceptions for analytics subdomains (avoiding package import cycles)."""

from backend.app.core.exceptions import (
    NotFoundError,
    ToolNetError,
    ValidationError,
)


class DomainAnalysisError(ToolNetError):
    code = "DOMAIN_ANALYSIS_ERROR"
    status_code = 500
    message = "Unable to analyze product domain"


class InvalidDomainInputError(ValidationError):
    code = "INVALID_DOMAIN_INPUT"
    status_code = 422
    message = "Invalid domain, subdomain, or HTTP(S) URL"


class ExcludedDomainError(ValidationError):
    code = "EXCLUDED_PLATFORM_OR_TRACKING_DOMAIN"
    status_code = 422
    message = "Social platforms, link shorteners, and tracking domains are not product domains"


class DomainNotFoundError(NotFoundError):
    code = "DOMAIN_NOT_FOUND"
    status_code = 404
    message = "Verified authorized product domain was not found"


class FanpageAnalysisError(ToolNetError):
    code = "FANPAGE_ANALYSIS_ERROR"
    status_code = 500
    message = "Unable to evaluate Fanpage analytics"


class InvalidFanpageQueryError(ValidationError):
    code = "INVALID_FANPAGE_QUERY"
    status_code = 422
    message = "Invalid Fanpage lookup query or URL"


class FanpageNotFoundError(NotFoundError):
    code = "FANPAGE_NOT_FOUND"
    status_code = 404
    message = "Authorized Fanpage was not found"


class AmbiguousFanpageError(ValidationError):
    code = "AMBIGUOUS_FANPAGE_NAME"
    status_code = 409
    message = "Multiple Fanpages share this name; specify platform and page_id"


class ScoringError(ToolNetError):
    code = "SCORING_ERROR"
    status_code = 500
    message = "Unable to compute advertisement scoring signals"


class InvalidScoringQueryError(ValidationError):
    code = "INVALID_SCORING_QUERY"
    status_code = 422
    message = "Invalid scoring query, window, or weight configuration"


class ScoringTargetNotFoundError(NotFoundError):
    code = "SCORING_TARGET_NOT_FOUND"
    status_code = 404
    message = "Authorized advertisement or scoring target was not found"


class InvalidEstimationQueryError(ValidationError):
    code = "INVALID_ESTIMATION_QUERY"
    status_code = 422
    message = "Invalid metric estimation scope, batch, or calculation timestamp"


class EstimationTargetNotFoundError(NotFoundError):
    code = "ESTIMATION_TARGET_NOT_FOUND"
    status_code = 404
    message = "Authorized advertisement estimation target was not found"
