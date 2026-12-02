# Shared ADS Discovery Feed Engine Report

- **Date**: 2026-12-03 (UTC+7)
- **Alembic Revision**: `e14a8f2c9b10 -> f2a9c4e1b803 (head)` on Neon database `toolnet-ads-search` (PostgreSQL 17.12)
- **Containers**: All 6 Docker Compose containers running and healthy (`backend`, `frontend`, `admin`, `nginx`, `collector`, `tracker`)

## 1. Summary of Architecture & Behavior

### 1.1 Shared Public ADS Database & Cross-Search Ingestion (Zero Tenant Leak)
- Shared public advertisement tables (`advertisements`, `creatives`, `fanpages`, `domains`, `advertisement_observations`, `advertisement_scores`, `creative_groups`) persist valid authorized public ads uniquely by `(platform, library_id)` through `CollectorService` upserts (`ON CONFLICT DO UPDATE`), reusing Gateway cache and local Neon storage.
- Derived searches after product recognition (`POST /api/v1/search/image`, `POST /api/v1/search/video`, `POST /api/v1/search/url`) and targeted Fanpage/Domain/Library ID filters on `POST /api/v1/search/ads` now call `CustomerSearchService.supplement_after_recognition` / `_supplement_targeted_filter` when Neon lacks sufficient fresh matches and live Gateway/collector flags + customer/daily Gateway quotas allow—without double-charging `search` units or calling AI again.
- Private tenant/user entities (`users`, `tenants`, `user_sessions`, `search_history`, `favorite_collections`, `favorite_advertisements`, `campaign_drafts`, temporary uploaded media bytes) stay strictly tenant/user-isolated and are never queried or exposed in the Shared Discovery Feed.

### 1.2 Smart Randomization & Diversity Discovery Feed (`POST`/`GET /api/v1/discovery/feed`)
- Implemented across [`DiscoveryFeedRepository`](../backend/app/repositories/discovery_feed.py) and [`DiscoveryFeedService`](../backend/app/services/discovery/feed.py).
- **Zero Gateway / AI calls**: Reads only authorized public records in Neon (`advertisement_source_policy_predicate`).
- **Deterministic Session Seed + Keyset Cursor (`feed.v1.<base64>`)**:
  - Generates a cryptographic session seed (`generate_discovery_seed`) on page load/refresh and preserves the same seed across scroll pagination (`cursor`), guaranteeing 0 duplicates and stable ordering within a session.
  - Refreshing the page, clearing the keyword filter, or clicking **"Làm mới quảng cáo"** pushes previously shown `library_id` items into bounded client `recently_seen` storage (capped at 150 IDs) and starts a new seed.
- **Bounded Pool + Real-Signal Weighting + Diversity Penalties (No `ORDER BY RANDOM()`)**:
  - Evaluates `seen_tier` (`0` = unseen, `1` = recently seen, providing graceful small-pool fallback when all stored ads were seen), real active status bonus, valid media bonus, 7-day freshness bonus, valid `Scaling Score` / `Burst Index` bonus, and deterministic `hashtext(seed || ':' || id)` jitter over indexed predicates bounded cleanly inside `discovery_candidate_pool` (`LIMIT 2000`).
  - Applies PostgreSQL `row_number()` window penalties over `fanpage_bucket` and `creative_bucket` (`creative_group_id` / normalized creative title) inside `discovery_ranked_pool` so one Fanpage or duplicate creative group cannot flood contiguous positions.
  - Hydrates only the `page_size` selected IDs via `AdSearchRepository.fetch_rows_by_ordered_ids` (zero full-table RAM loads, zero N+1 queries).

### 1.3 Customer Dashboard (`frontend/`)
- Updated [`SearchWorkspace.tsx`](../frontend/src/components/search/SearchWorkspace.tsx) and [`discoveryFeedState.ts`](../frontend/src/lib/discoveryFeedState.ts):
  - Default mode is **Khám phá quảng cáo** (Meta Blue `#0866FF`), featuring tabs (`Tất cả quảng cáo`, `Quảng cáo mới`, `Đang hoạt động`, `Sẵn sàng Scale`, `Đang bứt phá`), quick format chips (`Tất cả định dạng`, `Video`, `Hình ảnh`), and the **"Làm mới quảng cáo"** button.
  - Supports `IntersectionObserver` infinite scroll with fallback `"Tải thêm quảng cáo"` button and deduplicated state merging (`mergeUniqueAds`), without interrupting manual video playback.
  - Submitting a keyword / targeted search switches cleanly into **Tìm kiếm quảng cáo** (`/search/ads`) showing keyword matches only; clearing the keyword or clicking **"Quay lại Khám phá"** returns cleanly to Discovery Feed with a fresh seed.

### 1.4 Admin Dashboard Shared Warehouse Stats & Policies (`admin/`)
- Extended `admin_policy_settings` (`discovery_feed_page_size` 5–50 and 5 Smart Randomization toggle switches) and added `discovery_telemetry_daily` in migration [`f2a9c4e1b803`](../migrations/versions/f2a9c4e1b803_add_discovery_feed_policies_and_telemetry.py).
- [`AdminOperationsRepository.summarize_usage_and_costs`](../backend/app/repositories/admin.py) aggregates real database counts cleanly (zero synthetic stats): unique ads, fanpages, new ads today, active ads, ads with image/video media, Discovery Feed serves (`today`/`total`), local/cache requests (`today`/`total`), and real Gateway upstream requests (`today`/`total`).
- Exposed live policy controls in [`admin/src/app/policies/page.tsx`](../admin/src/app/policies/page.tsx) and live metrics in [`AdminOverviewPanel.tsx`](../admin/src/components/AdminOverviewPanel.tsx).

## 2. Verification Results (Observed After Final Code Edits)

- **Schema Migration (Neon Direct Endpoint & Isolated PG17)**:
  - Neon `toolnet-ads-search`: `e14a8f2c9b10 -> f2a9c4e1b803`, `alembic check` -> `No new upgrade operations detected.`
- **Backend Scoped Checks**:
  - Targeted unit suite (`test_discovery_feed.py`, `test_discovery_library_and_statistics.py`, `test_customer_search.py`, `test_winning_product_discovery.py`): **19 passed**.
  - Isolated PG17 integration suite (`test_discovery_feed_postgres.py`, `test_admin_postgres.py`, `test_subscriptions_postgres.py`): **8 passed, 0 failed** (verified seeded pagination zero duplicates, Fanpage/creative diversity, small-pool fallback, strict tenant data isolation, live Admin policy effect on page size, and exact real DB telemetry deltas).
  - Scoped Ruff: **0 errors**.
  - Scoped Mypy (18 source files): **Success: no issues found**.
  - Offline verification (`scripts/dev/verify_offline.sh --backend-only`): **86 OpenAPI paths**, **265 modules, 0 cycles, 0 boundary violations**, **483 tracked files scanned, 0 secret findings**.
- **Frontend & Admin Checks**:
  - `frontend`: `tsc --noEmit` PASS, `eslint . --max-warnings=0` PASS, `vitest run` **4 test files / 12 tests passed**, Docker `next build` PASS.
  - `admin`: `tsc --noEmit` PASS, `eslint . --max-warnings=0` PASS, `vitest run` **2 test files / 8 tests passed**, Docker `next build` PASS.
- **Live VPS Verification (`ads-search` Compose Stack)**:
  - All 6 containers healthy (`ads-search-backend`, `ads-search-frontend`, `ads-search-admin`, `ads-search-nginx`, `ads-search-collector`, `ads-search-tracker`).
  - Loopback HTTP checks: `customer_html=200`, `admin_html=200`, `discovery_unauth=401` (fail-closed auth verified).
  - Read-only verification on live Neon (`7` ads, `6` fanpages, `4` image ads, `3` video ads, `1` real Gateway request today):
    - `seed-A` cursor pagination across pages `4 + 3 = 7` unique ads (`has_more=False`, `upstream_attempted=False`), exact replay deterministic.
    - Small-pool fallback (`exclude_library_ids` containing all 7 IDs) returned all `7` ads rotated with `seed-B`.
