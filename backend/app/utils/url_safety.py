"""Store public and approved CDN media links safely without leaking credentials."""

from urllib.parse import SplitResult, parse_qsl, urlsplit, urlunsplit

APPROVED_CDN_MEDIA_HOST_SUFFIXES = (
    "fbcdn.net",
    "cdninstagram.com",
    "fbsbx.com",
    "tiktokcdn.com",
)

_CDN_CREDENTIAL_QUERY_KEYS = frozenset(
    {
        "access_token",
        "api_key",
        "apikey",
        "x-api-key",
        "x_api_key",
        "x-internal-api-key",
        "authorization",
        "auth_token",
        "bearer",
        "client_secret",
        "password",
        "token",
        "secret",
        "session",
    }
)

_SENSITIVE_PATH_MARKERS = (
    "access_token",
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "private_key",
    "secret",
    "session",
    "signature",
    "signed",
    "token",
)


def is_approved_cdn_host(hostname: str | None) -> bool:
    """Return True only when hostname belongs to an approved ad CDN domain suffix."""
    if not hostname:
        return False
    host = hostname.strip().casefold().rstrip(".")
    if not host:
        return False
    return any(
        host == suffix or host.endswith(f".{suffix}")
        for suffix in APPROVED_CDN_MEDIA_HOST_SUFFIXES
    )


def _validate_base_http_url(
    value: str | None,
    *,
    require_https: bool = False,
) -> tuple[SplitResult, str] | None:
    if value is None or not value.strip():
        return None

    candidate = value.strip()
    try:
        parts = urlsplit(candidate)
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        raise ValueError("URL is invalid and cannot be stored.") from None

    scheme = parts.scheme.casefold()
    allowed_schemes = {"https"} if require_https else {"http", "https"}
    if (
        scheme not in allowed_schemes
        or not hostname
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValueError(
            "Only public HTTP(S) URLs without embedded credentials may be stored."
        )

    hostname = hostname.encode("idna").decode("ascii").casefold().rstrip(".")
    if not hostname or any(
        marker in parts.path.casefold() for marker in _SENSITIVE_PATH_MARKERS
    ):
        raise ValueError("Credential-bearing URLs cannot be stored.")

    authority = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None and not (
        (scheme == "https" and port == 443) or (scheme == "http" and port == 80)
    ):
        authority = f"{authority}:{port}"

    return parts, authority


def is_approved_cdn_media_url(value: str | None) -> bool:
    """Return True when value is a safe HTTPS URL on an approved ad CDN host."""
    if value is None or not value.strip():
        return False
    try:
        validated = _validate_base_http_url(value, require_https=True)
    except ValueError:
        return False
    if validated is None:
        return False
    parts, _ = validated
    host = (parts.hostname or "").casefold().rstrip(".")
    if not is_approved_cdn_host(host):
        return False
    try:
        for q_key, _ in parse_qsl(parts.query, keep_blank_values=True):
            if q_key.casefold() in _CDN_CREDENTIAL_QUERY_KEYS:
                return False
    except ValueError:
        return False
    return True


def cdn_media_url_for_storage(value: str | None) -> str | None:
    """Validate an approved HTTPS ad CDN media URL while preserving CDN signature query params."""
    validated = _validate_base_http_url(value, require_https=True)
    if validated is None:
        return None
    parts, authority = validated
    host = (parts.hostname or "").encode("idna").decode("ascii").casefold().rstrip(".")
    if not is_approved_cdn_host(host):
        raise ValueError("Media CDN hostname is not on the approved ad CDN allowlist.")
    try:
        query_items = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        raise ValueError("URL query string is invalid and cannot be stored.") from None
    if any(k.casefold() in _CDN_CREDENTIAL_QUERY_KEYS for k, _ in query_items):
        raise ValueError("Credential-bearing CDN URLs cannot be stored.")

    safe_parts = SplitResult(
        scheme="https",
        netloc=authority,
        path=parts.path,
        query=parts.query,
        fragment="",
    )
    return urlunsplit(safe_parts)


def public_url_for_storage(value: str | None) -> str | None:
    """Remove URL credentials, query parameters, and fragments before storage."""

    validated = _validate_base_http_url(value, require_https=False)
    if validated is None:
        return None
    parts, authority = validated

    safe_parts = SplitResult(
        scheme=parts.scheme.casefold(),
        netloc=authority,
        path=parts.path,
        query="",
        fragment="",
    )
    return urlunsplit(safe_parts)
