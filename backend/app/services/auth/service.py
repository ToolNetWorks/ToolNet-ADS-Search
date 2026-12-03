"""Authentication, session lifecycle, and personal data management services (TASK 15)."""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.db.session import session_transaction
from backend.app.models.user import Tenant, User
from backend.app.repositories.campaign import PostgresCampaignDraftStore
from backend.app.repositories.history_favorites import (
    PostgresFavoritesRepository,
    PostgresSearchHistoryRepository,
)
from backend.app.repositories.users import (
    SessionRepository,
    TenantRepository,
    UserRepository,
)
from backend.app.schemas.auth import (
    AccountStatus,
    AuthenticatedActor,
    TenantStatus,
    UserRole,
)
from backend.app.schemas.campaign import CampaignDraftRepositoryProtocol
from backend.app.schemas.history_favorites import (
    FavoritesRepositoryProtocol,
    SearchHistoryRepositoryProtocol,
)
from backend.app.services.auth.exceptions import (
    AccountSuspendedError,
    EmailAlreadyExistsError,
    InvalidCredentialsError,
    InvalidPasswordInputError,
    SessionRevokedError,
    UserNotFoundError,
)
from backend.app.services.auth.rate_limit import (
    InMemoryRateLimiter,
    RateLimiterProtocol,
    RateLimitPolicy,
    enforce_rate_limit,
)
from backend.app.services.auth.schemas import (
    AuthResponse,
    ChangePasswordRequest,
    LoginRequest,
    PersonalDataDeletionSummary,
    PersonalDataExport,
    RefreshTokenRequest,
    RegisterRequest,
    SessionSummary,
    TenantSummary,
    TokenPairResponse,
    UserProfileUpdateRequest,
    UserSummary,
)
from backend.app.services.auth.security import (
    build_tenant_slug,
    decode_access_token,
    generate_refresh_token,
    hash_ip_address,
    hash_password_async,
    hash_refresh_token,
    issue_access_token,
    verify_password_async,
)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]
TenantProvisionHook = Callable[[AsyncSession, Tenant, User, datetime], Awaitable[None]]

_LOGIN_RATE_POLICY = RateLimitPolicy(scope_prefix="auth_login", limit=15, window_seconds=300)
_REGISTER_RATE_POLICY = RateLimitPolicy(scope_prefix="auth_register", limit=10, window_seconds=3600)
_REFRESH_TOKEN_TTL_DAYS = 14


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _to_user_summary(row: User) -> UserSummary:
    return UserSummary(
        user_id=row.id,
        tenant_id=row.tenant_id,
        email=row.email,
        full_name=row.full_name,
        role=cast(UserRole, row.role),
        status=cast(AccountStatus, row.status),
        last_login_at=row.last_login_at,
        created_at=row.created_at,
    )


def _to_tenant_summary(row: Tenant) -> TenantSummary:
    return TenantSummary(
        tenant_id=row.id,
        name=row.name,
        slug=row.slug,
        status=cast(TenantStatus, row.status),
        created_at=row.created_at,
    )


def _validate_password_strength(password: str) -> None:
    if len(password) < 8 or password.isspace():
        raise InvalidPasswordInputError()
    has_letter = any(ch.isalpha() for ch in password)
    has_digit = any(ch.isdigit() for ch in password)
    if not (has_letter and has_digit):
        raise InvalidPasswordInputError()


class AuthService:
    """Registration, login, session rotation/revocation, and JWT authentication."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        session_factory: SessionFactory | None = None,
        rate_limiter: RateLimiterProtocol | None = None,
        explicit_jwt_secret: str | None = None,
        on_tenant_registered: TenantProvisionHook | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._rate_limiter: RateLimiterProtocol = rate_limiter or InMemoryRateLimiter()
        self._explicit_jwt_secret = explicit_jwt_secret
        self._on_tenant_registered = on_tenant_registered
        self._clock = clock or _utc_now

    async def register(
        self,
        data: RegisterRequest,
        *,
        user_agent: str | None = None,
        client_ip: str | None = None,
    ) -> AuthResponse:
        now = self._clock().astimezone(UTC)
        ip_key = hash_ip_address(client_ip) or "local"
        await enforce_rate_limit(
            self._rate_limiter, policy=_REGISTER_RATE_POLICY, subject_key=ip_key, now=now
        )
        _validate_password_strength(data.password)

        tenant_id = uuid4()
        user_id = uuid4()
        session_id = uuid4()
        refresh_token = generate_refresh_token()
        refresh_hash = hash_refresh_token(refresh_token)
        workspace_name = data.workspace_name or f"{data.full_name.strip()} Workspace"
        slug = build_tenant_slug(workspace_name, tenant_id.hex)
        pwd_hash = await hash_password_async(data.password)

        async with self._session_factory() as session:
            users_repo = UserRepository(session)
            if await users_repo.get_by_email(data.email) is not None:
                raise EmailAlreadyExistsError()
            tenants_repo = TenantRepository(session)
            sessions_repo = SessionRepository(session)
            try:
                tenant = await tenants_repo.create(
                    id=tenant_id, name=workspace_name, slug=slug, status="active"
                )
                user = await users_repo.create(
                    id=user_id,
                    tenant_id=tenant_id,
                    email=data.email,
                    full_name=data.full_name,
                    password_hash=pwd_hash,
                    role="customer",
                    status="active",
                )
                await sessions_repo.create(
                    id=session_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    refresh_token_hash=refresh_hash,
                    user_agent=user_agent,
                    ip_hash=hash_ip_address(client_ip),
                    expires_at=now + timedelta(days=_REFRESH_TOKEN_TTL_DAYS),
                    now=now,
                )
                await users_repo.touch_login(user_id, at=now)
                if self._on_tenant_registered is not None:
                    await self._on_tenant_registered(session, tenant, user, now)
            except IntegrityError:
                raise EmailAlreadyExistsError() from None

            access_token, expires_in = issue_access_token(
                settings=self.settings,
                explicit_secret=self._explicit_jwt_secret,
                user_id=user_id,
                tenant_id=tenant_id,
                session_id=session_id,
                role="customer",
                now=now,
            )
            return AuthResponse(
                user=_to_user_summary(user).model_copy(update={"last_login_at": now}),
                tenant=_to_tenant_summary(tenant),
                tokens=TokenPairResponse(
                    access_token=access_token,
                    expires_in_seconds=expires_in,
                    refresh_token=refresh_token,
                ),
                session_id=session_id,
            )

    async def bootstrap_admin(
        self,
        data: RegisterRequest,
    ) -> UserSummary:
        """Internal/CLI helper to provision an admin operator (never exposed publicly)."""
        _validate_password_strength(data.password)
        tenant_id = uuid4()
        user_id = uuid4()
        workspace_name = data.workspace_name or "ToolNet Operations"
        slug = build_tenant_slug(workspace_name, tenant_id.hex)
        async with self._session_factory() as session:
            users_repo = UserRepository(session)
            if await users_repo.get_by_email(data.email) is not None:
                raise EmailAlreadyExistsError()
            await TenantRepository(session).create(
                id=tenant_id, name=workspace_name, slug=slug, status="active"
            )
            user = await users_repo.create(
                id=user_id,
                tenant_id=tenant_id,
                email=data.email,
                full_name=data.full_name,
                password_hash=await hash_password_async(data.password),
                role="admin",
                status="active",
            )
            return _to_user_summary(user)

    async def login(
        self,
        data: LoginRequest,
        *,
        user_agent: str | None = None,
        client_ip: str | None = None,
    ) -> AuthResponse:
        now = self._clock().astimezone(UTC)
        rate_subject = f"{data.email}:{hash_ip_address(client_ip) or 'local'}"
        await enforce_rate_limit(
            self._rate_limiter, policy=_LOGIN_RATE_POLICY, subject_key=rate_subject, now=now
        )

        async with self._session_factory() as session:
            users_repo = UserRepository(session)
            user = await users_repo.get_by_email(data.email)
            if user is None or not await verify_password_async(
                data.password, user.password_hash
            ):
                raise InvalidCredentialsError()
            tenant = await TenantRepository(session).get_by_id(user.tenant_id)
            if tenant is None or user.status != "active" or tenant.status != "active":
                raise AccountSuspendedError()

            session_id = uuid4()
            refresh_token = generate_refresh_token()
            await SessionRepository(session).create(
                id=session_id,
                tenant_id=user.tenant_id,
                user_id=user.id,
                refresh_token_hash=hash_refresh_token(refresh_token),
                user_agent=user_agent,
                ip_hash=hash_ip_address(client_ip),
                expires_at=now + timedelta(days=_REFRESH_TOKEN_TTL_DAYS),
                now=now,
            )
            await users_repo.touch_login(user.id, at=now)
            role = cast(UserRole, user.role)
            access_token, expires_in = issue_access_token(
                settings=self.settings,
                explicit_secret=self._explicit_jwt_secret,
                user_id=user.id,
                tenant_id=user.tenant_id,
                session_id=session_id,
                role=role,
                now=now,
            )
            return AuthResponse(
                user=_to_user_summary(user).model_copy(update={"last_login_at": now}),
                tenant=_to_tenant_summary(tenant),
                tokens=TokenPairResponse(
                    access_token=access_token,
                    expires_in_seconds=expires_in,
                    refresh_token=refresh_token,
                ),
                session_id=session_id,
            )

    async def refresh(self, data: RefreshTokenRequest) -> AuthResponse:
        now = self._clock().astimezone(UTC)
        old_hash = hash_refresh_token(data.refresh_token)
        async with self._session_factory() as session:
            sessions_repo = SessionRepository(session)
            sess = await sessions_repo.get_by_refresh_hash(old_hash)
            if sess is None or sess.revoked_at is not None or sess.expires_at <= now:
                raise SessionRevokedError()
            user = await UserRepository(session).get_by_id(sess.user_id)
            tenant = await TenantRepository(session).get_by_id(sess.tenant_id)
            if (
                user is None
                or tenant is None
                or user.status != "active"
                or tenant.status != "active"
            ):
                raise AccountSuspendedError()

            new_refresh = generate_refresh_token()
            await sessions_repo.rotate_refresh_token(
                session_id=sess.id,
                new_refresh_hash=hash_refresh_token(new_refresh),
                new_expires_at=now + timedelta(days=_REFRESH_TOKEN_TTL_DAYS),
                now=now,
            )
            role = cast(UserRole, user.role)
            access_token, expires_in = issue_access_token(
                settings=self.settings,
                explicit_secret=self._explicit_jwt_secret,
                user_id=user.id,
                tenant_id=user.tenant_id,
                session_id=sess.id,
                role=role,
                now=now,
            )
            return AuthResponse(
                user=_to_user_summary(user),
                tenant=_to_tenant_summary(tenant),
                tokens=TokenPairResponse(
                    access_token=access_token,
                    expires_in_seconds=expires_in,
                    refresh_token=new_refresh,
                ),
                session_id=sess.id,
            )

    async def logout(
        self, actor: AuthenticatedActor, *, revoke_all: bool = False
    ) -> int:
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            sessions_repo = SessionRepository(session)
            if revoke_all:
                return await sessions_repo.revoke_all_for_user(
                    user_id=actor.user_id, reason="user_logout_all", now=now
                )
            revoked = await sessions_repo.revoke_session(
                session_id=actor.session_id,
                user_id=actor.user_id,
                reason="user_logout",
                now=now,
            )
            return 1 if revoked else 0

    async def logout_with_refresh_token(
        self, refresh_token: str, *, revoke_all: bool = False
    ) -> int:
        """Revoke the refresh-token session when its access token has expired."""
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            sessions_repo = SessionRepository(session)
            sess = await sessions_repo.get_by_refresh_hash(hash_refresh_token(refresh_token))
            if sess is None or sess.revoked_at is not None or sess.expires_at <= now:
                return 0
            if revoke_all:
                return await sessions_repo.revoke_all_for_user(
                    user_id=sess.user_id, reason="user_logout_all", now=now
                )
            revoked = await sessions_repo.revoke_session(
                session_id=sess.id,
                user_id=sess.user_id,
                reason="user_logout",
                now=now,
            )
            return 1 if revoked else 0

    async def authenticate_access_token(self, token: str) -> AuthenticatedActor:
        now = self._clock().astimezone(UTC)
        claims = decode_access_token(
            token,
            settings=self.settings,
            explicit_secret=self._explicit_jwt_secret,
            now=now,
        )
        try:
            user_id = UUID(claims["user_id"])
            tenant_id = UUID(claims["tenant_id"])
            session_id = UUID(claims["session_id"])
        except ValueError:
            raise InvalidCredentialsError() from None

        async with self._session_factory() as session:
            sess = await SessionRepository(session).get_by_id(session_id)
            if (
                sess is None
                or sess.user_id != user_id
                or sess.tenant_id != tenant_id
                or sess.revoked_at is not None
                or sess.expires_at <= now
            ):
                raise SessionRevokedError()
            user = await UserRepository(session).get_by_id(user_id)
            tenant = await TenantRepository(session).get_by_id(tenant_id)
            if user is None or tenant is None or user.tenant_id != tenant_id:
                raise InvalidCredentialsError()
            if user.status != "active" or tenant.status != "active":
                raise AccountSuspendedError()
            return AuthenticatedActor(
                tenant_id=user.tenant_id,
                user_id=user.id,
                session_id=sess.id,
                role=cast(UserRole, user.role),
                email=user.email,
                full_name=user.full_name,
                account_status=cast(AccountStatus, user.status),
                tenant_status=cast(TenantStatus, tenant.status),
            )


class UserManagementService:
    """Customer profile, session hygiene, GDPR personal data export & erasure (TASK 15)."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory | None = None,
        history_repository: SearchHistoryRepositoryProtocol | None = None,
        favorites_repository: FavoritesRepositoryProtocol | None = None,
        draft_repository: CampaignDraftRepositoryProtocol | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._history_repo: SearchHistoryRepositoryProtocol = (
            history_repository
            or PostgresSearchHistoryRepository(session_factory=self._session_factory)
        )
        self._favorites_repo: FavoritesRepositoryProtocol = (
            favorites_repository
            or PostgresFavoritesRepository(session_factory=self._session_factory)
        )
        self._draft_repo: CampaignDraftRepositoryProtocol = (
            draft_repository
            or PostgresCampaignDraftStore(session_factory=self._session_factory)
        )
        self._clock = clock or _utc_now

    async def get_profile(
        self, actor: AuthenticatedActor
    ) -> tuple[UserSummary, TenantSummary]:
        async with self._session_factory() as session:
            user = await UserRepository(session).get_by_id(actor.user_id)
            tenant = await TenantRepository(session).get_by_id(actor.tenant_id)
            if user is None or tenant is None:
                raise UserNotFoundError()
            return _to_user_summary(user), _to_tenant_summary(tenant)

    async def update_profile(
        self, actor: AuthenticatedActor, data: UserProfileUpdateRequest
    ) -> UserSummary:
        async with self._session_factory() as session:
            updated = await UserRepository(session).update_profile(
                actor.user_id, full_name=data.full_name
            )
            if updated is None:
                raise UserNotFoundError()
            return _to_user_summary(updated)

    async def change_password(
        self, actor: AuthenticatedActor, data: ChangePasswordRequest
    ) -> int:
        _validate_password_strength(data.new_password)
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            users_repo = UserRepository(session)
            user = await users_repo.get_by_id(actor.user_id)
            if user is None:
                raise UserNotFoundError()
            if not await verify_password_async(
                data.current_password, user.password_hash
            ):
                raise InvalidCredentialsError()
            await users_repo.update_password(
                actor.user_id,
                password_hash=await hash_password_async(data.new_password),
            )
            return await SessionRepository(session).revoke_all_for_user(
                user_id=actor.user_id,
                reason="password_changed",
                now=now,
                except_session_id=actor.session_id,
            )

    async def list_sessions(self, actor: AuthenticatedActor) -> tuple[SessionSummary, ...]:
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            rows = await SessionRepository(session).list_active_for_user(
                tenant_id=actor.tenant_id, user_id=actor.user_id, now=now
            )
            return tuple(
                SessionSummary(
                    session_id=r.id,
                    user_agent=r.user_agent,
                    last_seen_at=r.last_seen_at,
                    expires_at=r.expires_at,
                    is_current=(r.id == actor.session_id),
                )
                for r in rows
            )

    async def revoke_session(self, actor: AuthenticatedActor, session_id: UUID) -> bool:
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            return await SessionRepository(session).revoke_session(
                session_id=session_id,
                user_id=actor.user_id,
                reason="user_revoked_session",
                now=now,
            )

    async def export_personal_data(self, actor: AuthenticatedActor) -> PersonalDataExport:
        now = self._clock().astimezone(UTC)
        user_summary, tenant_summary = await self.get_profile(actor)
        sessions = await self.list_sessions(actor)
        history = await self._history_repo.list_for_owner(
            tenant_id=actor.tenant_id, owner_user_id=actor.user_id
        )
        collections = await self._favorites_repo.list_collections_for_owner(
            tenant_id=actor.tenant_id, owner_user_id=actor.user_id
        )
        favorites = await self._favorites_repo.list_favorites_for_owner(
            tenant_id=actor.tenant_id, owner_user_id=actor.user_id
        )
        drafts = await self._draft_repo.list_for_owner(
            tenant_id=actor.tenant_id, owner_user_id=actor.user_id, limit=500, offset=0
        )
        return PersonalDataExport(
            exported_at=now,
            user=user_summary,
            tenant=tenant_summary,
            active_session_count=len(sessions),
            search_history=tuple(h.model_dump(mode="json") for h in history),
            favorite_collections=tuple(c.model_dump(mode="json") for c in collections),
            favorites=tuple(f.model_dump(mode="json") for f in favorites),
            campaign_drafts=tuple(d.model_dump(mode="json") for d in drafts),
        )

    async def delete_personal_data(
        self, actor: AuthenticatedActor
    ) -> PersonalDataDeletionSummary:
        now = self._clock().astimezone(UTC)
        random_unusable = await hash_password_async(secrets.token_urlsafe(32) + "A1!")
        async with self._session_factory() as session:
            counts = await UserRepository(session).delete_personal_data_and_anonymize(
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                anonymized_password_hash=random_unusable,
                deleted_at=now,
            )
        return PersonalDataDeletionSummary(
            deleted_at=now,
            user_id=actor.user_id,
            tenant_id=actor.tenant_id,
            search_history_deleted=counts["search_history_deleted"],
            favorites_deleted=counts["favorites_deleted"],
            collections_deleted=counts["collections_deleted"],
            campaign_drafts_deleted=counts["campaign_drafts_deleted"],
            sessions_deleted=counts["sessions_deleted"],
        )
