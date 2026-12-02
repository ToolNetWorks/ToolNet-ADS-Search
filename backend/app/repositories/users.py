"""Session-injected persistence for tenants, users, sessions, and rate limits (TASK 15)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.user import ApiRateLimitBucket, Tenant, User, UserSession
from backend.app.models.user_activity import (
    CampaignDraftRow,
    FavoriteAdvertisementRow,
    FavoriteCollectionRow,
    SearchHistoryRow,
)
from backend.app.repositories.base import affected_row_count


def _utc_now() -> datetime:
    return datetime.now(UTC)


class TenantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, *, id: UUID, name: str, slug: str, status: str = "active") -> Tenant:
        row = Tenant(id=id, name=name.strip(), slug=slug.strip().casefold(), status=status)
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_by_id(self, tenant_id: UUID) -> Tenant | None:
        return await self.session.scalar(select(Tenant).where(Tenant.id == tenant_id))

    async def get_by_slug(self, slug: str) -> Tenant | None:
        return await self.session.scalar(
            select(Tenant).where(Tenant.slug == slug.strip().casefold())
        )

    async def list_tenants(self, *, limit: int = 50, offset: int = 0) -> list[Tenant]:
        rows = await self.session.scalars(
            select(Tenant).order_by(Tenant.created_at.desc(), Tenant.id.asc()).limit(limit).offset(offset)
        )
        return list(rows.all())

    async def update_status(self, tenant_id: UUID, status: str) -> Tenant | None:
        await self.session.execute(
            update(Tenant).where(Tenant.id == tenant_id).values(status=status, updated_at=_utc_now())
        )
        return await self.get_by_id(tenant_id)


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        id: UUID,
        tenant_id: UUID,
        email: str,
        full_name: str,
        password_hash: str,
        role: str = "customer",
        status: str = "active",
    ) -> User:
        row = User(
            id=id,
            tenant_id=tenant_id,
            email=email.strip().casefold(),
            full_name=full_name.strip(),
            password_hash=password_hash,
            role=role,
            status=status,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_by_id(self, user_id: UUID) -> User | None:
        return await self.session.scalar(select(User).where(User.id == user_id))

    async def get_by_email(self, email: str) -> User | None:
        return await self.session.scalar(
            select(User).where(User.email == email.strip().casefold())
        )

    async def count_users(self) -> int:
        val = await self.session.scalar(select(func.count()).select_from(User))
        return int(val or 0)

    async def list_users(
        self,
        *,
        tenant_id: UUID | None = None,
        role: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[User]:
        stmt = select(User)
        if tenant_id is not None:
            stmt = stmt.where(User.tenant_id == tenant_id)
        if role is not None:
            stmt = stmt.where(User.role == role)
        if status is not None:
            stmt = stmt.where(User.status == status)
        rows = await self.session.scalars(
            stmt.order_by(User.created_at.desc(), User.id.asc()).limit(limit).offset(offset)
        )
        return list(rows.all())

    async def update_profile(self, user_id: UUID, *, full_name: str) -> User | None:
        await self.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(full_name=full_name.strip(), updated_at=_utc_now())
        )
        return await self.get_by_id(user_id)

    async def update_password(self, user_id: UUID, *, password_hash: str) -> None:
        await self.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(password_hash=password_hash, updated_at=_utc_now())
        )

    async def touch_login(self, user_id: UUID, *, at: datetime) -> None:
        await self.session.execute(
            update(User).where(User.id == user_id).values(last_login_at=at.astimezone(UTC))
        )

    async def update_status(self, user_id: UUID, *, status: str) -> User | None:
        await self.session.execute(
            update(User).where(User.id == user_id).values(status=status, updated_at=_utc_now())
        )
        return await self.get_by_id(user_id)

    async def update_role(self, user_id: UUID, *, role: str) -> User | None:
        await self.session.execute(
            update(User).where(User.id == user_id).values(role=role, updated_at=_utc_now())
        )
        return await self.get_by_id(user_id)

    async def delete_personal_data_and_anonymize(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        anonymized_password_hash: str,
        deleted_at: datetime,
    ) -> dict[str, int]:
        """Erase all personal activity/sessions and anonymize user PII cleanly."""
        hist_res = await self.session.execute(
            delete(SearchHistoryRow).where(
                SearchHistoryRow.tenant_id == tenant_id,
                SearchHistoryRow.owner_user_id == user_id,
            )
        )
        fav_res = await self.session.execute(
            delete(FavoriteAdvertisementRow).where(
                FavoriteAdvertisementRow.tenant_id == tenant_id,
                FavoriteAdvertisementRow.owner_user_id == user_id,
            )
        )
        col_res = await self.session.execute(
            delete(FavoriteCollectionRow).where(
                FavoriteCollectionRow.tenant_id == tenant_id,
                FavoriteCollectionRow.owner_user_id == user_id,
            )
        )
        draft_res = await self.session.execute(
            delete(CampaignDraftRow).where(
                CampaignDraftRow.tenant_id == tenant_id,
                CampaignDraftRow.owner_user_id == user_id,
            )
        )
        sess_res = await self.session.execute(
            delete(UserSession).where(
                UserSession.tenant_id == tenant_id,
                UserSession.user_id == user_id,
            )
        )
        anonymized_email = f"deleted-{user_id.hex}@deleted.local"
        await self.session.execute(
            update(User)
            .where(User.id == user_id, User.tenant_id == tenant_id)
            .values(
                email=anonymized_email,
                full_name="Deleted User",
                password_hash=anonymized_password_hash,
                status="deleted",
                deleted_at=deleted_at.astimezone(UTC),
                updated_at=deleted_at.astimezone(UTC),
            )
        )
        return {
            "search_history_deleted": affected_row_count(hist_res),
            "favorites_deleted": affected_row_count(fav_res),
            "collections_deleted": affected_row_count(col_res),
            "campaign_drafts_deleted": affected_row_count(draft_res),
            "sessions_deleted": affected_row_count(sess_res),
        }


class SessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        refresh_token_hash: str,
        user_agent: str | None,
        ip_hash: str | None,
        expires_at: datetime,
        now: datetime,
    ) -> UserSession:
        row = UserSession(
            id=id,
            tenant_id=tenant_id,
            user_id=user_id,
            refresh_token_hash=refresh_token_hash,
            user_agent=user_agent[:512] if user_agent else None,
            ip_hash=ip_hash[:64] if ip_hash else None,
            expires_at=expires_at.astimezone(UTC),
            last_seen_at=now.astimezone(UTC),
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_by_id(self, session_id: UUID) -> UserSession | None:
        return await self.session.scalar(
            select(UserSession).where(UserSession.id == session_id)
        )

    async def get_by_refresh_hash(self, refresh_token_hash: str) -> UserSession | None:
        return await self.session.scalar(
            select(UserSession).where(UserSession.refresh_token_hash == refresh_token_hash)
        )

    async def list_active_for_user(
        self, *, tenant_id: UUID, user_id: UUID, now: datetime
    ) -> list[UserSession]:
        rows = await self.session.scalars(
            select(UserSession)
            .where(
                UserSession.tenant_id == tenant_id,
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > now.astimezone(UTC),
            )
            .order_by(UserSession.last_seen_at.desc(), UserSession.id.asc())
        )
        return list(rows.all())

    async def rotate_refresh_token(
        self,
        *,
        session_id: UUID,
        new_refresh_hash: str,
        new_expires_at: datetime,
        now: datetime,
    ) -> UserSession | None:
        await self.session.execute(
            update(UserSession)
            .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
            .values(
                refresh_token_hash=new_refresh_hash,
                expires_at=new_expires_at.astimezone(UTC),
                last_seen_at=now.astimezone(UTC),
                updated_at=now.astimezone(UTC),
            )
        )
        return await self.get_by_id(session_id)

    async def revoke_session(
        self,
        *,
        session_id: UUID,
        user_id: UUID,
        reason: str,
        now: datetime,
    ) -> bool:
        res = await self.session.execute(
            update(UserSession)
            .where(
                UserSession.id == session_id,
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
            )
            .values(
                revoked_at=now.astimezone(UTC),
                revocation_reason=reason[:128],
                updated_at=now.astimezone(UTC),
            )
        )
        return affected_row_count(res) > 0

    async def revoke_all_for_user(
        self,
        *,
        user_id: UUID,
        reason: str,
        now: datetime,
        except_session_id: UUID | None = None,
    ) -> int:
        stmt = (
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .values(
                revoked_at=now.astimezone(UTC),
                revocation_reason=reason[:128],
                updated_at=now.astimezone(UTC),
            )
        )
        if except_session_id is not None:
            stmt = stmt.where(UserSession.id != except_session_id)
        res = await self.session.execute(stmt)
        return affected_row_count(res)


class RateLimitRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def increment_window(
        self,
        *,
        scope_key: str,
        window_seconds: int,
        now: datetime,
    ) -> tuple[int, datetime]:
        """Atomically increment fixed-window counter and return (new_count, reset_at)."""
        utc_now = now.astimezone(UTC)
        epoch_sec = int(utc_now.timestamp())
        window_epoch = (epoch_sec // window_seconds) * window_seconds
        window_start = datetime.fromtimestamp(window_epoch, tz=UTC)
        expires_at = window_start + timedelta(seconds=window_seconds)

        stmt = (
            pg_insert(ApiRateLimitBucket)
            .values(
                scope_key=scope_key[:255],
                window_seconds=window_seconds,
                window_start=window_start,
                request_count=1,
                expires_at=expires_at,
            )
            .on_conflict_do_update(
                index_elements=[
                    ApiRateLimitBucket.scope_key,
                    ApiRateLimitBucket.window_seconds,
                    ApiRateLimitBucket.window_start,
                ],
                set_={
                    "request_count": ApiRateLimitBucket.request_count + 1,
                    "expires_at": expires_at,
                },
            )
            .returning(ApiRateLimitBucket.request_count)
        )
        count = await self.session.scalar(stmt)
        return int(count or 1), expires_at

    async def purge_expired(self, *, now: datetime) -> int:
        res = await self.session.execute(
            delete(ApiRateLimitBucket).where(
                ApiRateLimitBucket.expires_at <= now.astimezone(UTC)
            )
        )
        return affected_row_count(res)
