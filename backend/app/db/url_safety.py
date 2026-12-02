"""Store public link metadata without user-info, credentials, queries, or fragments."""

from urllib.parse import SplitResult, urlsplit, urlunsplit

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


def public_url_for_storage(value: str | None) -> str | None:
    """Remove URL credentials, query parameters, and fragments before storage."""

    if value is None or not value.strip():
        return None

    candidate = value.strip()
    try:
        parts = urlsplit(candidate)
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        raise ValueError("URL is invalid and cannot be stored.") from None

    if (
        parts.scheme.casefold() not in {"http", "https"}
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
        (parts.scheme.casefold() == "https" and port == 443)
        or (parts.scheme.casefold() == "http" and port == 80)
    ):
        authority = f"{authority}:{port}"

    safe_parts = SplitResult(
        scheme=parts.scheme.casefold(),
        netloc=authority,
        path=parts.path,
        query="",
        fragment="",
    )
    return urlunsplit(safe_parts)
