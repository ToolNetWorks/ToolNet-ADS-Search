"""Unit tests for TASK 19 security headers and fail-closed CORS middleware."""

from __future__ import annotations

from fastapi.testclient import TestClient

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
