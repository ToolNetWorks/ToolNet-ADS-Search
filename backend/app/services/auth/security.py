"""Password hashing, JWT access tokens, and opaque refresh token helpers (TASK 15)."""

from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from pwdlib import PasswordHash
from pwdlib.exceptions import PwdlibError
from pwdlib.hashers.argon2 import Argon2Hasher

from backend.app.core.config import Settings
from backend.app.core.exceptions import ConfigurationError
from backend.app.schemas.auth import UserRole
from backend.app.services.auth.exceptions import (
    InvalidCredentialsError,
    SessionRevokedError,
)
from backend.app.utils.text_normalization import normalize_search_text

_PASSWORD_HASHER = PasswordHash((Argon2Hasher(),))
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9-]+")
_ALLOWED_JWT_ALGORITHMS = frozenset({"HS256", "HS384", "HS512"})


def hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _PASSWORD_HASHER.verify(password, password_hash)
    except (PwdlibError, ValueError, TypeError):
        return False


async def hash_password_async(password: str) -> str:
    """Run CPU-intensive Argon2id hashing off the asyncio event loop."""
    return await asyncio.to_thread(hash_password, password)


async def verify_password_async(password: str, password_hash: str) -> bool:
    """Run CPU-intensive Argon2id verification off the asyncio event loop."""
    return await asyncio.to_thread(verify_password, password, password_hash)


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_ip_address(raw_ip: str | None) -> str | None:
    if raw_ip is None or not raw_ip.strip():
        return None
    return hashlib.sha256(raw_ip.strip().encode("utf-8")).hexdigest()


def build_tenant_slug(name: str, unique_suffix: str) -> str:
    normalized = normalize_search_text(name).replace(" ", "-")
    cleaned = _SLUG_INVALID_RE.sub("-", normalized).strip("-")[:72]
    base = cleaned or "workspace"
    return f"{base}-{unique_suffix[:12].lower()}"


def _resolve_jwt_key(settings: Settings, explicit_secret: str | None) -> tuple[str, str]:
    raw_secret = explicit_secret or (
        settings.jwt_secret.get_secret_value() if settings.jwt_secret is not None else ""
    )
    secret = raw_secret.strip()
    if len(secret) < 16:
        raise ConfigurationError()
    algo = settings.jwt_algorithm.strip().upper()
    if algo not in _ALLOWED_JWT_ALGORITHMS:
        raise ConfigurationError()
    return secret, algo


def issue_access_token(
    *,
    settings: Settings,
    explicit_secret: str | None = None,
    user_id: UUID,
    tenant_id: UUID,
    session_id: UUID,
    role: UserRole,
    now: datetime,
    ttl_minutes: int | None = None,
) -> tuple[str, int]:
    secret, algorithm = _resolve_jwt_key(settings, explicit_secret)
    ttl = ttl_minutes if ttl_minutes is not None else settings.access_token_expire_minutes
    issued_at = now.astimezone(UTC)
    expires_at = issued_at + timedelta(minutes=ttl)
    payload = {
        "sub": str(user_id),
        "tid": str(tenant_id),
        "sid": str(session_id),
        "role": role,
        "typ": "access",
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=algorithm)
    return token, ttl * 60


def decode_access_token(
    token: str,
    *,
    settings: Settings,
    explicit_secret: str | None = None,
    now: datetime | None = None,
) -> dict[str, str]:
    secret, algorithm = _resolve_jwt_key(settings, explicit_secret)
    if not token or not token.strip():
        raise InvalidCredentialsError()
    try:
        if now is not None:
            # Verify signature and expiry cleanly against deterministic test clock if injected.
            claims = jwt.decode(
                token.strip(),
                secret,
                algorithms=[algorithm],
                options={
                    "require": ["sub", "tid", "sid", "role", "exp", "typ"],
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
            now_ts = int(now.astimezone(UTC).timestamp())
            if int(claims["exp"]) <= now_ts:
                raise SessionRevokedError()
            if "iat" in claims and int(claims["iat"]) > now_ts + 60:
                raise InvalidCredentialsError()
        else:
            claims = jwt.decode(
                token.strip(),
                secret,
                algorithms=[algorithm],
                options={"require": ["sub", "tid", "sid", "role", "exp", "typ"]},
            )
    except jwt.ExpiredSignatureError:
        raise SessionRevokedError() from None
    except jwt.InvalidTokenError:
        raise InvalidCredentialsError() from None

    if claims.get("typ") != "access":
        raise InvalidCredentialsError()
    return {
        "user_id": str(claims["sub"]),
        "tenant_id": str(claims["tid"]),
        "session_id": str(claims["sid"]),
        "role": str(claims["role"]),
    }
