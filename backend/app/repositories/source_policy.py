"""Shared SQLAlchemy source-policy provenance predicates for repositories."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import and_, exists, func, literal, or_
from sqlalchemy.orm import aliased

from backend.app.models import (
    Advertisement,
    AdvertisementObservation,
    AdvertisementSource,
)

INVALID_PERMISSION_STATUSES: tuple[str, ...] = (
    "unverified",
    "unknown",
    "denied",
    "revoked",
    "expired",
    "cache_only",
    "suspended",
)
VALID_RETENTION_POLICIES: tuple[str, ...] = ("allowed", "until_expiry")


def observation_within_retention(evaluated_at: datetime) -> Any:
    """A fresh source row cannot extend the original observation's lifetime."""
    days = AdvertisementSource.permission_metadata["retention_period_days"].as_integer()
    duration = func.coalesce(func.make_interval(0, 0, 0, days),
                             AdvertisementSource.retention_expires_at - AdvertisementSource.last_seen_at)
    return or_(AdvertisementSource.retention_policy == "allowed",
               AdvertisementObservation.observed_at + duration > evaluated_at)


def valid_source_row_predicate(
    *,
    permitted_providers: frozenset[str],
    evaluated_at: datetime,
    provider_allowed_countries: Mapping[str, frozenset[str] | None] | None = None,
    source_model: Any = AdvertisementSource,
    ad_model: Any = Advertisement,
) -> Any:
    """Return SQL predicate identifying an active, unexpired, permitted source row."""

    if not permitted_providers:
        return literal(False)

    permitted = sorted(permitted_providers)
    base_valid = and_(
        source_model.provider.in_(permitted),
        source_model.retention_policy.in_(VALID_RETENTION_POLICIES),
        or_(
            source_model.retention_policy != "until_expiry",
            source_model.retention_expires_at.is_not(None),
        ),
        or_(
            source_model.retention_expires_at.is_(None),
            source_model.retention_expires_at > evaluated_at,
        ),
        ~func.lower(source_model.permission_status).in_(INVALID_PERMISSION_STATUSES),
    )

    if not provider_allowed_countries:
        return base_valid

    country_clauses: list[Any] = []
    for provider in permitted:
        allowed_countries = provider_allowed_countries.get(provider)
        if allowed_countries is None:
            country_clauses.append(source_model.provider == provider)
            continue
        if not allowed_countries:
            continue
        country_clauses.append(
            and_(
                source_model.provider == provider,
                or_(
                    ad_model.country_code.is_(None),
                    ad_model.country_code.in_(sorted(allowed_countries)),
                ),
            )
        )

    if not country_clauses:
        return literal(False)
    return and_(base_valid, or_(*country_clauses))


def advertisement_source_policy_predicate(
    *,
    permitted_providers: frozenset[str],
    evaluated_at: datetime,
    provider_allowed_countries: Mapping[str, frozenset[str] | None] | None = None,
    ad_model: Any = Advertisement,
) -> Any:
    """Fail-closed advertisement predicate requiring all attached sources be valid."""

    if not permitted_providers:
        return literal(False)

    src_alias = aliased(AdvertisementSource)
    valid_with_scope = valid_source_row_predicate(
        permitted_providers=permitted_providers,
        evaluated_at=evaluated_at,
        provider_allowed_countries=provider_allowed_countries,
        source_model=src_alias,
        ad_model=ad_model,
    )
    return and_(
        exists()
        .where(
            src_alias.advertisement_id == ad_model.id,
            valid_with_scope,
        )
        .correlate(ad_model),
        ~exists()
        .where(
            src_alias.advertisement_id == ad_model.id,
            ~valid_with_scope,
        )
        .correlate(ad_model),
    )
