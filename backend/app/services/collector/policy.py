from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.core.config import Settings, get_settings
from backend.app.services.collector.exceptions import SourceStorageDeniedError
from backend.app.services.collector.schemas import RetentionPolicyName, StorageRight
from backend.app.utils.url_safety import public_url_for_storage


class PublishedDetail(BaseModel):
    """One public snapshot approved for display outside the general market grant."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    observation_id: UUID
    platform: Literal["meta"]
    library_id: str = Field(pattern=r"^[0-9]+$")
    page_id: str = Field(pattern=r"^[0-9]+$")
    country: str = Field(pattern=r"^[A-Z]{2}$")


class SourceStoragePolicy(BaseModel):
    """Explicit per-provider storage and retention contract."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    storage_right: StorageRight = "denied"
    retention_policy: RetentionPolicyName = "unknown"
    retention_period_days: int | None = Field(default=None, ge=1, le=3650)
    permission_status: str = Field(default="unverified", min_length=1, max_length=32)
    scope: str = Field(default="none", min_length=1, max_length=255)
    permission_reference: str | None = Field(default=None, min_length=1, max_length=255)
    policy_reference: str | None = Field(default=None, min_length=1, max_length=255)
    license_type: str | None = Field(default=None, min_length=1, max_length=120)
    terms_url: str | None = Field(default=None, max_length=500)
    allow_display: bool = False
    allow_creative_urls: bool = False
    allow_cdn_media_urls: bool = False
    allow_observations: bool = True
    allowed_countries: frozenset[str] | None = None
    published_details: tuple[PublishedDetail, ...] = Field(default=(), max_length=100)

    @field_validator("terms_url")
    @classmethod
    def sanitize_terms_url(cls, value: str | None) -> str | None:
        return public_url_for_storage(value)

    @field_validator("allowed_countries")
    @classmethod
    def normalize_countries(cls, value: frozenset[str] | None) -> frozenset[str] | None:
        if value is None:
            return None
        normalized = frozenset(item.strip().upper() for item in value if item.strip())
        if any(len(item) != 2 or not item.isalpha() for item in normalized):
            raise ValueError("Allowed countries must contain 2-letter ISO codes.")
        return normalized

    @model_validator(mode="after")
    def validate_policy_invariants(self) -> SourceStoragePolicy:
        if (
            self.retention_policy == "until_expiry"
            and self.retention_period_days is None
        ):
            raise ValueError(
                "retention_period_days is required when retention_policy is until_expiry."
            )
        if self.allow_display:
            if self.permission_status.casefold() in {"unverified", "denied", "unknown", "revoked", "expired"}:
                raise ValueError("Display permission requires a verified permission_status.")
            if not self.permission_reference and not self.policy_reference:
                raise ValueError("Display permission requires an explicit reference.")
        if self.storage_right == "storable":
            if self.retention_policy not in {"allowed", "until_expiry"}:
                raise ValueError(
                    "Storable source policy must declare retention_policy 'allowed' or 'until_expiry'."
                )
            if self.permission_status.casefold() in {"unverified", "denied", "unknown"}:
                raise ValueError(
                    "Storable source policy requires an explicit verified permission_status."
                )
            if not self.permission_reference and not self.policy_reference:
                raise ValueError(
                    "Storable source policy requires permission_reference or policy_reference."
                )
        return self


class SourcePolicyRegistry:
    """Cached operator configuration for source storage and media boundaries.

    By default, no provider is granted durable storage. Gateway owns upstream
    provider selection and display authorization; this registry only supplies
    the already-verified storage, retention, country, and media configuration.
    """

    def __init__(
        self,
        policies: Mapping[str, SourceStoragePolicy] | None = None,
    ) -> None:
        self._policies: dict[str, SourceStoragePolicy] = {}
        if policies:
            for key, policy in policies.items():
                normalized_key = key.strip().casefold()
                if normalized_key != policy.provider:
                    raise ValueError("Policy registry key must match policy.provider.")
                self._policies[normalized_key] = policy

    def get(self, provider: str) -> SourceStoragePolicy:
        normalized = provider.strip().casefold()
        if not normalized:
            return SourceStoragePolicy(provider="unknown", storage_right="denied")
        existing = self._policies.get(normalized)
        if existing is not None:
            return existing
        return SourceStoragePolicy(
            provider=normalized,
            storage_right="denied",
            retention_policy="unknown",
            permission_status="unverified",
            scope="none",
        )

    def storable_providers(self) -> frozenset[str]:
        """Return providers whose current registry policy grants durable storage."""

        return frozenset(
            provider
            for provider, policy in self._policies.items()
            if policy.storage_right == "storable" and policy.permission_status.casefold() not in {
                "denied", "revoked", "expired", "unverified", "unknown", "suspended", "cache_only",
            }
        )

    def displayable_providers(self) -> frozenset[str]:
        """Return providers with stored data that may be displayed under its grant."""

        return frozenset(
            provider
            for provider, policy in self._policies.items()
            if (policy.storage_right == "storable" or policy.allow_display) and policy.permission_status.casefold() not in {
                "denied", "revoked", "expired", "unverified", "unknown", "suspended", "cache_only",
            }
        )

    def allowed_countries_by_provider(self) -> dict[str, frozenset[str] | None]:
        """Return country scopes for providers whose stored data may be displayed."""

        return {
            provider: policy.allowed_countries
            for provider, policy in self._policies.items()
            if provider in self.displayable_providers()
        }

    def require_storable(
        self,
        provider: str,
        *,
        country_code: str | None = None,
    ) -> SourceStoragePolicy:
        """Verify durable storage permission; reject denied or temporary-only sources."""

        policy = self.get(provider)
        if policy.storage_right == "denied":
            raise SourceStorageDeniedError("denied")
        if policy.storage_right == "temporary_cache_only":
            raise SourceStorageDeniedError("temporary_cache_only")
        if policy.permission_status.casefold() in {"denied", "revoked", "expired", "unverified", "unknown", "suspended", "cache_only"}:
            raise SourceStorageDeniedError("denied")
        if (
            country_code is not None
            and country_code != "ALL"
            and policy.allowed_countries is not None
            and country_code.upper() not in policy.allowed_countries
        ):
            raise SourceStorageDeniedError("country_out_of_scope")
        return policy

    @staticmethod
    def build_provenance_fields(
        policy: SourceStoragePolicy,
        *,
        reference_time: datetime,
    ) -> tuple[str, str, datetime | None, dict[str, Any]]:
        """Build database provenance and retention metadata for TASK 06.4."""

        expires_at: datetime | None = None
        if policy.retention_policy == "until_expiry":
            assert policy.retention_period_days is not None
            expires_at = reference_time + timedelta(days=policy.retention_period_days)

        metadata: dict[str, Any] = {
            "scope": policy.scope,
        }
        if policy.permission_reference is not None:
            metadata["permission_reference"] = policy.permission_reference
        if policy.policy_reference is not None:
            metadata["policy_reference"] = policy.policy_reference
        if policy.retention_period_days is not None:
            metadata["retention_period_days"] = policy.retention_period_days
        if expires_at is not None:
            metadata["retention_expires_at"] = expires_at.isoformat()
        if policy.terms_url is not None:
            metadata["terms_url"] = policy.terms_url
        if policy.license_type is not None:
            metadata["license_type"] = policy.license_type

        return (
            policy.permission_status,
            policy.retention_policy,
            expires_at,
            metadata,
        )


def configured_source_policies(
    settings: Settings | None = None,
) -> SourcePolicyRegistry:
    """Load cached operator-supplied grants; never invent verified permissions."""
    config = settings or get_settings()
    return _configured_source_policies(config.collector_source_policies_json)


@lru_cache(maxsize=1)
def _configured_source_policies(raw_json: str) -> SourcePolicyRegistry:
    raw = json.loads(raw_json)
    if not isinstance(raw, list):
        raise TypeError("COLLECTOR_SOURCE_POLICIES_JSON must be a JSON list")
    policies = [SourceStoragePolicy.model_validate(item) for item in raw]
    if len({item.provider for item in policies}) != len(policies):
        raise ValueError("Source policy providers must be unique")
    return SourcePolicyRegistry({item.provider: item for item in policies})
