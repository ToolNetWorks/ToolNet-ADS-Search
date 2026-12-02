"""Typed exceptions for TASK 18 Admin Console, Benchmarks & Policies."""

from __future__ import annotations

from backend.app.core.exceptions import NotFoundError, ValidationError


class AdminBenchmarkNotFoundError(NotFoundError):
    code = "ADMIN_BENCHMARK_NOT_FOUND"
    status_code = 404
    message = "Requested benchmark record was not found"


class AdminBenchmarkValidationError(ValidationError):
    code = "ADMIN_BENCHMARK_INVALID"
    status_code = 422
    message = "Benchmark parameters or bounds are invalid"


class AdminUserNotFoundError(NotFoundError):
    code = "ADMIN_USER_NOT_FOUND"
    status_code = 404
    message = "Requested user account was not found"
