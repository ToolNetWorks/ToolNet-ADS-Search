"""Unit tests for TASK 19 security headers and fail-closed CORS middleware."""

from __future__ import annotations

from fastapi.testclient import TestClient
from starlette.responses import Response

from backend.app.api.v1.auth_cookies import clear_auth_cookies, set_auth_cookies
from backend.app.core.config import Settings, get_settings
from backend.app.main import create_app


def test_security_headers_applied_on_health_and_sensitive_routes():
    with TestClient(create_app()) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.headers["X-Content-Type-Options"] == "nosniff"
        assert health.headers["X-Frame-Options"] == "DENY"
        assert health.headers["Referrer-Policy"] == "no-referrer"
        assert "camera=()" in health.headers["Permissions-Policy"]

        # Unauthenticated call to sensitive admin/auth endpoints must still return no-store
        admin_res = client.get("/api/v1/admin/overview")
        assert admin_res.status_code == 401
        assert admin_res.headers["Cache-Control"] == "no-store"
        assert admin_res.headers["Pragma"] == "no-cache"


def test_cors_allows_configured_origins_and_rejects_untrusted_or_wildcard(monkeypatch):
    settings = Settings(
        _env_file=None,
        cors_allowed_origins="https://app.toolnet.vn, *, invalid-origin, https://admin.toolnet.vn/",
    )
    assert settings.parsed_cors_origins == [
        "https://app.toolnet.vn",
        "https://admin.toolnet.vn",
    ]

    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:3001")
    get_settings.cache_clear()
    try:
        with TestClient(create_app()) as client:
            allowed = client.options(
                "/api/v1/health",
                headers={
                    "Origin": "http://localhost:3000",
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert allowed.status_code == 200
            assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"

            denied = client.options(
                "/api/v1/health",
                headers={
                    "Origin": "https://evil.example.com",
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert denied.headers.get("access-control-allow-origin") is None
    finally:
        get_settings.cache_clear()


def test_unsafe_api_requests_require_allowlisted_origin_and_matching_csrf(monkeypatch):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://customer.example,https://admin.example")
    get_settings.cache_clear()
    csrf = "csrf-token-for-security-middleware-tests"
    protected_write = "/api/v1/search/local"
    cookie = f"__Host-toolnet-customer-csrf={csrf}"
    try:
        with TestClient(create_app()) as client:
            missing_origin = client.post(
                protected_write,
                headers={"X-CSRF-Token": csrf, "Cookie": cookie},
            )
            assert missing_origin.status_code == 403
            assert missing_origin.json()["error"]["code"] == "UNTRUSTED_ORIGIN"

            untrusted_origin = client.post(
                protected_write,
                headers={
                    "Origin": "https://attacker.example",
                    "X-CSRF-Token": csrf,
                    "Cookie": cookie,
                },
            )
            assert untrusted_origin.status_code == 403

            missing_csrf = client.post(
                protected_write,
                headers={"Origin": "https://customer.example"},
            )
            assert missing_csrf.status_code == 403
            assert missing_csrf.json()["error"]["code"] == "CSRF_VALIDATION_FAILED"

            allowed_referer = client.post(
                protected_write,
                headers={
                    "Referer": "https://customer.example/dashboard",
                    "X-CSRF-Token": csrf,
                    "Cookie": cookie,
                },
            )
            assert allowed_referer.status_code == 401
    finally:
        get_settings.cache_clear()


def test_auth_csrf_cookie_is_host_only_surface_specific_and_secure():
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/auth/csrf", headers={"X-Auth-Surface": "admin"})
    assert response.status_code == 200
    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 1
    csrf_cookie = cookies[0]
    assert csrf_cookie.startswith("__Host-toolnet-admin-csrf=")
    assert "Secure" in csrf_cookie
    assert "HttpOnly" not in csrf_cookie
    assert "SameSite=lax" in csrf_cookie


def test_access_and_refresh_cookie_attributes_are_secure_and_surface_specific():
    for surface in ("customer", "admin"):
        response = Response()
        set_auth_cookies(
            response,
            surface=surface,
            access_token="access-test",
            refresh_token="refresh-test",
            access_max_age=1800,
            refresh_max_age=14 * 24 * 60 * 60,
        )
        cookies = response.headers.getlist("set-cookie")
        assert len(cookies) == 3
        assert cookies[0].startswith(f"__Host-toolnet-{surface}-access=")
        assert "Secure" in cookies[0]
        assert "HttpOnly" in cookies[0]
        assert "SameSite=lax" in cookies[0]
        assert "Domain=" not in cookies[0]
        assert cookies[1].startswith(f"__Secure-toolnet-{surface}-refresh=")
        assert "Path=/api/v1/auth" in cookies[1]
        assert "Secure" in cookies[1]
        assert "HttpOnly" in cookies[1]
        assert "SameSite=lax" in cookies[1]
        assert cookies[2].startswith(f"__Host-toolnet-{surface}-auth-hint=")
        assert "Path=/" in cookies[2]
        assert "Secure" in cookies[2]
        assert "HttpOnly" not in cookies[2]
        assert "SameSite=lax" in cookies[2]

        deleted = Response()
        clear_auth_cookies(deleted, surface=surface)
        delete_headers = deleted.headers.getlist("set-cookie")
        assert any(cookie.startswith(f"__Host-toolnet-{surface}-access=") for cookie in delete_headers)
        assert any(cookie.startswith(f"__Secure-toolnet-{surface}-refresh=") for cookie in delete_headers)
        assert any(cookie.startswith(f"__Host-toolnet-{surface}-auth-hint=") for cookie in delete_headers)


def test_browser_auth_response_schema_excludes_jwt_values():
    from backend.app.api.v1.routers.auth import AuthSessionResponse

    assert "tokens" not in AuthSessionResponse.model_fields
    assert "access_token" not in AuthSessionResponse.model_fields
    assert "refresh_token" not in AuthSessionResponse.model_fields
