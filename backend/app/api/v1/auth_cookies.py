"""HTTP-only auth cookie names and operations for the two dashboard surfaces."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fastapi import Request, Response

AuthSurface = Literal["customer", "admin"]


@dataclass(frozen=True)
class AuthCookieNames:
    access: str
    refresh: str
    csrf: str
    session_hint: str


_COOKIE_NAMES = {
    "customer": AuthCookieNames(
        access="__Host-toolnet-customer-access",
        refresh="__Secure-toolnet-customer-refresh",
        csrf="__Host-toolnet-customer-csrf",
        session_hint="__Host-toolnet-customer-auth-hint",
    ),
    "admin": AuthCookieNames(
        access="__Host-toolnet-admin-access",
        refresh="__Secure-toolnet-admin-refresh",
        csrf="__Host-toolnet-admin-csrf",
        session_hint="__Host-toolnet-admin-auth-hint",
    ),
}

_ACCESS_PATH = "/"
_REFRESH_PATH = "/api/v1/auth"
_CSRF_PATH = "/"
_SAME_SITE: Literal["lax"] = "lax"
_SECURE = True
_HTTP_ONLY = True
_CSRF_HTTP_ONLY = False


def auth_surface(request: Request) -> AuthSurface:
    """Resolve the surface selected by the reverse proxy, failing closed to customer."""
    surface = request.headers.get("x-auth-surface", "customer").strip().casefold()
    if surface == "admin":
        return "admin"
    return "customer"


def auth_cookie_names(surface: AuthSurface) -> AuthCookieNames:
    return _COOKIE_NAMES[surface]


def set_auth_cookies(
    response: Response,
    *,
    surface: AuthSurface,
    access_token: str,
    refresh_token: str,
    access_max_age: int,
    refresh_max_age: int,
) -> None:
    names = auth_cookie_names(surface)
    response.set_cookie(
        names.access,
        access_token,
        max_age=access_max_age,
        path=_ACCESS_PATH,
        secure=_SECURE,
        httponly=_HTTP_ONLY,
        samesite=_SAME_SITE,
    )
    response.set_cookie(
        names.refresh,
        refresh_token,
        max_age=refresh_max_age,
        path=_REFRESH_PATH,
        secure=_SECURE,
        httponly=_HTTP_ONLY,
        samesite=_SAME_SITE,
    )
    response.set_cookie(
        names.session_hint,
        "1",
        max_age=refresh_max_age,
        path=_ACCESS_PATH,
        secure=_SECURE,
        httponly=False,
        samesite=_SAME_SITE,
    )


def set_csrf_cookie(response: Response, *, surface: AuthSurface, token: str) -> None:
    response.set_cookie(
        auth_cookie_names(surface).csrf,
        token,
        max_age=14 * 24 * 60 * 60,
        path=_CSRF_PATH,
        secure=_SECURE,
        httponly=_CSRF_HTTP_ONLY,
        samesite=_SAME_SITE,
    )


def clear_auth_cookies(response: Response, *, surface: AuthSurface) -> None:
    names = auth_cookie_names(surface)
    response.delete_cookie(
        names.access,
        path=_ACCESS_PATH,
        secure=_SECURE,
        httponly=_HTTP_ONLY,
        samesite=_SAME_SITE,
    )
    response.delete_cookie(
        names.refresh,
        path=_REFRESH_PATH,
        secure=_SECURE,
        httponly=_HTTP_ONLY,
        samesite=_SAME_SITE,
    )
    response.delete_cookie(
        names.csrf,
        path=_CSRF_PATH,
        secure=_SECURE,
        httponly=_CSRF_HTTP_ONLY,
        samesite=_SAME_SITE,
    )
    response.delete_cookie(
        names.session_hint,
        path=_ACCESS_PATH,
        secure=_SECURE,
        httponly=False,
        samesite=_SAME_SITE,
    )
