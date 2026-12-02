from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlsplit

from pydantic import ValidationError as PydanticValidationError

from backend.app.models.domain import DOMAIN_EXCLUSIONS
from backend.app.providers.gateway.schemas import CacheState
from backend.app.schemas.ads import AdMedia, NormalizedAd
from backend.app.services.collector.policy import SourceStoragePolicy
from backend.app.services.collector.provenance import (
    build_observation_fingerprint,
    build_observation_metadata,
    resolve_observation_timing,
)
from backend.app.services.collector.schemas import SkippedRecord
from backend.app.utils.url_safety import public_url_for_storage

_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
_PHASH_RE = re.compile(r"^[a-f0-9]{16}$")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

_TRACKING_AND_REDIRECT_DOMAINS = DOMAIN_EXCLUSIONS | frozenset(
    {
        "fb.watch",
        "m.me",
        "wa.me",
        "whatsapp.com",
        "tiktok.com",
        "vt.tiktok.com",
        "vm.tiktok.com",
        "youtube.com",
        "youtu.be",
        "goo.gl",
        "ow.ly",
        "is.gd",
        "rebrand.ly",
        "shorturl.at",
        "cutt.ly",
        "buff.ly",
        "t.me",
        "doubleclick.net",
        "adservice.google.com",
        "localhost",
    }
)

_TEMPORARY_CDN_SUFFIXES = (
    "fbcdn.net",
    "cdninstagram.com",
    "fbsbx.com",
    "tiktokcdn.com",
)

_TEMPORARY_QUERY_MARKERS = (
    "oe=",
    "oh=",
    "efg=",
    "_nc_",
    "signature=",
    "sig=",
    "token=",
    "expires=",
    "expire=",
    "x-amz-",
    "policy=",
    "key-pair-id=",
    "hash=",
    "auth=",
    "access_token=",
    "api_key=",
)

_SECOND_LEVEL_SUFFIXES = frozenset(
    {
        "com.vn",
        "net.vn",
        "org.vn",
        "edu.vn",
        "gov.vn",
        "info.vn",
        "biz.vn",
        "int.vn",
        "ac.vn",
        "pro.vn",
        "health.vn",
        "name.vn",
        "co.uk",
        "org.uk",
        "me.uk",
        "net.uk",
        "ac.uk",
        "gov.uk",
        "com.au",
        "net.au",
        "org.au",
        "edu.au",
        "co.jp",
        "ne.jp",
        "or.jp",
        "ac.jp",
        "go.jp",
        "co.kr",
        "or.kr",
        "ne.kr",
        "com.sg",
        "org.sg",
        "edu.sg",
        "com.tw",
        "org.tw",
        "com.hk",
        "com.cn",
        "net.cn",
        "org.cn",
        "com.my",
        "com.ph",
        "co.id",
        "co.th",
        "in.th",
        "com.br",
        "com.mx",
        "co.za",
        "co.nz",
        "co.in",
        "net.in",
        "org.in",
    }
)


@dataclass(frozen=True)
class PreparedFanpage:
    platform: str
    page_id: str
    page_name: str
    has_source_page_name: bool
    page_url: str | None
    avatar_url: str | None
    followers: int | None
    likes: int | None
    observed_at: datetime
    allow_last_seen_advance: bool


@dataclass(frozen=True)
class PreparedCreative:
    platform: str
    library_id: str
    source_provider: str
    provider_creative_id: str
    media_type: str
    media_url: str | None
    media_url_kind: str
    thumbnail_url: str | None
    width: int | None
    height: int | None
    duration_seconds: float | None
    sha256: str | None
    perceptual_hash: str | None
    perceptual_hash_algorithm: str | None
    observed_at: datetime
    allow_last_seen_advance: bool


@dataclass(frozen=True)
class PreparedDomain:
    hostname: str
    registrable_domain: str
    observed_at: datetime
    allow_last_seen_advance: bool


@dataclass(frozen=True)
class PreparedObservation:
    platform: str
    library_id: str
    provider: str
    observed_at: datetime
    source_updated_at: datetime | None
    status: str | None
    start_date: date | None
    end_date: date | None
    impressions_min: int | None
    impressions_max: int | None
    source_metadata: dict[str, Any]
    observation_fingerprint: str


@dataclass(frozen=True)
class PreparedAdRecord:
    platform: str
    library_id: str
    provider: str
    page_id: str | None
    title: str | None
    body: str | None
    description: str | None
    cta: str | None
    landing_url: str | None
    status: str
    start_date: date | None
    end_date: date | None
    publisher_platforms: list[str]
    country_code: str | None
    language: str | None
    category: str | None
    impressions_min: int | None
    impressions_max: int | None
    observed_at: datetime
    allow_last_seen_advance: bool
    domain_hostname: str | None
    observation: PreparedObservation


@dataclass(frozen=True)
class PreparedBatch:
    records_received: int
    records_digest: str
    ads: list[PreparedAdRecord]
    fanpages: list[PreparedFanpage]
    creatives: list[PreparedCreative]
    domains: list[PreparedDomain]
    skipped_records: list[SkippedRecord]
    invalid_count: int
    duplicate_count: int


def normalize_product_domain(landing_url: str | None) -> tuple[str, str] | None:
    """Extract normalized `(hostname, registrable_domain)` for product landing URLs.

    Returns `None` for empty/unsafe URLs, IP literals, Facebook/Instagram
    domains, and known tracking/shortener redirect hosts. Never makes network calls.
    """

    if not landing_url:
        return None
    parts = urlsplit(landing_url)
    host = parts.hostname
    if not host:
        return None

    try:
        hostname = host.rstrip(".").encode("idna").decode("ascii").casefold()
    except UnicodeError:
        return None

    if not hostname or len(hostname) > 253 or "." not in hostname:
        return None
    try:
        ipaddress.ip_address(hostname)
        return None
    except ValueError:
        pass

    labels = hostname.split(".")
    if any(not _DOMAIN_LABEL_RE.fullmatch(label) for label in labels):
        return None
    tld = labels[-1]
    if tld.isdigit() or tld in {"local", "internal", "arpa", "localhost"}:
        return None
    if _is_excluded_domain(hostname):
        return None

    if len(labels) >= 3 and ".".join(labels[-2:]) in _SECOND_LEVEL_SUFFIXES:
        registrable = ".".join(labels[-3:])
    else:
        registrable = ".".join(labels[-2:])

    if _is_excluded_domain(registrable):
        return None
    return hostname, registrable


def _is_excluded_domain(hostname: str) -> bool:
    if hostname in _TRACKING_AND_REDIRECT_DOMAINS:
        return True
    if any(
        hostname.endswith(f".{blocked}") for blocked in _TRACKING_AND_REDIRECT_DOMAINS
    ):
        return True
    first_label = hostname.split(".", 1)[0]
    return first_label in {"click", "track", "redirect", "redir"}


def prepare_batch(
    raw_records: Sequence[NormalizedAd | dict[str, Any]],
    *,
    provider: str,
    platform: str,
    operation: str,
    policy: SourceStoragePolicy,
    default_country_code: str | None,
    cache_state: CacheState | None,
    response_received_at: datetime,
    source_observed_at: datetime | None,
    start_index: int = 0,
) -> PreparedBatch:
    """Validate, normalize, and deduplicate a batch before database writes."""

    normalized_platform = platform.strip().casefold()
    normalized_provider = provider.strip().casefold()
    ads_by_key: dict[tuple[str, str], PreparedAdRecord] = {}
    fanpages_by_key: dict[tuple[str, str], PreparedFanpage] = {}
    creatives_by_key: dict[tuple[str, str, str, str], PreparedCreative] = {}
    domains_by_host: dict[str, PreparedDomain] = {}
    skipped: list[SkippedRecord] = []
    invalid_count = 0
    duplicate_count = 0

    for offset, raw_item in enumerate(raw_records):
        item_index = start_index + offset
        ad_model, parse_error = _coerce_normalized_ad(raw_item)
        if ad_model is None:
            invalid_count += 1
            skipped.append(
                SkippedRecord(
                    index=item_index,
                    library_id=_peek_library_id(raw_item),
                    reason=parse_error,
                )
            )
            continue

        validated = _validate_and_normalize_ad(
            ad_model,
            expected_provider=normalized_provider,
            platform=normalized_platform,
            operation=operation,
            policy=policy,
            default_country_code=default_country_code,
            cache_state=cache_state,
            response_received_at=response_received_at,
            source_observed_at=source_observed_at,
        )
        if isinstance(validated, str):
            invalid_count += 1
            skipped.append(
                SkippedRecord(
                    index=item_index,
                    library_id=ad_model.library_id.strip() or None,
                    reason=validated,
                )
            )
            continue

        prepared_ad, prepared_fanpage, prepared_creatives, prepared_domain = validated
        ad_key = (prepared_ad.platform, prepared_ad.library_id)
        if ad_key in ads_by_key:
            duplicate_count += 1
            skipped.append(
                SkippedRecord(
                    index=item_index,
                    library_id=prepared_ad.library_id,
                    reason="duplicate_in_batch",
                )
            )
            ads_by_key[ad_key] = _merge_ad_records(ads_by_key[ad_key], prepared_ad)
        else:
            ads_by_key[ad_key] = prepared_ad

        if prepared_fanpage is not None:
            fp_key = (prepared_fanpage.platform, prepared_fanpage.page_id)
            if fp_key in fanpages_by_key:
                fanpages_by_key[fp_key] = _merge_fanpages(
                    fanpages_by_key[fp_key], prepared_fanpage
                )
            else:
                fanpages_by_key[fp_key] = prepared_fanpage

        for creative in prepared_creatives:
            cr_key = (
                creative.platform,
                creative.library_id,
                creative.source_provider,
                creative.provider_creative_id,
            )
            if cr_key not in creatives_by_key:
                creatives_by_key[cr_key] = creative

        if prepared_domain is not None:
            if prepared_domain.hostname in domains_by_host:
                existing_domain = domains_by_host[prepared_domain.hostname]
                domains_by_host[prepared_domain.hostname] = PreparedDomain(
                    hostname=existing_domain.hostname,
                    registrable_domain=existing_domain.registrable_domain,
                    observed_at=max(
                        existing_domain.observed_at, prepared_domain.observed_at
                    ),
                    allow_last_seen_advance=(
                        existing_domain.allow_last_seen_advance
                        or prepared_domain.allow_last_seen_advance
                    ),
                )
            else:
                domains_by_host[prepared_domain.hostname] = prepared_domain

    digest_payload = [
        (ad.platform, ad.library_id, ad.observation.observation_fingerprint)
        for ad in sorted(
            ads_by_key.values(), key=lambda item: (item.platform, item.library_id)
        )
    ]
    records_digest = hashlib.sha256(
        json.dumps(digest_payload, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    return PreparedBatch(
        records_received=len(raw_records),
        records_digest=records_digest,
        ads=list(ads_by_key.values()),
        fanpages=list(fanpages_by_key.values()),
        creatives=list(creatives_by_key.values()),
        domains=list(domains_by_host.values()),
        skipped_records=skipped,
        invalid_count=invalid_count,
        duplicate_count=duplicate_count,
    )


def _peek_library_id(raw_item: NormalizedAd | dict[str, Any]) -> str | None:
    if isinstance(raw_item, NormalizedAd):
        return raw_item.library_id.strip()[:255] or None
    if isinstance(raw_item, dict):
        value = raw_item.get("library_id")
        if isinstance(value, str) and value.strip():
            return value.strip()[:255]
    return None


def _coerce_normalized_ad(
    raw_item: NormalizedAd | dict[str, Any],
) -> tuple[NormalizedAd | None, str]:
    if isinstance(raw_item, NormalizedAd):
        return raw_item, ""
    if not isinstance(raw_item, dict):
        return None, "invalid_advertisement_schema"
    try:
        return NormalizedAd.model_validate(raw_item), ""
    except PydanticValidationError:
        return None, "invalid_advertisement_schema"


def _validate_and_normalize_ad(
    ad: NormalizedAd,
    *,
    expected_provider: str,
    platform: str,
    operation: str,
    policy: SourceStoragePolicy,
    default_country_code: str | None,
    cache_state: CacheState | None,
    response_received_at: datetime,
    source_observed_at: datetime | None,
) -> (
    tuple[
        PreparedAdRecord,
        PreparedFanpage | None,
        list[PreparedCreative],
        PreparedDomain | None,
    ]
    | str
):
    ad_provider = ad.provider.strip().casefold()
    if not ad_provider or ad_provider != expected_provider:
        return "provider_mismatch"

    if (
        not isinstance(ad.library_id, str)
        or not ad.library_id.strip()
        or ad.library_id != ad.library_id.strip()
        or len(ad.library_id) > 255
    ):
        return "invalid_library_id"

    extras = ad.model_extra or {}
    country_code = _resolve_country(extras.get("country_code"), default_country_code)
    if country_code == "__INVALID__":
        return "invalid_country_code"
    if (
        country_code is not None
        and policy.allowed_countries is not None
        and country_code not in policy.allowed_countries
    ):
        return "country_out_of_scope"

    start_date, start_ok = _parse_optional_date(ad.start_date)
    end_date, end_ok = _parse_optional_date(ad.end_date)
    if not start_ok or not end_ok:
        return "invalid_date_format"
    if start_date is not None and end_date is not None and end_date < start_date:
        return "invalid_date_range"

    impressions_min, impressions_max, imp_ok = _parse_impressions(ad)
    if not imp_ok:
        return "invalid_impressions_range"

    status, source_status = _resolve_status(ad, extras.get("status"))
    if status is None:
        return "invalid_status"

    item_source_observed_at, obs_ts_ok = _parse_optional_datetime(
        extras.get("observed_at")
    )
    item_source_updated_at, upd_ts_ok = _parse_optional_datetime(
        extras.get("source_updated_at")
    )
    if not obs_ts_ok or not upd_ts_ok:
        return "invalid_source_timestamp"

    observed_at, allow_last_seen_advance, observed_scope = resolve_observation_timing(
        cache_state=cache_state,
        response_received_at=response_received_at,
        source_observed_at=item_source_observed_at or source_observed_at,
        source_updated_at=item_source_updated_at,
    )

    page_id = ad.page_id.strip() if isinstance(ad.page_id, str) else None
    if page_id == "":
        page_id = None
    if page_id is not None and len(page_id) > 255:
        return "invalid_page_id"

    safe_landing_url = _safe_optional_url(ad.landing_url, max_len=2048)
    domain_pair = normalize_product_domain(safe_landing_url)
    prepared_domain: PreparedDomain | None = None
    if domain_pair is not None:
        hostname, registrable_domain = domain_pair
        prepared_domain = PreparedDomain(
            hostname=hostname,
            registrable_domain=registrable_domain,
            observed_at=observed_at,
            allow_last_seen_advance=allow_last_seen_advance,
        )

    prepared_fanpage = _build_fanpage(
        ad,
        platform=platform,
        page_id=page_id,
        extras=extras,
        observed_at=observed_at,
        allow_last_seen_advance=allow_last_seen_advance,
    )
    prepared_creatives = _build_creatives(
        ad,
        platform=platform,
        provider=expected_provider,
        policy=policy,
        observed_at=observed_at,
        allow_last_seen_advance=allow_last_seen_advance,
    )

    platforms = sorted(
        {p.strip().casefold() for p in ad.platforms if isinstance(p, str) and p.strip()}
    )
    language = _clean_short_str(extras.get("language"), max_len=35)
    category = _clean_short_str(extras.get("category"), max_len=255)

    obs_fp = build_observation_fingerprint(
        platform=platform,
        library_id=ad.library_id,
        provider=expected_provider,
        status=status,
        start_date=start_date,
        end_date=end_date,
        impressions_min=impressions_min,
        impressions_max=impressions_max,
        observed_at=observed_at,
        source_updated_at=item_source_updated_at,
        allow_last_seen_advance=allow_last_seen_advance,
        observed_scope=observed_scope,
    )
    obs_metadata = build_observation_metadata(
        provider=expected_provider,
        source_status=source_status,
        observed_scope=observed_scope,
        result_scope=operation,
        publisher_platforms=platforms,
        country_code=country_code,
        language=language,
        contract_reference=policy.permission_reference,
        policy_reference=policy.policy_reference,
    )

    prepared_observation = PreparedObservation(
        platform=platform,
        library_id=ad.library_id,
        provider=expected_provider,
        observed_at=observed_at,
        source_updated_at=item_source_updated_at,
        status=status,
        start_date=start_date,
        end_date=end_date,
        impressions_min=impressions_min,
        impressions_max=impressions_max,
        source_metadata=obs_metadata,
        observation_fingerprint=obs_fp,
    )

    prepared_ad = PreparedAdRecord(
        platform=platform,
        library_id=ad.library_id,
        provider=expected_provider,
        page_id=page_id,
        title=_clean_short_str(ad.title, max_len=1000),
        body=_clean_text(ad.body),
        description=_clean_text(ad.description),
        cta=_clean_short_str(ad.cta_text, max_len=255),
        landing_url=safe_landing_url,
        status=status,
        start_date=start_date,
        end_date=end_date,
        publisher_platforms=platforms,
        country_code=country_code,
        language=language,
        category=category,
        impressions_min=impressions_min,
        impressions_max=impressions_max,
        observed_at=observed_at,
        allow_last_seen_advance=allow_last_seen_advance,
        domain_hostname=prepared_domain.hostname if prepared_domain else None,
        observation=prepared_observation,
    )
    return prepared_ad, prepared_fanpage, prepared_creatives, prepared_domain


def _resolve_country(raw_country: Any, default_country_code: str | None) -> str | None:
    if raw_country is not None:
        if not isinstance(raw_country, str):
            return "__INVALID__"
        candidate = raw_country.strip().upper()
        if not candidate:
            return default_country_code
        if not _COUNTRY_RE.fullmatch(candidate):
            return "__INVALID__"
        return candidate
    if default_country_code is not None and default_country_code != "ALL":
        return default_country_code
    return None


def _parse_optional_date(raw: str | None) -> tuple[date | None, bool]:
    if raw is None:
        return None, True
    candidate = raw.strip()
    if not candidate:
        return None, True
    try:
        if len(candidate) == 10:
            return date.fromisoformat(candidate), True
        parsed_dt = datetime.fromisoformat(candidate)
        return parsed_dt.date(), True
    except ValueError:
        return None, False


def _parse_optional_datetime(raw: Any) -> tuple[datetime | None, bool]:
    if raw is None:
        return None, True
    if isinstance(raw, datetime):
        if raw.tzinfo is None or raw.utcoffset() is None:
            return None, False
        return raw.astimezone(UTC), True
    if not isinstance(raw, str):
        return None, False
    candidate = raw.strip()
    if not candidate:
        return None, True
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None, False
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None, False
    return parsed.astimezone(UTC), True


def _parse_impressions(ad: NormalizedAd) -> tuple[int | None, int | None, bool]:
    if ad.impressions is None:
        return None, None, True
    lower = ad.impressions.lower
    upper = ad.impressions.upper
    if lower is not None and (type(lower) is not int or lower < 0):
        return None, None, False
    if upper is not None and (type(upper) is not int or upper < 0):
        return None, None, False
    if lower is not None and upper is not None and upper < lower:
        return None, None, False
    return lower, upper, True


def _resolve_status(
    ad: NormalizedAd, explicit_status: Any
) -> tuple[str | None, str | None]:
    if explicit_status is not None:
        if not isinstance(explicit_status, str):
            return None, None
        normalized = explicit_status.strip().casefold()
        if normalized not in {"active", "inactive", "paused", "unknown"}:
            return None, None
        return normalized, normalized
    if ad.is_active is True:
        return "active", "active"
    if ad.is_active is False:
        return "inactive", "inactive"
    return "unknown", "unknown"


def _safe_optional_url(raw: Any, *, max_len: int = 2048) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        sanitized = public_url_for_storage(raw)
    except ValueError:
        return None
    if sanitized is None or len(sanitized) > max_len:
        return None
    return sanitized


def _clean_short_str(raw: Any, *, max_len: int) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _clean_text(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    return cleaned or None


def _build_fanpage(
    ad: NormalizedAd,
    *,
    platform: str,
    page_id: str | None,
    extras: dict[str, Any],
    observed_at: datetime,
    allow_last_seen_advance: bool,
) -> PreparedFanpage | None:
    if page_id is None:
        return None
    source_name = _clean_short_str(ad.page_name, max_len=500)
    has_source_page_name = source_name is not None
    page_name = source_name if source_name is not None else page_id[:500]

    followers = _nonnegative_int(extras.get("followers"))
    likes = _nonnegative_int(extras.get("likes"))
    avatar_raw = extras.get("avatar_url") or extras.get("page_avatar_url")
    safe_avatar = (
        _safe_optional_url(avatar_raw)
        if not _is_temporary_or_signed_url(avatar_raw)
        else None
    )

    return PreparedFanpage(
        platform=platform,
        page_id=page_id,
        page_name=page_name,
        has_source_page_name=has_source_page_name,
        page_url=_safe_optional_url(ad.page_url),
        avatar_url=safe_avatar,
        followers=followers,
        likes=likes,
        observed_at=observed_at,
        allow_last_seen_advance=allow_last_seen_advance,
    )


def _nonnegative_int(value: Any) -> int | None:
    if type(value) is int and value >= 0:
        return value
    return None


def _is_temporary_or_signed_url(url: Any) -> bool:
    if not isinstance(url, str) or not url.strip():
        return False
    candidate = url.strip()
    if candidate.casefold().startswith("data:"):
        return True
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return True
    host = (parts.hostname or "").casefold()
    if any(
        host == suffix or host.endswith(f".{suffix}")
        for suffix in _TEMPORARY_CDN_SUFFIXES
    ):
        return True
    query_lower = parts.query.casefold()
    return any(marker in query_lower for marker in _TEMPORARY_QUERY_MARKERS)


def _classify_creative_url(
    raw_url: str | None, *, allow_creative_urls: bool
) -> tuple[str | None, str]:
    if not raw_url or not raw_url.strip():
        return None, "unknown"
    candidate = raw_url.strip()
    if candidate.casefold().startswith("data:"):
        return None, "unknown"
    if _is_temporary_or_signed_url(candidate):
        return None, "temporary"
    if not allow_creative_urls:
        return None, "unknown"
    safe = _safe_optional_url(candidate, max_len=2048)
    if safe is None:
        return None, "unknown"
    return safe, "public"


def _build_creatives(
    ad: NormalizedAd,
    *,
    platform: str,
    provider: str,
    policy: SourceStoragePolicy,
    observed_at: datetime,
    allow_last_seen_advance: bool,
) -> list[PreparedCreative]:
    creatives: list[PreparedCreative] = []
    for index, media in enumerate(ad.media):
        creatives.append(
            _prepare_one_creative(
                media,
                index=index,
                platform=platform,
                library_id=ad.library_id,
                provider=provider,
                policy=policy,
                observed_at=observed_at,
                allow_last_seen_advance=allow_last_seen_advance,
            )
        )
    return creatives


def _prepare_one_creative(
    media: AdMedia,
    *,
    index: int,
    platform: str,
    library_id: str,
    provider: str,
    policy: SourceStoragePolicy,
    observed_at: datetime,
    allow_last_seen_advance: bool,
) -> PreparedCreative:
    extras = media.model_extra or {}
    media_url, media_url_kind = _classify_creative_url(
        media.url, allow_creative_urls=policy.allow_creative_urls
    )
    thumbnail_url = None
    if (
        policy.allow_creative_urls
        and media.thumbnail_url
        and not _is_temporary_or_signed_url(media.thumbnail_url)
    ):
        thumbnail_url = _safe_optional_url(media.thumbnail_url)

    explicit_id = _clean_short_str(
        extras.get("creative_id") or extras.get("id"), max_len=255
    )
    if explicit_id is not None:
        provider_creative_id = explicit_id
    else:
        provider_creative_id = _derive_creative_id(
            media_type=media.type,
            raw_url=media.url,
            index=index,
        )

    width = _positive_int(extras.get("width"))
    height = _positive_int(extras.get("height"))
    duration = _positive_float(extras.get("duration_seconds"))
    sha256 = _valid_sha256(extras.get("sha256"))
    phash, phash_algo = _valid_perceptual_hash(
        extras.get("perceptual_hash"), extras.get("perceptual_hash_algorithm")
    )

    return PreparedCreative(
        platform=platform,
        library_id=library_id,
        source_provider=provider,
        provider_creative_id=provider_creative_id,
        media_type=media.type,
        media_url=media_url,
        media_url_kind=media_url_kind,
        thumbnail_url=thumbnail_url,
        width=width,
        height=height,
        duration_seconds=duration,
        sha256=sha256,
        perceptual_hash=phash,
        perceptual_hash_algorithm=phash_algo,
        observed_at=observed_at,
        allow_last_seen_advance=allow_last_seen_advance,
    )


def _derive_creative_id(*, media_type: str, raw_url: str, index: int) -> str:
    # Strip query/fragment tokens before hashing so rotating CDN signatures
    # still deduplicate cleanly to the same creative slot.
    try:
        parts = urlsplit(raw_url.strip())
        canonical = f"{media_type}:{parts.scheme.casefold()}://{parts.netloc.casefold()}{parts.path}"
    except ValueError:
        canonical = f"{media_type}:invalid:{index}"
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"media:{digest[:40]}"


def _positive_int(value: Any) -> int | None:
    if type(value) is int and value > 0:
        return value
    return None


def _positive_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value)
    return None


def _valid_sha256(value: Any) -> str | None:
    if isinstance(value, str):
        candidate = value.strip().lower()
        if _SHA256_RE.fullmatch(candidate):
            return candidate
    return None


def _valid_perceptual_hash(
    value: Any, algo: Any
) -> tuple[str | None, str | None]:
    if not isinstance(value, str):
        return None, None
    candidate = value.strip().lower()
    if not _PHASH_RE.fullmatch(candidate):
        return None, None
    algo_clean = _clean_short_str(algo, max_len=32) or "dhash-64"
    return candidate, algo_clean


def _merge_ad_records(
    first: PreparedAdRecord, second: PreparedAdRecord
) -> PreparedAdRecord:
    newer, older = (
        (second, first)
        if (second.allow_last_seen_advance, second.observed_at)
        >= (first.allow_last_seen_advance, first.observed_at)
        else (first, second)
    )
    start_date = newer.start_date or older.start_date
    end_date = newer.end_date if newer.end_date is not None else older.end_date
    if start_date is not None and end_date is not None and end_date < start_date:
        end_date = newer.end_date

    imp_min, imp_max = (
        (newer.impressions_min, newer.impressions_max)
        if (newer.impressions_min is not None or newer.impressions_max is not None)
        else (older.impressions_min, older.impressions_max)
    )
    status = newer.status if newer.status != "unknown" else older.status
    platforms = newer.publisher_platforms or older.publisher_platforms
    return PreparedAdRecord(
        platform=newer.platform,
        library_id=newer.library_id,
        provider=newer.provider,
        page_id=newer.page_id or older.page_id,
        title=newer.title or older.title,
        body=newer.body or older.body,
        description=newer.description or older.description,
        cta=newer.cta or older.cta,
        landing_url=newer.landing_url or older.landing_url,
        status=status,
        start_date=start_date,
        end_date=end_date,
        publisher_platforms=platforms,
        country_code=newer.country_code or older.country_code,
        language=newer.language or older.language,
        category=newer.category or older.category,
        impressions_min=imp_min,
        impressions_max=imp_max,
        observed_at=newer.observed_at,
        allow_last_seen_advance=(
            first.allow_last_seen_advance or second.allow_last_seen_advance
        ),
        domain_hostname=newer.domain_hostname or older.domain_hostname,
        observation=newer.observation,
    )


def _merge_fanpages(
    first: PreparedFanpage, second: PreparedFanpage
) -> PreparedFanpage:
    preferred, other = (
        (second, first) if second.observed_at >= first.observed_at else (first, second)
    )
    has_name = preferred.has_source_page_name or other.has_source_page_name
    page_name = (
        preferred.page_name
        if preferred.has_source_page_name
        else (other.page_name if other.has_source_page_name else preferred.page_name)
    )
    return PreparedFanpage(
        platform=preferred.platform,
        page_id=preferred.page_id,
        page_name=page_name,
        has_source_page_name=has_name,
        page_url=preferred.page_url or other.page_url,
        avatar_url=preferred.avatar_url or other.avatar_url,
        followers=(
            preferred.followers if preferred.followers is not None else other.followers
        ),
        likes=preferred.likes if preferred.likes is not None else other.likes,
        observed_at=max(first.observed_at, second.observed_at),
        allow_last_seen_advance=(
            first.allow_last_seen_advance or second.allow_last_seen_advance
        ),
    )
