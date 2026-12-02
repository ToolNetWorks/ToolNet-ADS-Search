"""Typed Subscription, Quota Metering, and Payment Webhook exceptions (TASK 16)."""

from __future__ import annotations

from backend.app.core.exceptions import (
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    ToolNetError,
    ValidationError,
)


class SubscriptionPlanNotFoundError(NotFoundError):
    code = "SUBSCRIPTION_PLAN_NOT_FOUND"
    status_code = 404
    message = "Requested subscription plan was not found"


class SubscriptionPlanConflictError(ToolNetError):
    code = "SUBSCRIPTION_PLAN_CONFLICT"
    status_code = 409
    message = "Subscription plan code already exists"


class DuplicateIdempotencyKeyError(ToolNetError):
    code = "DUPLICATE_IDEMPOTENCY_KEY"
    status_code = 409
    message = "Request with this Idempotency-Key has already been processed"


class SubscriptionFeatureDisabledError(PermissionDeniedError):
    code = "SUBSCRIPTION_FEATURE_DISABLED"
    status_code = 403
    message = "Current subscription plan does not include this feature"


class SubscriptionExpiredError(PermissionDeniedError):
    code = "SUBSCRIPTION_EXPIRED"
    status_code = 403
    message = "Workspace subscription has expired and must be renewed"


class SearchQuotaExceededError(RateLimitError):
    code = "SEARCH_QUOTA_EXCEEDED"
    status_code = 429
    message = "Daily search quota exceeded for the current subscription plan"


class ImageRecognitionQuotaExceededError(RateLimitError):
    code = "IMAGE_RECOGNITION_QUOTA_EXCEEDED"
    status_code = 429
    message = "Daily image recognition quota exceeded for the current subscription plan"


class VideoRecognitionQuotaExceededError(RateLimitError):
    code = "VIDEO_RECOGNITION_QUOTA_EXCEEDED"
    status_code = 429
    message = "Daily video recognition quota exceeded for the current subscription plan"


class UpstreamRefreshQuotaExceededError(RateLimitError):
    code = "UPSTREAM_REFRESH_QUOTA_EXCEEDED"
    status_code = 429
    message = "Daily upstream refresh quota exceeded for the current subscription plan"


class UpstreamProviderQuotaExhaustedError(ToolNetError):
    code = "PROVIDER_QUOTA_EXHAUSTED"
    status_code = 503
    message = "Upstream provider quota or budget is currently exhausted"
    retryable = True


class PaymentWebhookVerificationError(PermissionDeniedError):
    code = "PAYMENT_WEBHOOK_UNAUTHORIZED"
    status_code = 401
    message = "Payment webhook signature or secret verification failed"


class PaymentOrderInvalidError(ValidationError):
    code = "PAYMENT_ORDER_INVALID"
    status_code = 422
    message = "Payment checkout order request is invalid for this plan"


class PaymentDisabledError(ToolNetError):
    code = "PAYMENT_DEFERRED"
    status_code = 503
    message = "Payments are deferred. Contact an administrator to activate a plan."
