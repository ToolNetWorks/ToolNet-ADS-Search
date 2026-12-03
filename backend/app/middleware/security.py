"""Cross-cutting HTTP security middleware (TASK 19)."""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from backend.app.api.v1.auth_cookies import auth_cookie_names, auth_surface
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


class CsrfProtectionMiddleware(BaseHTTPMiddleware):
    """Require an allowlisted browser origin and double-submit CSRF token on API writes."""

    _SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
    _SIGNED_WEBHOOK_PATH = "/api/v1/webhooks/sepay"

    def __init__(self, app, *, settings: Settings) -> None:
        super().__init__(app)
        self._api_prefix = settings.api_prefix.rstrip("/")
        self._allowed_origins = frozenset(
            origin
            for raw in settings.parsed_cors_origins
            if (origin := _canonical_origin(raw)) is not None
        )

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.method.upper() in self._SAFE_METHODS:
            return await call_next(request)
        if not request.url.path.startswith(f"{self._api_prefix}/"):
            return await call_next(request)
        if request.url.path == self._SIGNED_WEBHOOK_PATH:
            return await call_next(request)

        origin = _request_origin(request)
        if origin is None or origin not in self._allowed_origins:
            return _csrf_error("UNTRUSTED_ORIGIN")

        surface = auth_surface(request)
        csrf_cookie = request.cookies.get(auth_cookie_names(surface).csrf)
        csrf_header = request.headers.get("x-csrf-token")
        if (
            not csrf_cookie
            or not csrf_header
            or not secrets.compare_digest(csrf_cookie, csrf_header)
        ):
            return _csrf_error("CSRF_VALIDATION_FAILED")

        return await call_next(request)


def _canonical_origin(value: str) -> str | None:
    try:
        parsed = urlsplit(value)
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            return None
        if parsed.username or parsed.password or parsed.path not in {"", "/"}:
            return None
        if parsed.query or parsed.fragment:
            return None
        port = parsed.port
    except ValueError:
        return None

    scheme = parsed.scheme.casefold()
    host = parsed.hostname.casefold()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if port is None or (scheme == "https" and port == 443) or (scheme == "http" and port == 80):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def _request_origin(request: Request) -> str | None:
    origin = request.headers.get("origin")
    if origin is not None:
        return _canonical_origin(origin)
    referer = request.headers.get("referer")
    if referer is None:
        return None
    try:
        parsed = urlsplit(referer)
        return _canonical_origin(f"{parsed.scheme}://{parsed.netloc}")
    except ValueError:
        return None


def _csrf_error(code: str) -> JSONResponse:
    message = (
        "Nguồn yêu cầu không được phép."
        if code == "UNTRUSTED_ORIGIN"
        else "Yêu cầu bảo mật không hợp lệ."
    )
    return JSONResponse(
        status_code=403,
        content={"error": {"code": code, "message": message}},
        headers={"Cache-Control": "no-store"},
    )


def register_security_middleware(application: FastAPI, settings: Settings) -> None:
    """Attach fail-closed CORS and HTTP security headers without performing I/O."""
    origins = settings.parsed_cors_origins
    application.add_middleware(CsrfProtectionMiddleware, settings=settings)
    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=bool(origins),
        allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Idempotency-Key",
            "X-CSRF-Token",
            "X-Request-ID",
        ],
        expose_headers=["X-Request-ID"],
    )
