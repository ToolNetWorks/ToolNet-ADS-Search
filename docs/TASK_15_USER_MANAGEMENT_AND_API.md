# TASK 15 — User Management, Persistence & Backend API v1

Updated: 2026-12-02 (UTC+7)

Status: **DONE OFFLINE** (Alembic revision `4f799bf2c318` applied and roundtrip-verified on local PostgreSQL 17.12; Neon sync scheduled with TASK 16 per operator plan). **TASK 16 NEXT; TASK 04 remains IN PROGRESS; progress 14/19.**

## 1. Architecture & Implemented Modules

- **Shared Authentication & RBAC Context (`backend/app/schemas/auth.py`)**:
  - `AuthenticatedActor`: carries `(tenant_id, user_id, session_id, role, email, full_name, account_status, tenant_status)` and projects directly into `CampaignOwnerContext`, `UserWorkspaceContext`, and `MediaDownloadActorContext`.
- **Database Models (`backend/app/models/user.py`, `backend/app/models/user_activity.py`, exported in `backend/app/models/__init__.py`)**:
  - `Tenant` (`tenants`), `User` (`users`), `UserSession` (`user_sessions`), `ApiRateLimitBucket` (`api_rate_limit_buckets`).
  - Persistent customer-activity tables completing TASK 13 and TASK 14 handoffs: `CampaignDraftRow` (`campaign_drafts` with `version` optimistic locking), `SearchHistoryRow` (`search_history`), `FavoriteCollectionRow` (`favorite_collections`), `FavoriteAdvertisementRow` (`favorite_advertisements` with `(tenant_id, owner_user_id, platform, library_id)` uniqueness), and `FavoriteCollectionItemRow` (`favorite_collection_items`), all bound to `tenants.id` & `users.id` with cascading deletes.
  - Alembic revision `4f799bf2c318` (`9e61a1f84c20 → 4f799bf2c318`) registered cleanly in `migrations/env.py`.
- **Repositories (`backend/app/repositories/users.py`, `base.py`, `campaign.py`, `history_favorites.py`, `__init__.py`)**:
  - Shared `affected_row_count` helper in `base.py`.
  - `TenantRepository`, `UserRepository`, `SessionRepository`, `RateLimitRepository`.
  - `PostgresCampaignDraftStore` (implements `CampaignDraftRepositoryProtocol` with `expected_version` CAS updates).
  - `PostgresSearchHistoryRepository` and `PostgresFavoritesRepository` (implements `SearchHistoryRepositoryProtocol` & `FavoritesRepositoryProtocol` with PostgreSQL `ON CONFLICT DO NOTHING` deduplication and batched collection hydration).
- **Auth & User Management Domain (`backend/app/services/auth/`, 33 exports)**:
  - `security.py`: Argon2id hashing via `pwdlib` + `Argon2Hasher`, HS256 JWT issuance/verification (`PyJWT`, fail-closed when `JWT_SECRET` is missing/weak), SHA-256 hashed opaque refresh tokens, IP hashing, tenant slug builder.
  - `rate_limit.py`: `InMemoryRateLimiter` and atomic PostgreSQL `PostgresRateLimiter`.
  - `service.py`: `AuthService` (`register` creating isolated `Tenant` + `customer` `User` — never escalating role via public registration, `bootstrap_admin` internal helper, `login`, `refresh` token rotation revoking replay, `logout`, `authenticate_access_token`) and `UserManagementService` (profile read/update, password change revoking other sessions, session listing/revocation, GDPR personal-data export, complete personal-data erasure & PII anonymization).
- **Versioned API Router Composition (`backend/app/api/v1/`, mounted in `backend/app/main.py`)**:
  - `deps.py`: lazy session injection (zero DB/network I/O at import or `create_app()`), strict Bearer auth guard (`401 AUTHENTICATION_ERROR`), RBAC admin guard (`403 INSUFFICIENT_ROLE`), and `ActorEntitlementBundle` hook prepared for TASK 16.
  - Routers covering `health` (`/health`, `/ready`), `auth`, `users`, `search`, `discovery`, `analytics`, `history`, `favorites`, `campaigns`, and `media_downloads` (54 resolved OpenAPI paths under `/api/v1`).

## 2. Verification Summary (Local PostgreSQL 17.12, Offline)

- **Alembic local PG17 roundtrip**: `upgrade 9e61a1f84c20 → 4f799bf2c318`, `alembic check`, `downgrade → 9e61a1f84c20`, `upgrade → 4f799bf2c318`, `alembic check` all passed (`No new upgrade operations detected.`).
- **Ruff** (`.venv/bin/ruff check backend tests migrations`): `All checks passed!`
- **Mypy** (`.venv/bin/mypy --follow-imports=silent` on 28 TASK 15 files): `Success: no issues found in 28 source files`.
- **Offline Imports, Startup, OpenAPI & Static DAG**: `AUTH_EXPORTS=33`, `OFFLINE_MODS=229`, `DAG_MODS=238` (`0` cycles excluding `TYPE_CHECKING`), `OPENAPI_PATHS=54` (`/api/v1/*`), zero DB/network calls at `create_app()`.
- **Targeted Tests** (`test_application_startup.py`, `test_auth_and_api_v1.py`, `test_history_favorites.py`, `test_database_foundation_postgres.py`, `test_users_and_persistence_postgres.py`, `test_history_favorites_postgres.py`): **`30 passed, 1 warning in 12.27s`**.

## 3. Handoff for TASK 16

- Implement configurable subscription tiers (`Free`, `Basic`, `Pro`, `Unlimited`), atomic usage metering ledger, SePay webhook signature/idempotency verification, DB-backed media download ledger, wire `get_actor_entitlements` + `on_tenant_registered` hook into `AuthService`/API deps, and apply `4f799bf2c318 → <task16_rev>` to Neon `toolnet-ads-search`.
