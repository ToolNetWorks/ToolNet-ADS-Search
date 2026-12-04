"""Offline configuration guards for the direct Meta Official integration."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings

TOKEN = "offline-config-secret"

def test_meta_settings_keep_the_token_secret_and_pin_the_endpoint():
    settings = Settings(
        _env_file=None,
        meta_official_enabled=True,
        meta_api_version="v27.0",
        meta_api_base_url="https://graph.facebook.com",
        meta_access_token=TOKEN,
    )

    assert settings.meta_official_enabled is True
    assert settings.meta_api_version == "v27.0"
    assert settings.meta_api_base_url == "https://graph.facebook.com"
    assert settings.meta_access_token is not None
    assert settings.meta_access_token.get_secret_value() == TOKEN
    assert TOKEN not in repr(settings)
    assert TOKEN not in settings.model_dump_json()

def test_meta_endpoint_and_version_reject_untrusted_values():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, meta_api_base_url="https://evil.example")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, meta_api_base_url="http://graph.facebook.com")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, meta_api_version="27.0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, meta_api_version="v27.0/../../me")

def test_gateway_job_request_cap_cannot_exceed_three():
    assert Settings(_env_file=None, ads_max_requests_per_job=3).ads_max_requests_per_job == 3
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ads_max_requests_per_job=4)
