import json
import re
from typing import Any

from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import JSON

from backend.app.utils.transparency_storage import bounded_transparency

JSONDocument = JSON().with_variant(JSONB(), "postgresql")

_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
_PROVIDER_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
OBSERVATION_METADATA_KEYS = frozenset(
    {
        "source_name",
        "source_status",
        "source_contract_reference",
        "observed_scope",
        "result_scope",
        "publisher_platforms",
        "message_destination_app",
        "messaging_destinations",
        "country_code",
        "language",
        "retention_policy_reference",
        "ad_transparency",
        "details_checked_at",
        "storage_record",
    }
)
PERMISSION_METADATA_KEYS = frozenset(
    {
        "scope",
        "permission_reference",
        "retention_period_days",
        "retention_expires_at",
        "terms_url",
        "license_type",
        "policy_reference",
    }
)


def require_provider(value: str) -> str:
    if not isinstance(value, str) or not _PROVIDER_RE.fullmatch(value):
        raise ValueError("Provider must be a lowercase provider identifier.")
    return value


def require_sha256(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise ValueError("Fingerprint must be a lowercase SHA-256 digest.")
    return value


def safe_source_metadata(
    value: object, *, allowed_keys: frozenset[str]
) -> dict[str, Any] | None:
    """Accept allowlisted scalar provenance only; never store provider responses."""

    if value is None:
        return None
    if not isinstance(value, dict) or len(value) > len(allowed_keys):
        raise ValueError("Provenance metadata must be a bounded allowlisted object.")

    if any(not isinstance(key, str) or key not in allowed_keys for key in value):
        raise ValueError("Provenance metadata contains an unapproved field.")

    sanitized: dict[str, Any] = {}
    for key, item in value.items():
        if key in {"ad_transparency", "storage_record"} and isinstance(item, dict):
            sanitized[key] = bounded_transparency(item)
            continue
        if item is None or isinstance(item, bool):
            sanitized[key] = item
            continue
        if (
            isinstance(item, str)
            and len(item) <= 500
            and not any(
                ord(character) < 32 and character not in "\t\n\r" for character in item
            )
        ):
            sanitized[key] = item
            continue
        if (
            isinstance(item, (int, float))
            and not isinstance(item, bool)
            and len(str(item)) <= 64
        ):
            sanitized[key] = item
            continue
        if (
            key == "publisher_platforms"
            and isinstance(item, list)
            and len(item) <= 20
            and all(
                isinstance(platform, str) and len(platform) <= 32 for platform in item
            )
        ):
            sanitized[key] = [platform.casefold() for platform in item]
            continue
        if (
            key == "messaging_destinations"
            and isinstance(item, list)
            and len(item) <= 20
            and all(
                isinstance(dest, str) and len(dest) <= 32 for dest in item
            )
        ):
            sanitized[key] = [dest.casefold() for dest in item]
            continue
        raise ValueError("Provenance metadata must contain small scalar values only.")

    scalar_metadata = {key: item for key, item in sanitized.items() if key not in {"ad_transparency", "storage_record"}}
    if len(json.dumps(scalar_metadata, ensure_ascii=False, allow_nan=False)) > 4096:
        raise ValueError("Provenance metadata exceeds its storage limit.")
    return sanitized
