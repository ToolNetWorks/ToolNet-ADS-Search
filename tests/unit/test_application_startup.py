from __future__ import annotations

import socket
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient


def test_application_starts_and_serves_openapi_without_network(monkeypatch):
    def deny_network(*args, **kwargs):
        raise AssertionError("application startup attempted network I/O")

    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_network)
    monkeypatch.setattr(socket, "create_connection", deny_network)
    monkeypatch.setattr(socket, "getaddrinfo", deny_network)

    from backend.app.main import create_app

    with TestClient(create_app()) as client:
        openapi = client.get("/openapi.json")
        missing = client.get("/nonexistent")

    assert openapi.status_code == 200
    assert openapi.json()["info"]["title"]
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "HTTP_404"
    assert missing.headers["X-Request-ID"] == missing.json()["error"]["request_id"]


def test_compatibility_reexports_match_canonical_modules():
    from backend.app.api import error_handlers as api_error_handlers
    from backend.app.core import error_handlers as core_error_handlers
    from backend.app.core.config import Settings
    from backend.app.db import url_safety as db_url_safety
    from backend.app.providers.gateway import schemas as gateway_schemas
    from backend.app.providers.vision import OpenAICompatibleVisionProvider
    from backend.app.schemas import ads as shared_ads
    from backend.app.schemas import search as shared_search
    from backend.app.services.search import schemas as search_schemas
    from backend.app.services.vision import OpenAICompatibleVisionClient
    from backend.app.utils import url_safety as utils_url_safety

    for name in (
        "error_response",
        "http_error_handler",
        "register_error_handlers",
        "toolnet_error_handler",
        "unexpected_error_handler",
        "validation_error_handler",
    ):
        assert getattr(core_error_handlers, name) is getattr(api_error_handlers, name)

    assert (
        db_url_safety.public_url_for_storage is utils_url_safety.public_url_for_storage
    )
    assert gateway_schemas.AdMedia is shared_ads.AdMedia
    assert gateway_schemas.MetricRange is shared_ads.MetricRange
    assert gateway_schemas.NormalizedAd is shared_ads.NormalizedAd
    assert gateway_schemas.Cursor is shared_search.Cursor
    assert search_schemas.SearchMode is shared_search.SearchMode
    assert search_schemas.SearchQuery is shared_search.SearchQuery

    client = OpenAICompatibleVisionClient(Settings(_env_file=None))
    assert isinstance(client.provider, OpenAICompatibleVisionProvider)


def test_analytics_and_local_search_import_in_either_order():
    project_root = Path(__file__).resolve().parents[2]
    for imports in (
        (
            "import backend.app.services.search.local; "
            "from backend.app.services.analytics import DomainAnalyzerService, RelatedAdsService"
        ),
        (
            "from backend.app.services.analytics import DomainAnalyzerService, RelatedAdsService; "
            "import backend.app.services.search.local"
        ),
    ):
        result = subprocess.run(
            [sys.executable, "-c", imports],
            cwd=project_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        assert result.returncode == 0, result.stderr
