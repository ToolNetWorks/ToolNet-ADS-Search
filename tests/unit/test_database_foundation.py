from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from backend.app.core.config import Settings
from backend.app.db.session import _create_search_engine
from backend.app.db.url_safety import public_url_for_storage
from backend.app.models import Advertisement, AdvertisementObservation, Creative, Domain
from backend.app.repositories.base import MAX_PAGE_OFFSET, MAX_PAGE_SIZE, page_bounds

TEST_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_POOLER = "ep-example-endpoint-pooler.c-1.ap-southeast-1.aws.neon.tech"
EXAMPLE_DIRECT = "ep-example-endpoint.c-1.ap-southeast-1.aws.neon.tech"
NEON_PASSWORD = "never-print-this-search-password"


def _neon_url(
    host: str, *, database: str = "toolnet-ads-search", username: str = "search_owner"
) -> str:
    return (
        f"postgresql://{username}:{NEON_PASSWORD}@{host}/{database}"
        "?sslmode=require&channel_binding=require"
    )


def _settings(
    pooled_host: str = EXAMPLE_POOLER,
    direct_host: str = EXAMPLE_DIRECT,
    *,
    pooled_database: str = "toolnet-ads-search",
    direct_database: str = "toolnet-ads-search",
) -> Settings:
    return Settings(
        _env_file=None,
        search_database_url=_neon_url(pooled_host, database=pooled_database),
        search_direct_database_url=_neon_url(direct_host, database=direct_database),
    )


def test_search_neon_pooled_and_direct_urls_require_same_project_and_database():
    settings = _settings()

    assert isinstance(settings.search_database_url, SecretStr)
    assert isinstance(settings.search_direct_database_url, SecretStr)
    assert "channel_binding=require" in settings.search_database_url.get_secret_value()


def test_a_legacy_database_url_never_falls_back_to_the_search_database():
    settings = Settings(
        _env_file=None, database_url="postgresql://legacy.invalid/example"
    )

    with pytest.raises(RuntimeError, match="not configured"):
        _create_search_engine(settings)


@pytest.mark.parametrize(
    ("pooled_host", "direct_host", "pooled_database", "direct_database"),
    [
        (
            EXAMPLE_POOLER,
            "ep-other-endpoint.c-1.ap-southeast-1.aws.neon.tech",
            "toolnet-ads-search",
            "toolnet-ads-search",
        ),
        (EXAMPLE_POOLER, EXAMPLE_DIRECT, "toolnet-ads-search", "different-search-db"),
        (EXAMPLE_POOLER, EXAMPLE_DIRECT, "toolnet-ads-api", "toolnet-ads-api"),
        (
            EXAMPLE_POOLER,
            EXAMPLE_DIRECT,
            "toolnet-ads-api-archive",
            "toolnet-ads-api-archive",
        ),
        (
            EXAMPLE_POOLER,
            EXAMPLE_DIRECT,
            "some-other-neon-database",
            "some-other-neon-database",
        ),
        (EXAMPLE_DIRECT, EXAMPLE_DIRECT, "toolnet-ads-search", "toolnet-ads-search"),
        (EXAMPLE_POOLER, EXAMPLE_POOLER, "toolnet-ads-search", "toolnet-ads-search"),
        ("db.example.org", EXAMPLE_DIRECT, "toolnet-ads-search", "toolnet-ads-search"),
        (
            "postgres.example.neon.tech",
            EXAMPLE_DIRECT,
            "toolnet-ads-search",
            "toolnet-ads-search",
        ),
    ],
)
def test_invalid_search_database_targets_fail_closed(
    pooled_host, direct_host, pooled_database, direct_database
):
    with pytest.raises(ValidationError):
        _settings(
            pooled_host,
            direct_host,
            pooled_database=pooled_database,
            direct_database=direct_database,
        )


def test_search_database_requires_both_urls_and_encrypted_ssl():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, search_database_url=_neon_url(EXAMPLE_POOLER))

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            search_database_url=f"postgresql://owner:{NEON_PASSWORD}@{EXAMPLE_POOLER}/toolnet-ads-search",
            search_direct_database_url=_neon_url(EXAMPLE_DIRECT),
        )


def test_database_pool_settings_are_bounded():
    assert Settings(_env_file=None).search_db_pool_size == 3
    assert Settings(_env_file=None).search_db_max_overflow == 2
    assert Settings(_env_file=None).search_db_pool_timeout == 15
    assert Settings(_env_file=None).search_db_pool_recycle == 300
    assert Settings(_env_file=None).search_db_query_timeout == 30

    with pytest.raises(ValidationError):
        Settings(_env_file=None, search_db_pool_size=0)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, search_db_max_overflow=-1)


@pytest.mark.asyncio
async def test_neon_asyncpg_engine_disables_prepared_statement_caches_and_requires_tls():
    engine = _create_search_engine(_settings())
    try:
        url = engine.url
        _, connect_args = engine.dialect.create_connect_args(url)
        assert url.drivername == "postgresql+asyncpg"
        assert "channel_binding" not in url.query
        assert "sslmode" not in url.query
        assert "ssl" not in url.query
        assert url.query["prepared_statement_cache_size"] == "0"
        assert connect_args["prepared_statement_cache_size"] == 0
        assert engine.dialect.driver == "asyncpg"
        assert engine.sync_engine.dialect.dbapi.asyncpg is not None
        assert engine.pool.size() == 3
        assert engine.pool._max_overflow == 2
        assert engine.echo is False
        assert engine.sync_engine.hide_parameters is True
    finally:
        await engine.dispose()


def test_database_password_is_never_repr_or_validation_error_text():
    settings = _settings()
    assert NEON_PASSWORD not in repr(settings)

    with pytest.raises(ValidationError) as error:
        _settings(
            EXAMPLE_POOLER,
            "ep-other-endpoint.c-1.ap-southeast-1.aws.neon.tech",
        )
    assert NEON_PASSWORD not in str(error.value)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://store.example/products/1?utm_source=ad&signature=secret#details",
            "https://store.example/products/1",
        ),
        (
            "https://store.example/path?access_token=secret",
            "https://store.example/path",
        ),
        ("", None),
        (None, None),
    ],
)
def test_persisted_public_urls_drop_queries_and_fragments(url, expected):
    assert public_url_for_storage(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "https://account:password@shop.example/products",
        "not a URL",
        "https://shop.example/access_token/secret",
        "https://shop.example/api_key/secret",
    ],
)
def test_unsafe_urls_are_rejected_not_persisted(url):
    with pytest.raises(ValueError):
        public_url_for_storage(url)


@pytest.mark.parametrize(
    "hostname",
    [
        "facebook.com",
        "instagram.com",
        "l.facebook.com",
        "shop.instagram.com",
        "t.co",
        "linktr.ee",
    ],
)
def test_platform_and_known_redirect_domains_cannot_be_product_domains(hostname):
    with pytest.raises(ValueError):
        Domain(hostname=hostname, registrable_domain=hostname)


def test_domain_urls_and_subdomains_are_validated_separately_from_redirects():
    domain = Domain(
        hostname="Shop.Example.COM.",
        registrable_domain="example.com",
        verification_status="unverified",
    )

    assert domain.hostname == "shop.example.com"
    assert domain.registrable_domain == "example.com"


def test_creatives_reject_temporary_signed_url_and_allow_only_explicit_public_url():
    with pytest.raises(ValueError, match="cannot be stored"):
        Creative(
            media_url="https://media.example/video?token=secret",
            media_url_kind="temporary",
        )

    creative = Creative(
        media_url_kind="public", media_url="https://media.example/image?key=secret"
    )
    assert creative.media_url == "https://media.example/image"


def test_ad_landing_urls_and_country_values_are_sanitized_before_storage():
    ad = Advertisement(
        library_id="offline-test-ad",
        country_code="vn",
        landing_url="https://shop.example/products?session=secret",
    )

    assert ad.landing_url == "https://shop.example/products"
    assert ad.country_code == "VN"


def test_database_models_expose_all_requested_history_and_provenance():
    assert {"first_seen_at", "last_seen_at", "start_date", "end_date"} <= set(
        Advertisement.__table__.columns.keys()
    )
    assert {
        "provider",
        "observed_at",
        "source_updated_at",
        "observation_fingerprint",
    } <= set(AdvertisementObservation.__table__.columns.keys())
    assert "perceptual_hash" in Creative.__table__.columns
    assert "verification_status" in Domain.__table__.columns


@pytest.mark.parametrize(
    ("page", "page_size", "expected"),
    [(1, 25, (0, 25)), (2, 10, (10, 10)), (100, 1, (99, 1))],
)
def test_repository_pages_always_have_a_bounded_limit_and_offset(
    page, page_size, expected
):
    assert page_bounds(page, page_size) == expected


@pytest.mark.parametrize(
    ("page", "page_size"),
    [(0, 1), (-1, 1), (1, 0), (1, MAX_PAGE_SIZE + 1), (MAX_PAGE_OFFSET + 2, 1)],
)
def test_repository_pagination_rejects_unbounded_or_invalid_pages(page, page_size):
    with pytest.raises(ValueError):
        page_bounds(page, page_size)


def test_importing_database_and_model_modules_never_attempts_a_connection():
    env = os.environ.copy()
    env["PYTHONPATH"] = str(TEST_ROOT)
    env["SEARCH_DATABASE_URL"] = ""
    env["SEARCH_DIRECT_DATABASE_URL"] = ""
    script = (
        "import socket; "
        "socket.socket.connect = lambda *args, **kwargs: "
        "(_ for _ in ()).throw(AssertionError('unexpected database connection')); "
        "import backend.app.db.session as s; "
        "import backend.app.db.health; "
        "import backend.app.models; "
        "assert s._engine is None and s._session_factory is None"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=TEST_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == 0, result.stderr
