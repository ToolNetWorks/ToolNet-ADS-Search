"""Typed authentication, session, RBAC, and rate-limit exceptions (TASK 15)."""

from __future__ import annotations

from backend.app.core.exceptions import (
    AuthenticationError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    ToolNetError,
    ValidationError,
)


class InvalidCredentialsError(AuthenticationError):
    code = "INVALID_CREDENTIALS"
    status_code = 401
    message = "Invalid email or password"


class SessionRevokedError(AuthenticationError):
    code = "SESSION_REVOKED"
    status_code = 401
    message = "Session has expired or was revoked"


class AccountSuspendedError(PermissionDeniedError):
    code = "ACCOUNT_SUSPENDED"
    status_code = 403
    message = "User account or workspace is suspended"


class InsufficientRoleError(PermissionDeniedError):
    code = "INSUFFICIENT_ROLE"
    status_code = 403
    message = "Insufficient role permissions for this operation"


class EmailAlreadyExistsError(ToolNetError):
    code = "EMAIL_ALREADY_EXISTS"
    status_code = 409
    message = "An account with this email already exists"


class UserNotFoundError(NotFoundError):
    code = "USER_NOT_FOUND"
    status_code = 404
    message = "User account was not found"


class InvalidPasswordInputError(ValidationError):
    code = "INVALID_PASSWORD_INPUT"
    status_code = 422
    message = "Password does not satisfy minimum security requirements"


class AuthRateLimitExceededError(RateLimitError):
    code = "AUTH_RATE_LIMIT_EXCEEDED"
    status_code = 429
    message = "Too many authentication or API requests; retry later"
