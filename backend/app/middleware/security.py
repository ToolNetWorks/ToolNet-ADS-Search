"""Cross-cutting HTTP security middleware (TASK 19)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from backend.app.core.config import Settings

_NO_STORE_PREFIXES = (
    "/api/v1/auth",
    "/api/v1/admin",
    "/api/v1/users/me",
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach baseline hardening headers and disable caching on sensitive endpoints."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )

        path = request.url.path
        if any(path.startswith(prefix) for prefix in _NO_STORE_PREFIXES):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"

        return response


def register_security_middleware(application: FastAPI, settings: Settings) -> None:
    """Attach fail-closed CORS and HTTP security headers without performing I/O."""
    origins = settings.parsed_cors_origins
    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=bool(origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
