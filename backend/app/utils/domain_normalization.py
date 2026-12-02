"""Shared offline Public Suffix List and product domain normalization."""

from __future__ import annotations

import ipaddress
import pathlib
import re
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

from backend.app.models.domain import DOMAIN_EXCLUSIONS
from backend.app.utils.url_safety import public_url_for_storage

_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_HOST_WITH_PORT_RE = re.compile(r"^[^/:?#\s]+:\d{1,5}(?:[/?#].*)?$")

_TRACKING_AND_REDIRECT_DOMAINS: frozenset[str] = DOMAIN_EXCLUSIONS | frozenset(
    {
        "fb.watch",
        "m.me",
        "wa.me",
        "whatsapp.com",
        "api.whatsapp.com",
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

_PSL_PATH = pathlib.Path(__file__).with_name("public_suffix_icann.txt")


@dataclass(frozen=True)
class NormalizedDomainTarget:
    """Normalized product hostname, registrable domain, and optional sanitized URL."""

    hostname: str
    canonical_hostname: str
    registrable_domain: str
    normalized_url: str | None
    is_subdomain: bool


@lru_cache(maxsize=1)
def _load_psl_rules() -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    exact: set[str] = set()
    wildcard: set[str] = set()
    exception: set[str] = set()

    if _PSL_PATH.exists():
        lines = _PSL_PATH.read_text(encoding="utf-8").splitlines()
    else:
        lines = ["com.vn", "co.uk", "com.au", "co.jp"]

    for raw in lines:
        rule = raw.strip().casefold()
        if not rule:
            continue
        if rule.startswith("!"):
            exception.add(rule[1:])
        elif rule.startswith("*."):
            wildcard.add(rule[2:])
        else:
            exact.add(rule)

    return frozenset(exact), frozenset(wildcard), frozenset(exception)


def resolve_registrable_domain(hostname: str) -> str | None:
    """Compute eTLD+1 using the bundled offline ICANN Public Suffix List."""

    labels = hostname.rstrip(".").casefold().split(".")
    if len(labels) < 2 or any(not _DOMAIN_LABEL_RE.fullmatch(label) for label in labels):
        return None

    exact_rules, wildcard_rules, exception_rules = _load_psl_rules()

    best_suffix_len = 1
    found_rule = False
    for idx in range(len(labels)):
        candidate = ".".join(labels[idx:])
        suffix_len = len(labels) - idx
        if candidate in exception_rules:
            best_suffix_len = max(1, suffix_len - 1)
            found_rule = True
            break
        if candidate in exact_rules and (
            not found_rule or suffix_len > best_suffix_len
        ):
            best_suffix_len = suffix_len
            found_rule = True
        if idx + 1 < len(labels):
            parent = ".".join(labels[idx + 1 :])
            if parent in wildcard_rules and (not found_rule or suffix_len > best_suffix_len):
                best_suffix_len = suffix_len
                found_rule = True

    if len(labels) <= best_suffix_len:
        return None
    return ".".join(labels[-(best_suffix_len + 1) :])


def is_excluded_product_domain(hostname: str, registrable_domain: str | None = None) -> bool:
    """Return True for social platforms, link shorteners, and tracking redirectors."""

    check_hosts = [hostname]
    if registrable_domain is not None and registrable_domain != hostname:
        check_hosts.append(registrable_domain)

    for candidate in check_hosts:
        if candidate in _TRACKING_AND_REDIRECT_DOMAINS:
            return True
        if any(
            candidate.endswith(f".{blocked}")
            for blocked in _TRACKING_AND_REDIRECT_DOMAINS
        ):
            return True

    first_label = hostname.split(".", 1)[0]
    return first_label in {"click", "track", "redirect", "redir"}


def inspect_domain_or_url_input(
    value: str | None,
    *,
    require_http_url: bool = False,
) -> tuple[NormalizedDomainTarget | None, str | None]:
    """Validate and normalize a domain, subdomain, landing URL, or website URL offline."""

    if value is None or not isinstance(value, str):
        return None, "empty"
    raw = value.strip()
    if not raw:
        return None, "empty"
    if any(ch.isspace() or ord(ch) < 32 for ch in raw):
        return None, "invalid_url"

    has_scheme = "://" in raw
    if not has_scheme and ":" in raw and not _HOST_WITH_PORT_RE.fullmatch(raw):
        return None, "invalid_url"
    if require_http_url or has_scheme:
        candidate_to_split = raw
    else:
        candidate_to_split = f"https://{raw}"

    try:
        parts = urlsplit(candidate_to_split)
    except ValueError:
        return None, "invalid_url"

    if parts.scheme.casefold() not in {"http", "https"}:
        return None, "invalid_url"
    if parts.username is not None or parts.password is not None:
        return None, "unsafe_url"

    normalized_url: str | None = None
    if has_scheme:
        try:
            normalized_url = public_url_for_storage(raw)
        except ValueError:
            return None, "unsafe_url"

    host = parts.hostname
    if not host:
        return None, "invalid_url"

    try:
        hostname = host.rstrip(".").encode("idna").decode("ascii").casefold()
    except UnicodeError:
        return None, "invalid_hostname"

    if not hostname or len(hostname) > 253 or "." not in hostname:
        return None, "invalid_hostname"

    try:
        ipaddress.ip_address(hostname)
        return None, "ip_address"
    except ValueError:
        pass

    labels = hostname.split(".")
    if any(not _DOMAIN_LABEL_RE.fullmatch(label) for label in labels):
        return None, "invalid_hostname"
    tld = labels[-1]
    if tld.isdigit() or tld in {"local", "internal", "arpa", "localhost"}:
        return None, "invalid_hostname"

    registrable = resolve_registrable_domain(hostname)
    if registrable is None:
        return None, "public_suffix_only"

    if is_excluded_product_domain(hostname, registrable):
        return None, "excluded_domain"

    canonical = hostname
    if canonical.startswith("www."):
        stripped_www = canonical.removeprefix("www.")
        if stripped_www == registrable or stripped_www.endswith(f".{registrable}"):
            canonical = stripped_www

    return (
        NormalizedDomainTarget(
            hostname=hostname,
            canonical_hostname=canonical,
            registrable_domain=registrable,
            normalized_url=normalized_url,
            is_subdomain=(canonical != registrable),
        ),
        None,
    )


def parse_domain_or_url_input(value: str | None) -> NormalizedDomainTarget | None:
    """Normalize any domain, subdomain, or HTTP(S) URL without network requests."""

    target, _ = inspect_domain_or_url_input(value, require_http_url=False)
    return target


def normalize_product_domain(landing_url: str | None) -> tuple[str, str] | None:
    """Extract normalized `(hostname, registrable_domain)` for product landing URLs."""

    target, _ = inspect_domain_or_url_input(landing_url, require_http_url=True)
    if target is None:
        return None
    return target.hostname, target.registrable_domain


def normalize_domain_search_fragment(value: str | None) -> str | None:
    """Normalize a partial domain search fragment safely for fuzzy trigram search."""

    if value is None or not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or any(ch.isspace() or ch in "/\\?#" for ch in cleaned):
        return None
    if "://" in cleaned or "@" in cleaned or ":" in cleaned:
        return None
    cleaned = cleaned.strip(".")
    if not cleaned:
        return None
    try:
        ascii_frag = cleaned.encode("idna").decode("ascii").casefold()
    except UnicodeError:
        return None
    if len(ascii_frag) < 3 or len(ascii_frag) > 253:
        return None
    if not re.fullmatch(r"[a-z0-9.-]+", ascii_frag):
        return None
    if is_excluded_product_domain(ascii_frag):
        return None
    return ascii_frag
