"""Typed domain exceptions for Campaign Builder & Budget Planner (TASK 13)."""

from backend.app.core.exceptions import (
    NotFoundError,
    PermissionDeniedError,
    ToolNetError,
    ValidationError,
)


class CampaignError(ToolNetError):
    code = "CAMPAIGN_ERROR"
    status_code = 500
    message = "Unable to build or process campaign plan"


class InvalidCampaignPlanError(ValidationError):
    code = "INVALID_CAMPAIGN_PLAN"
    status_code = 422
    message = "Invalid campaign plan parameters, scope, dates, or currency"


class CampaignBudgetError(ValidationError):
    code = "INVALID_CAMPAIGN_BUDGET"
    status_code = 422
    message = "Invalid campaign budget, target results, or simulation assumption"


class BudgetAllocationExceededError(ValidationError):
    code = "BUDGET_ALLOCATION_EXCEEDED"
    status_code = 422
    message = "Ad group budget allocations cannot exceed the planned campaign budget or 100%"


class CampaignSourceUnauthorizedError(PermissionDeniedError):
    code = "CAMPAIGN_SOURCE_UNAUTHORIZED"
    status_code = 403
    message = "Referenced advertisement source is denied, revoked, expired, or out of scope"


class CampaignSourceNotFoundError(NotFoundError):
    code = "CAMPAIGN_SOURCE_NOT_FOUND"
    status_code = 404
    message = "Authorized campaign source reference was not found"


class CampaignDraftNotFoundError(NotFoundError):
    code = "CAMPAIGN_DRAFT_NOT_FOUND"
    status_code = 404
    message = "Campaign draft was not found for the authenticated owner"


class CampaignDraftAccessDeniedError(PermissionDeniedError):
    code = "CAMPAIGN_DRAFT_ACCESS_DENIED"
    status_code = 403
    message = "Caller is not authorized or entitled for this campaign operation"


class CampaignDraftConflictError(ValidationError):
    code = "CAMPAIGN_DRAFT_VERSION_CONFLICT"
    status_code = 409
    message = "Campaign draft version conflicts with the latest saved state"
