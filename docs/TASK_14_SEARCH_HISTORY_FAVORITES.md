# TASK 14 — Search History & Favorites

Updated: 2026-12-02 (UTC+7)

Status: **DONE OFFLINE** (reuses existing Alembic schema `9e61a1f84c20`; no new database migration created before TASK 15 adds `users` and `tenants`). **TASK 15 NEXT; TASK 04 remains IN PROGRESS; progress 13/19.**

## 1. Architecture & Implemented Modules

Implemented strictly within Modular Monolith (`Services → Repositories → DB`) and Guard Clauses / Early Return boundaries (zero Gateway/AI calls when viewing history or favorites, zero VPS media proxying, zero new tables before TASK 15 `users`/`tenants`, zero unauthenticated public CRUD):

- **Shared ownership, retention & repository protocols (`backend/app/schemas/history_favorites.py`)**:
  - `UserActivityEntitlementSpec`, `UserWorkspaceContext`: explicit `(tenant_id, user_id)` ownership context and server-side quota/retention entitlement specification prepared for TASK 15/16.
  - `SearchHistoryRecord`, `FavoriteCollectionRecord`, `FavoriteAdvertisementRecord`.
  - `SearchHistoryRepositoryProtocol`, `FavoritesRepositoryProtocol`: persistence contracts isolating services from storage engines while supporting offline in-memory implementations and future TASK 15 SQLAlchemy repositories.
- **Repository layer (`backend/app/repositories/history_favorites.py`, `backend/app/repositories/ad_search.py`, exported in `backend/app/repositories/__init__.py`)**:
  - Extended `LocalAdSearchCriteria` with additive bounded batch-lookup selectors (`include_advertisement_ids`, `include_platform_library_pairs`) on `AdSearchRepository.search`.
  - `FavoriteAdHydrationRepository`: hydrates saved advertisements in PostgreSQL via `AdSearchRepository` using O(1) bounded batch queries (verified constant `<= 6` SQL statements regardless of favorite count, zero N+1) and enforces live `SourcePolicyRegistry` & DB retention predicates.
  - `InMemorySearchHistoryRepository`, `InMemoryFavoritesRepository`: tenant/owner-isolated in-memory repositories enforcing `(tenant_id, owner_user_id, platform, library_id)` uniqueness and idempotent save/delete semantics for offline verification until TASK 15 adds database user/tenant foreign keys.
- **Shared row mapper reuse (`backend/app/services/search/local.py`)**:
  - Extracted module-level `row_to_local_search_ad` helper so `LocalSearchService` and `FavoritesService` share identical `LocalSearchAd` conversion, 15-metric `AdAnalytics`, `burst_index`, `scaling_score`, duplicate statistics, and `SourcePolicyRegistry` redaction.
- **History & Favorites domain package (`backend/app/services/history_favorites/`)**:
  - `exceptions.py`: typed `ToolNetError` subclasses (`HistoryFavoritesError`, `HistoryEntryNotFoundError`, `HistoryInvalidQueryError`, `HistoryEntitlementError`, `FavoriteNotFoundError`, `FavoriteCollectionNotFoundError`, `FavoriteCollectionConflictError`, `FavoriteInvalidInputError`, `FavoriteEntitlementError`, `SavedAdSourceUnavailableError`).
  - `schemas.py`: keyset cursor utilities (`hist.v1.*`, `fav.v1.*`, `favcol.v1.*`) and DTOs (`RecordSearchHistoryInput`, `SearchHistoryItem`, `SearchHistoryQuery`, `SearchHistoryPage`, `HistoryRerunResult`, `FavoriteCollectionCreate`, `FavoriteCollectionUpdate`, `FavoriteCollectionSummary`, `FavoriteCollectionPage`, `SaveFavoriteInput`, `FavoritesQuery`, `HydratedFavoriteItem`, `SaveFavoriteResult`, `FavoritesPage`).
  - `history.py` (`SearchHistoryService`): records keyword, image (`image_sha256`), video (`video_sha256`), and URL/Reels (`source_platform`, `source_video_id`, sanitized `normalized_source_url`) searches with filters/platforms, status, returned count, and timestamps; supports search within history (Vietnamese normalization), keyset pagination, explicit rerun via `LocalSearchService` / `LocalFirstSearchOrchestrator` / `SearchService` (`ai_requests_made=0`), single delete, owner clear, retention expiration purge, entitlement gating, and strict rejection of raw media bytes, base64 payloads, and credentials.
  - `favorites.py` (`FavoritesService`): idempotent save/remove deduplicated by `(platform, library_id)` per owner (one multi-platform ad remains one advertisement identity without copying full ad payloads into Favorite records), collections (product/category/custom) CRUD & unlinking, personal notes, keyset-paginated filtering/sorting (`NULLS LAST` in both directions), live `SourcePolicyRegistry` & retention redaction (`is_revoked_or_expired=True`, `ad=None`, raises `SavedAdSourceUnavailableError` on intelligence/download actions), and full integration with ADS Detail, 15-metric Analytics, Burst Index, Scaling Score, Growth History (`AdGrowthHistoryService`), Related ADS (`RelatedAdsService`), Campaign Builder (`CampaignBuilderService`), and TASK 04.4 Media Downloader (`AdMediaDownloadService`).
  - `__init__.py`: 27 explicit public exports.

## 2. Core Guarantees Verified

- **Search History Privacy & Zero Auto-Calls**: Opening or searching history issues `api_requests_made == 0` and `ai_requests_made == 0`; raw image/video bytes, `data:image/*` / `data:video/*` / `;base64,` payloads, embedded `user:pass@` URL credentials, `access_token=` / `api_key=` / `authorization=` query secrets, and sensitive filter keys (`token`, `secret`, `password`, `cookie`, `key`, `bytes`, `base64`) are rejected fail-closed (`HistoryInvalidQueryError`).
- **Favorites Deduplication & Saved Intelligence**: Saving the same canonical `(platform, library_id)` ad twice merges collections idempotently and returns `created=False`; multi-platform ads (`facebook`, `instagram`, etc.) stay one identity and do not duplicate metrics.
- **Revocation & Retention Protection**: When a source provider's policy is revoked (`denied` / disallowed country) or database retention expires (`retention_expires_at <= now`), saved references hide sensitive ad content (`ad=None`, `download_capabilities=None`, `is_revoked_or_expired=True`) and reject intelligence/download/campaign calls.
- **TASK 04.4 Download Integration**: From Favorites, `resolve_saved_ad_download` permits ONLY `DIRECT_CDN_DOWNLOAD` and `HTTP_302_REDIRECT` (`vps_proxy_used=False`, forces `source_surface="favorites"`, no FFmpeg, streaming proxy, or VPS media storage).
- **Performance & Pagination**: O(1) bounded batch hydration on PostgreSQL 17 (`<= 6` non-savepoint SQL queries whether hydrating 1 or 3 saved ads, verified identical query count -> zero N+1) and fingerprint-checked keyset cursor pagination (`hist.v1.*`, `fav.v1.*`, `favcol.v1.*`).

## 3. Handoff for TASK 15, TASK 16 & TASK 17

- **TASK 15 (User Management, Persistence & Ownership Enforcement)**:
  - Resolve authenticated `UserWorkspaceContext(tenant_id, user_id, role, entitlements)` from user sessions/JWT.
  - Create PostgreSQL tables `search_history`, `favorite_collections`, `favorite_advertisements`, and `favorite_collection_items` with foreign keys to `tenants(id)` and `users(id)`, row/query isolation on `(tenant_id, owner_user_id)`, canonical unique index on `(tenant_id, owner_user_id, platform, library_id)`, and SQLAlchemy implementations of `SearchHistoryRepositoryProtocol` and `FavoritesRepositoryProtocol` replacing the offline in-memory stores.
  - Add authenticated `/api/v1/history` and `/api/v1/favorites` routes once authentication middleware is in place (never expose unauthenticated CRUD).
- **TASK 16 (Subscription & Entitlements)**:
  - Bind `UserActivityEntitlementSpec` (`can_use_search_history`, `can_rerun_history_queries`, `can_save_favorites`, `can_manage_collections`, `history_retention_days`, `max_history_entries`, `max_saved_favorites`, `max_collections`) from configurable subscription tiers without hardcoding limits.
- **TASK 17 (Customer Dashboard)**:
  - Wire Search History view/filter/rerun/delete and Favorites/Collections/Notes UI, plus `DIRECT_CDN_DOWNLOAD` / `HTTP_302_REDIRECT` download actions via `AdDownloadCapabilities` on saved ads.

## 4. Verification Summary (Local PostgreSQL 17.12, Offline)

All checks ran after the final `.py` edit with external sockets blocked in unit tests and rollback-isolated PG17 in integration tests:

- **Ruff** (`.venv/bin/ruff check backend tests migrations`): `All checks passed!`
- **Mypy** (`.venv/bin/mypy --follow-imports=silent` on 12 TASK 14 source and test files): `Success: no issues found in 12 source files`
- **Exports, Offline Imports, `create_app()`, AST Boundary & Static DAG**:
  - `history_favorites` public exports verified: `27`.
  - All `217` `backend.app.*` modules imported cleanly offline (`API_ROUTES=0`).
  - Static dependency graph across `218` `backend/app` modules passed with `0` cycles (excluding `TYPE_CHECKING`) and `0` schema-to-service/repository/API violations.
- **Alembic Head**: Reused `9e61a1f84c20 (head)` unchanged (Neon untouched; schema/table/index verification covered inside the PG17 integration suite).
- **Targeted TASK 14 Tests** (`tests/unit/test_history_favorites.py` + `tests/integration/test_history_favorites_postgres.py`): `7 passed in 4.40s` (asserts O(1) bounded SQL batch count `len(batch_queries) == len(single_queries) <= 6`, live DB retention redaction, 15-metric analytics, Burst Index, Scaling Score, Growth History, Related ADS, Campaign Builder, and TASK 04.4 CDN/302 downloads).
- **Full Pytest Suite** (single final run against local PG17): **`1010 passed, 1 warning in 127.70s`** (`0 skipped`; preserves pre-existing `StarletteDeprecationWarning`).

## 5. Remaining Limits

- Search History and Favorites persistence uses instance-scoped in-memory repositories (`InMemorySearchHistoryRepository`, `InMemoryFavoritesRepository`) until TASK 15 introduces `users` and `tenants` tables and DB-backed repositories.
- No HTTP API routes, authentication/tenant middleware, customer UI, or live Gateway/AI calls are enabled.
- URL/Reels history replay supports stored `replay_query` metadata cleanly; upstream social video resolution remains governed by TASK 04.3 source availability and offline mocks.
