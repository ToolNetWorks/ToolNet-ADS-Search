from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

from backend.app.providers.gateway.schemas import CacheState
from backend.app.schemas.ads import (
    MESSAGE_DESTINATION_APPS,
    VALID_MESSAGING_DESTINATIONS,
)
from backend.app.schemas.search import SearchQuery
from backend.app.services.search.pagination import query_fingerprint


def utc_now() -> datetime:
    """Return current UTC timestamp."""

    return datetime.now(UTC)


def build_query_fingerprint(query: SearchQuery) -> str:
    """Reuse Search Engine's deterministic SHA-256 query fingerprint."""

    return query_fingerprint(query)


def build_job_idempotency_key(
    *,
    provider: str,
    operation: str,
    query_fingerprint_hex: str | None = None,
    cursor: str | None = None,
    payload_digest: str | None = None,
) -> str:
    """Build a deterministic bounded idempotency key for a collector job."""

    payload = {
        "provider": provider.strip().casefold(),
        "operation": operation.strip(),
        "query_fingerprint": query_fingerprint_hex,
        "cursor": cursor,
        "payload_digest": payload_digest,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    prefix = f"{payload['provider']}:{payload['operation']}"[:64]
    return f"{prefix}:{digest}"


def build_batch_idempotency_key(
    *,
    operation: str,
    batch_index: int,
    records_digest: str,
) -> str:
    """Build a deterministic idempotency key for one batch inside a collector job."""

    payload = {
        "operation": operation,
        "batch_index": batch_index,
        "records_digest": records_digest,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    return f"batch:{batch_index}:{digest}"


def resolve_observation_timing(
    *,
    cache_state: CacheState | None,
    response_received_at: datetime,
    source_observed_at: datetime | None,
    source_updated_at: datetime | None,
) -> tuple[datetime, bool, str]:
    """Separate response receipt time from actual source observation time.

    Re-reading a cache hit or stale cache without an explicit source timestamp
    must never advance `last_seen_at` or fabricate a new upstream scan.
    """

    received_utc = response_received_at.astimezone(UTC)
    source_obs_utc = (
        source_observed_at.astimezone(UTC) if source_observed_at is not None else None
    )
    source_upd_utc = (
        source_updated_at.astimezone(UTC) if source_updated_at is not None else None
    )

    if cache_state in {"hit", "stale"}:
        scope = f"gateway_cache_{cache_state}"
        explicit_source_time = source_obs_utc or source_upd_utc
        if explicit_source_time is not None:
            return explicit_source_time, True, scope
        return received_utc, False, scope

    scope = f"gateway_{cache_state}" if cache_state else "caller_provided"
    observed = source_obs_utc or received_utc
    return observed, True, scope


def build_observation_fingerprint(
    *,
    platform: str,
    library_id: str,
    provider: str,
    status: str | None,
    start_date: date | None,
    end_date: date | None,
    impressions_min: int | None,
    impressions_max: int | None,
    budget: int | None,
    daily_budget: int | None,
    lifetime_budget: int | None,
    budget_currency: str | None,
    current_week_spend: int | None,
    spend_scope: str | None,
    measurement_period: str | None,
    video_views: int | None,
    reaction_count: int | None,
    clicks: int | None,
    cpm: float | None,
    cpc: float | None,
    ctr: float | None,
    frequency: float | None,
    ad_delivery_start_time: datetime | None,
    ad_delivery_stop_time: datetime | None,
    paid_impressions: int | None,
    global_reach: int | None,
    vn_reach: int | None,
    observed_at: datetime,
    source_updated_at: datetime | None,
    allow_last_seen_advance: bool,
    observed_scope: str,
) -> str:
    """Build a deterministic SHA-256 fingerprint preventing duplicate observations."""

    payload: dict[str, Any] = {
        "platform": platform,
        "library_id": library_id,
        "provider": provider,
        "status": status,
        "start_date": start_date.isoformat() if start_date else None,
        "end_date": end_date.isoformat() if end_date else None,
        "impressions_min": impressions_min,
        "impressions_max": impressions_max,
        "budget": budget,
        "daily_budget": daily_budget,
        "lifetime_budget": lifetime_budget,
        "budget_currency": budget_currency,
        "current_week_spend": current_week_spend,
        "spend_scope": spend_scope,
        "measurement_period": measurement_period,
        "video_views": video_views,
        "reaction_count": reaction_count,
        "clicks": clicks,
        "cpm": cpm,
        "cpc": cpc,
        "ctr": ctr,
        "frequency": frequency,
        "ad_delivery_start_time": ad_delivery_start_time.astimezone(UTC).isoformat() if ad_delivery_start_time else None,
        "ad_delivery_stop_time": ad_delivery_stop_time.astimezone(UTC).isoformat() if ad_delivery_stop_time else None,
        "paid_impressions": paid_impressions,
        "global_reach": global_reach,
        "vn_reach": vn_reach,
        "source_updated_at": (
            source_updated_at.astimezone(UTC).isoformat()
            if source_updated_at is not None
            else None
        ),
        "observed_scope": observed_scope,
    }
    if allow_last_seen_advance:
        payload["observed_at"] = observed_at.astimezone(UTC).isoformat()

    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_observation_metadata(
    *,
    provider: str,
    source_status: str | None,
    observed_scope: str,
    result_scope: str,
    publisher_platforms: list[str],
    country_code: str | None,
    language: str | None,
    contract_reference: str | None,
    policy_reference: str | None,
    message_destination_app: str | None = None,
    messaging_destinations: list[str] | None = None,
) -> dict[str, Any]:
    """Build allowlisted observation provenance metadata."""

    metadata: dict[str, Any] = {
        "source_name": provider,
        "observed_scope": observed_scope,
        "result_scope": result_scope,
    }
    if source_status is not None:
        metadata["source_status"] = source_status
    if publisher_platforms:
        metadata["publisher_platforms"] = sorted(
            {item.strip().casefold() for item in publisher_platforms if item.strip()}
        )[:20]
    if (
        isinstance(message_destination_app, str)
        and message_destination_app.strip().casefold() in MESSAGE_DESTINATION_APPS
    ):
        metadata["message_destination_app"] = message_destination_app.strip().casefold()
    # New: messaging_destinations from ADS API contract
    if messaging_destinations:
        metadata["messaging_destinations"] = sorted(
            {item.strip().casefold() for item in messaging_destinations if item.strip() and item.strip().casefold() in VALID_MESSAGING_DESTINATIONS}
        )[:20]
    if country_code is not None:
        metadata["country_code"] = country_code
    if language is not None:
        metadata["language"] = language
    if contract_reference is not None:
        metadata["source_contract_reference"] = contract_reference
    if policy_reference is not None:
        metadata["retention_policy_reference"] = policy_reference
    return metadata


def build_creative_signature(
    creatives: Sequence[tuple[str, str, str | None, str | None]],
) -> str | None:
    """Compute a deterministic SHA-256 signature for an ad's creatives at observation time."""

    if not creatives:
        return None
    normalized = sorted(
        (media_type, creative_id, sha256 or "", phash or "")
        for media_type, creative_id, sha256, phash in creatives
    )
    encoded = json.dumps(normalized, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_ad_snapshot_state_fingerprint(
    *,
    platform: str,
    library_id: str,
    provider: str,
    page_id: str | None,
    status: str,
    start_date: date | None,
    end_date: date | None,
    impressions_min: int | None,
    impressions_max: int | None,
    creative_count: int,
    creative_signature: str | None,
    verified_domain_hosts: Sequence[str],
    observed_scope: str,
) -> str:
    """Hash tracked ad state fields excluding timestamp so intra-day reconfirmations merge."""

    payload = {
        "platform": platform,
        "library_id": library_id,
        "provider": provider,
        "page_id": page_id,
        "status": status,
        "start_date": start_date.isoformat() if start_date else None,
        "end_date": end_date.isoformat() if end_date else None,
        "impressions_min": impressions_min,
        "impressions_max": impressions_max,
        "creative_count": creative_count,
        "creative_signature": creative_signature,
        "verified_domain_hosts": sorted(set(verified_domain_hosts)),
        "observed_scope": observed_scope,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_fanpage_metadata_fingerprint(
    *,
    platform: str,
    page_id: str,
    provider: str,
    page_name: str,
    followers: int | None,
    likes: int | None,
) -> str:
    """Hash Fanpage metadata per provider and snapshot day."""

    payload = {
        "platform": platform,
        "page_id": page_id,
        "provider": provider,
        "page_name": page_name,
        "followers": followers,
        "likes": likes,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
