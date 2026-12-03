"""TASK 15 PostgreSQL 17 integration tests: Users, Auth, Sessions & Persistent Drafts/History/Favorites."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from backend.app.core.config import Settings
from backend.app.repositories import (
    PostgresCampaignDraftStore,
    PostgresFavoritesRepository,
    PostgresSearchHistoryRepository,
)
from backend.app.schemas.search import SearchQuery
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.auth import (
    AccountSuspendedError,
    AuthRateLimitExceededError,
    AuthService,
    ChangePasswordRequest,
    EmailAlreadyExistsError,
    InvalidCredentialsError,
    LoginRequest,
    PostgresRateLimiter,
    RateLimitPolicy,
    RefreshTokenRequest,
    RegisterRequest,
    SessionRevokedError,
    UserManagementService,
    UserProfileUpdateRequest,
    enforce_rate_limit,
)
from backend.app.services.campaign import (
    CampaignBuilderService,
    CampaignDraftConflictError,
    CampaignDraftNotFoundError,
    CampaignDraftService,
    CampaignDraftUpdate,
    CustomerProductInput,
)
from backend.app.services.collector import CollectorService, IngestAdsRequest
from backend.app.services.history_favorites import (
    FavoriteCollectionCreate,
    FavoriteNotFoundError,
    FavoritesService,
    RecordSearchHistoryInput,
    SaveFavoriteInput,
    SearchHistoryService,
)
from tests.fixtures.collector import (
    make_collector_settings,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
)
from tests.fixtures.estimation import make_metric_benchmark
from tests.integration import test_database_foundation_postgres as postgres_fixtures
from tests.integration.test_estimation_postgres import search_service, tx_factory

allow_loopback_postgres = postgres_fixtures.allow_loopback_postgres
pg_engine = postgres_fixtures.pg_engine
pg_session_factory = postgres_fixtures.pg_session_factory

TEST_JWT_SECRET = "task15-pg17-integration-test-jwt-secret-32chars"


class _Clock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: int) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current


@pytest.mark.asyncio
async def test_pg_auth_sessions_rate_limit_and_personal_data_lifecycle(
    pg_session_factory,
) -> None:
    factory = pg_session_factory
    clock = _Clock(datetime(2026, 12, 2, 15, 0, 0, tzinfo=UTC))
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    rate_limiter = PostgresRateLimiter(session_factory=tx_factory(factory))

    auth = AuthService(
        settings=settings,
        session_factory=tx_factory(factory),
        rate_limiter=rate_limiter,
        explicit_jwt_secret=TEST_JWT_SECRET,
        clock=clock,
    )

    email_a = f"user-a-{uuid4().hex[:8]}@example.com"
    email_b = f"user-b-{uuid4().hex[:8]}@example.com"

    reg_a = await auth.register(
        RegisterRequest(
            email=email_a,
            password="Password123!",
            full_name="Nguyễn Văn A",
            workspace_name="Shop Thời Trang A",
        ),
        user_agent="pytest-agent",
        client_ip="127.0.0.1",
    )
    assert reg_a.user.role == "customer"
    assert reg_a.tenant.status == "active"

    # Duplicate email rejected
    with pytest.raises(EmailAlreadyExistsError):
        await auth.register(
            RegisterRequest(
                email=email_a.upper(),
                password="Password123!",
                full_name="Duplicate",
            ),
            client_ip="127.0.0.2",
        )

    reg_b = await auth.register(
        RegisterRequest(
            email=email_b,
            password="Password123!",
            full_name="Trần Thị B",
            workspace_name="Shop B",
        ),
        client_ip="127.0.0.3",
    )
    assert reg_b.tenant.tenant_id != reg_a.tenant.tenant_id

    # Wrong password rejected; valid login issues a second session
    with pytest.raises(InvalidCredentialsError):
        await auth.login(
            LoginRequest(email=email_a, password="WrongPassword1!"),
            client_ip="127.0.0.1",
        )

    login_a = await auth.login(
        LoginRequest(email=email_a, password="Password123!"),
        user_agent="mobile-browser",
        client_ip="127.0.0.1",
    )
    assert login_a.session_id != reg_a.session_id

    actor_a = await auth.authenticate_access_token(login_a.tokens.access_token)
    await auth.authenticate_access_token(reg_a.tokens.access_token)
    actor_b = await auth.authenticate_access_token(reg_b.tokens.access_token)

    # Refresh token rotation revokes old refresh token replay
    refreshed = await auth.refresh(
        RefreshTokenRequest(refresh_token=login_a.tokens.refresh_token)
    )
    assert refreshed.tokens.refresh_token != login_a.tokens.refresh_token
    with pytest.raises(SessionRevokedError):
        await auth.refresh(RefreshTokenRequest(refresh_token=login_a.tokens.refresh_token))

    # PostgreSQL-backed rate limiter blocks above threshold atomically
    rl_policy = RateLimitPolicy(scope_prefix="pg_test", limit=2, window_seconds=60)
    await enforce_rate_limit(rate_limiter, policy=rl_policy, subject_key="key1", now=clock())
    await enforce_rate_limit(rate_limiter, policy=rl_policy, subject_key="key1", now=clock())
    with pytest.raises(AuthRateLimitExceededError):
        await enforce_rate_limit(
            rate_limiter, policy=rl_policy, subject_key="key1", now=clock()
        )

    # Seed an authorized advertisement in PG17 for Favorites + History persistence checks
    prefix = "t15-" + uuid4().hex[:8]
    policy_registry = make_policy_registry(
        make_storable_policy("meta_official", allow_creative_urls=True)
    )
    collector = CollectorService(
        settings=make_collector_settings(),
        policy_registry=policy_registry,
        session_factory=tx_factory(factory),
    )
    ad = make_normalized_ad(
        library_id=f"{prefix}-01",
        page_id=f"pg-{prefix}",
        page_name="Shop A Hà Nội",
        title="Đèn bàn LED chống cận",
        provider="meta_official",
        country_code="VN",
        platforms=["facebook", "instagram"],
        observed_at=clock().isoformat(),
    )
    await collector.ingest_ads(
        IngestAdsRequest(ads=[ad], provider="meta_official", response_received_at=clock())
    )

    # Persistent PostgresCampaignDraftStore (TASK 13 completion)
    benchmarks = BenchmarkRegistry(
        (
            make_metric_benchmark(
                kind="cpm",
                lower_bound=Decimal(2),
                base_value=Decimal(3),
                upper_bound=Decimal(5),
            ),
            make_metric_benchmark(
                kind="frequency",
                currency=None,
                lower_bound=Decimal(2),
                base_value=Decimal(3),
                upper_bound=Decimal(4),
            ),
            make_metric_benchmark(
                kind="ctr",
                currency=None,
                lower_bound=Decimal(1),
                base_value=Decimal(2),
                upper_bound=Decimal(3),
                rate_unit="percent",
            ),
        )
    )
    builder = CampaignBuilderService(
        settings=settings,
        policy_registry=policy_registry,
        benchmarks=benchmarks,
        session_factory=tx_factory(factory),
        clock=clock,
    )
    draft_svc = CampaignDraftService(
        builder=builder,
        draft_store=PostgresCampaignDraftStore(session_factory=tx_factory(factory)),
        clock=clock,
    )
    plan = builder.build_from_product_input(
        CustomerProductInput(product_name="Đèn bàn LED", category="lighting"),
    )
    draft = await draft_svc.create_draft(owner=actor_a.to_campaign_owner(), plan=plan)
    updated_draft = await draft_svc.update_draft(
        owner=actor_a.to_campaign_owner(),
        draft_id=draft.draft_id,
        update=CampaignDraftUpdate(plan_name="Kế hoạch Đèn LED v2"),
        expected_version=1,
    )
    assert updated_draft.version == 2
    with pytest.raises(CampaignDraftConflictError):
        await draft_svc.update_draft(
            owner=actor_a.to_campaign_owner(),
            draft_id=draft.draft_id,
            update=CampaignDraftUpdate(plan_name="Stale Version"),
            expected_version=1,
        )
    with pytest.raises(CampaignDraftNotFoundError):
        await draft_svc.get_draft(owner=actor_b.to_campaign_owner(), draft_id=draft.draft_id)

    # Persistent PostgresSearchHistoryRepository + PostgresFavoritesRepository (TASK 14 completion)
    history_repo = PostgresSearchHistoryRepository(session_factory=tx_factory(factory))
    favorites_repo = PostgresFavoritesRepository(session_factory=tx_factory(factory))
    history_svc = SearchHistoryService(repository=history_repo, clock=clock)
    favorites_svc = FavoritesService(
        settings=settings,
        policy_registry=policy_registry,
        repository=favorites_repo,
        session_factory=tx_factory(factory),
        benchmarks=benchmarks,
        clock=clock,
    )

    h_item = await history_svc.record_search(
        actor_a.to_workspace_context(),
        RecordSearchHistoryInput(
            search_type="keyword",
            status="completed",
            returned_count=1,
            keyword=f"{prefix}-01",
            country="VN",
            replay_query=SearchQuery(keyword=f"{prefix}-01", country="VN"),
        ),
    )
    local_svc = search_service(factory, now=clock(), registry=policy_registry)
    rerun = await history_svc.rerun_entry(
        actor_a.to_workspace_context(), h_item.history_id, local_search_service=local_svc
    )
    assert rerun.response.returned_count == 1  # type: ignore[union-attr]

    col = await favorites_svc.create_collection(
        actor_a.to_workspace_context(),
        FavoriteCollectionCreate(name="Bộ sưu tập Đèn", kind="product"),
    )
    fav1 = await favorites_svc.save_favorite(
        actor_a.to_workspace_context(),
        SaveFavoriteInput(
            platform="meta",
            library_id=f"{prefix}-01",
            collection_ids=(col.collection_id,),
            note="Lưu PG17",
        ),
    )
    assert fav1.created is True
    assert fav1.item.ad is not None

    # Idempotent save on PG17 via ON CONFLICT DO NOTHING
    fav_dup = await favorites_svc.save_favorite(
        actor_a.to_workspace_context(),
        SaveFavoriteInput(platform="meta", library_id=f"{prefix}-01"),
    )
    assert fav_dup.created is False
    assert fav_dup.item.favorite_id == fav1.item.favorite_id

    # Cross-tenant isolation on Favorites
    with pytest.raises(FavoriteNotFoundError):
        await favorites_svc.get_saved_ad_detail(
            actor_b.to_workspace_context(), fav1.item.favorite_id
        )

    # UserManagementService: profile update, change password revokes other session, export & erasure
    user_mgmt = UserManagementService(
        session_factory=tx_factory(factory),
        history_repository=history_repo,
        favorites_repository=favorites_repo,
        draft_repository=PostgresCampaignDraftStore(session_factory=tx_factory(factory)),
        clock=clock,
    )
    updated_user = await user_mgmt.update_profile(
        actor_a, UserProfileUpdateRequest(full_name="Nguyễn Văn A Updated")
    )
    assert updated_user.full_name == "Nguyễn Văn A Updated"

    revoked_others = await user_mgmt.change_password(
        actor_a,
        ChangePasswordRequest(
            current_password="Password123!",
            new_password="NewPassword456!",
        ),
    )
    assert revoked_others == 1
    with pytest.raises(SessionRevokedError):
        await auth.authenticate_access_token(reg_a.tokens.access_token)

    exported = await user_mgmt.export_personal_data(actor_a)
    assert len(exported.search_history) == 1
    assert len(exported.favorites) == 1
    assert len(exported.favorite_collections) == 1
    assert len(exported.campaign_drafts) == 1
    assert "password_hash" not in exported.model_dump()

    deletion = await user_mgmt.delete_personal_data(actor_a)
    assert deletion.search_history_deleted == 1
    assert deletion.favorites_deleted == 1
    assert deletion.collections_deleted == 1
    assert deletion.campaign_drafts_deleted == 1
    assert deletion.sessions_deleted == 2

    # Deleted account can no longer authenticate or login
    with pytest.raises((SessionRevokedError, AccountSuspendedError)):
        await auth.authenticate_access_token(refreshed.tokens.access_token)
    with pytest.raises(InvalidCredentialsError):
        await auth.login(
            LoginRequest(email=email_a, password="NewPassword456!"),
            client_ip="127.0.0.1",
        )
    # User B remains completely unaffected
    actor_b_after = await auth.authenticate_access_token(reg_b.tokens.access_token)
    assert actor_b_after.user_id == reg_b.user.user_id

    revoked = await auth.logout_with_refresh_token(reg_b.tokens.refresh_token)
    assert revoked == 1
    with pytest.raises(SessionRevokedError):
        await auth.authenticate_access_token(reg_b.tokens.access_token)
