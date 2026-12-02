# Final Live Acceptance & ADS Media/Data Quality Fix Report

- **Date**: 2026-12-03 (UTC+7)
- **Status**: **LIVE ACCEPTED (Core Platform 18/19; TASK 04 Social-Video URLs remain IN PROGRESS; SePay remains DEFERRED)**
- **Alembic Head**: `e14a8f2c9b10` (`c72a1fb32644 → e14a8f2c9b10`, applied via Neon direct endpoint, `alembic check` clean, 0 data loss).
- **Containers**: `ads-search-backend`, `ads-search-frontend`, `ads-search-admin`, `ads-search-nginx`, `ads-search-collector`, `ads-search-tracker` — 6/6 healthy.

## 1. Root Causes Resolved

### 1.1 Missing Images & Videos (`"Không có media công khai"`)
- **Root cause**: ToolzerHub Gateway responses contained real signed Meta CDN URLs (`scontent.*.fbcdn.net`, `video.*.fbcdn.net` with `oe=` / `oh=` / `_nc_*` signatures), but:
  1. `COLLECTOR_SOURCE_POLICIES_JSON` lacked `allow_creative_urls` and `allow_cdn_media_urls`, so Collector classified them as `temporary` with `media_url=None`.
  2. `Creative` SQLAlchemy check constraints & column length (`String(2048)`) only permitted `media_url_kind='public'` to store non-null URLs (`public_url_for_storage` stripped query strings, breaking signed `fbcdn.net` URLs with HTTP `403`).
  3. `local.py`, `sources.py`, and `get_media_download_service` (`cdn_grants=None`) only exposed `public` URLs and rejected subdomain suffix matches (`*.fbcdn.net`).
- **Fix**:
  - Added signed CDN URL validation (`cdn_media_url_for_storage`, `is_approved_cdn_media_url`, `APPROVED_CDN_MEDIA_HOST_SUFFIXES` covering `fbcdn.net`, `cdninstagram.com`, `fbsbx.com`, `tiktokcdn.com`, rejecting embedded credentials/tokens while preserving Meta signature query parameters).
  - Expanded `Creative` model (`media_url` & `thumbnail_url` `String(4096)`, check constraints allowing `'cdn_signed'`) via lossless Alembic migration `e14a8f2c9b10`.
  - Added `allow_cdn_media_urls` gate on `SourceStoragePolicy`, exposed `'cdn_signed'` in `local.py` & `sources.py`, and wired `_build_cdn_grants` + `_host_matches_grant` suffix checks in `AdMediaDownloadService`.
  - Enabled `allow_creative_urls=true` & `allow_cdn_media_urls=true` for `toolzerhub` in runtime `.env` and backfilled from the saved Gateway response via Mode A ingestion (`0` extra Gateway requests, `0` deletions).
  - Updated `AdCard.tsx` & `ads/[libraryId]/page.tsx` with `referrerPolicy="no-referrer"`, aspect-ratio media frame, manual video playback, and `onError` state distinguishing *"Nguồn không cung cấp media"* vs *"URL CDN đã hết hạn hoặc trình duyệt không tải được trực tiếp"*.

### 1.2 Library Banner Crash (`"Không thể tải dữ liệu thư viện quảng cáo."`)
- **Root cause**: `LibraryResponse` returns `last_observed_at` at the top level, whereas `SearchWorkspace.tsx` dereferenced `lib.search_response.last_observed_at`, throwing a `TypeError` after `setItems(lib.items)`.
- **Fix**: Updated `LibraryResponse` TypeScript contract & `SearchWorkspace.tsx` to read `lib.last_observed_at ?? lib.search_response?.last_observed_at ?? null`, and cleared stale `items` cleanly on failed fetches (`!append`).

### 1.3 Search History Record & Rerun Fixes
- **Root cause**: `SearchWorkspace.tsx` sent `status: "succeeded"` (invalid for `HistoryExecutionStatus`) without `replay_query`, and `history/page.tsx` expected `res.local_search` instead of backend `HistoryRerunResult.response`.
- **Fix**: Updated `SearchWorkspace.tsx` to send `status: "completed" | "empty"` + `replay_query`, updated `SearchHistoryService.rerun_entry` to fall back cleanly from persisted `keyword`/`country`/`mode`, and fixed `frontend/src/lib/api.ts` + `frontend/src/app/history/page.tsx`.

### 1.4 Local-First Clarity, On-Demand Enrichment & Analytics Engine Activation
- Removed internal English disclaimers on customer surfaces; separated **Kho Neon** (local repository browse) from **Neon + Gateway** (`POST /api/v1/search/ads` on explicit submit).
- Added bounded single-ad enrichment (`POST /api/v1/search/ads/detail/enrich` -> `CustomerSearchService.enrich_ad_detail` + **"Làm mới từ Gateway"** button on ADS Detail), enforcing quota & daily gateway limits without looping ads.
- Wired `get_active_benchmark_registry` into Local Search, Detail, Favorites, and Media Download dependencies, added `TrackingRefreshService` duplicate detection (`DuplicateDetectionService` before `AdScoringService`) and `reason_codes` explanations in `local.py` & `frontend/src/lib/format.ts` (`translateMissingReasons`).

## 2. Live Verification Outcomes (12-Item Acceptance)

| Item | Area | Observed Result |
|---|---|---|
| 1 | Live URLs, Isolation & CORS | Customer Tunnel HTML/API (`/`, `/campaigns`, `/ads/1208211644785948`, `/api/v1/health`, `/api/v1/ready`) HTTP `200`; Admin Tunnel redirects unauthenticated requests HTTP `302` to Cloudflare Access email OTP; local `:8080` blocks `/api/v1/admin/*` (`403`); `:8081` blocks `/api/v1/auth/register` (`403`); exact-origin CORS `200`, untrusted origin `400`. |
| 2 | Auth & RBAC | Register `201`, duplicate `409`, wrong password `401`, login `200`, refresh rotation `200`, Admin login `200`, customer blocked from admin API `403`, rate limiting verified (`AUTH_RATE_LIMIT_EXCEEDED`). |
| 3 | Manual Plan/Quota (No SePay) | `payment-status` returns `{"enabled": false, "status": "DEFERRED"}`; `/checkout` `503`; Admin manually assigned `acceptance` plan (`200`) with audit trail. |
| 4 | Keyword Search (Local & Local-First) | Vietnamese accented/unaccented, exact phrase (`CƠM NƯỚNG CHÁY CẠNH` -> `2`), `facebook` (`4`), `instagram` (`3`), `/discovery/library` (`7` items, `data_source="local"`, `last_observed_at` populated), `/search/ads` local-first `200` (`returned=4`). |
| 5 | Image, Video Upload & Reels URL | Live `POST /api/v1/search/image` HTTP `200` on real ad product image + `409 DUPLICATE_IDEMPOTENCY_KEY` replay rejection; `POST /api/v1/search/video` HTTP `200` on real 1.2s MP4 clip via FFmpeg + Vision (`local_items=3`); `POST /api/v1/search/url` fail-closed `503 VIDEO_URL_DISABLED` without deducting `video_recognition` quota (`1/1` unchanged). |
| 6 | ADS Detail, Media Preview & Direct CDN | All **7** ads return `media_len > 0` (`369` `cdn_signed` creatives, `4` video thumbnails total). Live `HEAD` on returned Meta CDN `video/mp4`, thumbnail, and `image/jpeg` URLs returned HTTP `200`. `POST /media/ads/inspect`, `/media/ads/resolve` (`DIRECT_CDN_DOWNLOAD`, `vps_proxy_used=false`), and `/complete` returned `200`. Enrich endpoint returned `200` cleanly respecting daily Gateway budget. |
| 7 | Related ADS, Fanpage & Duplicate Detection | `creative_groups = 1` persisted in Neon; ads `1208211644785948` and `1610076083670311` report `duplicate_count=1`; `/analytics/related` (`2` items) and `/analytics/fanpages/analyze` (`total_observed_ads=2`, `creative_group_count=1`) returned `200`. |
| 8 | Campaign Budget Planner V2 | With temporary QA benchmarks: Goal `200` conversations -> `total=1,500,000 VND`, `daily=150,000 VND`, Conservative `4,500,000`, Optimistic `640,000`; Budget `1,500,000 VND` -> `impressions=50,000`, `reach=25,000`, `clicks=750`, `conversations=200`, `cpc=2,000`. Unconfigured US scope returned `INSUFFICIENT_DATA` (`missing=['cpm','frequency','cvr','ctr']`). Calibration (`5` days) computed `cpm=25000`, `freq=2.0`, `cvr=0.005` with early-window warning and blocked daily reach summation (`daily_reach_cannot_be_summed`). |
| 9 | Admin Benchmarks V2 & Cleanup | Created 4 verified VN benchmarks (`201`), patched CPM (`200`), then revoked all `4/4` QA benchmarks (`active_benchmarks = 0` after test) with full `admin_audit_logs`. |
| 10 | History, Favorites & Draft Reproducibility | `/history` create `201`, list `200`, `/rerun` `200` (`items=4`, `ai_requests_made=0`); Favorites hydrated `media_len=1`; Campaign Draft reproduced `conv=200` after all 4 benchmarks were revoked; QA draft/history/favorite cleaned up. |
| 11 | Real Collector & Tracker Execution | Enqueued explicit `sync_fanpage` job (`127053964555640`): `ads-search-collector` transitioned `.pending → .running → .done` (`status="succeeded"`, `processed=1`, `updated=1`, `gateway_requests=1`). `ads-search-tracker` processed `7` ads, created `1` duplicate group, updated scores (`status="completed"`), and then converged cleanly to `idle`. |
| 12 | Quotas & RBAC | Free tier denied `403` on advanced filters, competitor analytics, and campaign builder; Acceptance tier quota counters tracked accurately without leaking quota on disabled `search/url`. |

## 3. Remaining Known Product Limitations

1. **ToolzerHub Source Fields & Estimation Gaps**: Live ToolzerHub responses (`search` and `page`) do not supply `impressions`, `clicks`, or `landing_url`, and Gateway `/api/v1/ads/details` returns upstream `502 NORMALIZATION_FAILED`. Accordingly, Spend/Reach/Cost metrics display `Chưa có dữ liệu` with explicit reason metadata (`missing_impressions_evidence`, `missing_verified_cpm_benchmark`) and are never fabricated.
2. **Multi-Day Snapshot Window for Burst & Scaling**: Newly ingested ads lack multi-day baseline history and therefore legitimately report `INSUFFICIENT_DATA` with `insufficient_current_window_coverage` / `insufficient_baseline_window_coverage` until additional scheduled observations accumulate.
3. **Meta CDN Signed URL Expiration**: Stored `cdn_signed` URLs embed upstream Meta expiry timestamps (`oe=`); when upstream signatures expire, the UI and Media Downloader report expiration accurately until refreshed via Gateway.
4. **Deferred / Out-of-Scope Modules**: Social-video URL adapters (`TASK 04.3`, `VIDEO_URL_ENABLED=false`) remain disabled awaiting verified upstream source contracts; SePay checkout/webhook remains `DEFERRED`.

## 4. Scoped Verification Summary

- Backend Ruff (`ruff check`): `0` issues across all 22 modified Python/test files.
- Backend Mypy (`mypy`): `0` issues across 19 source files (+ `history.py`).
- Backend Targeted Pytest: `159 passed` (`database_foundation`, `collector_policy_and_prep`, `ad_media_download`, `customer_search`, `local_search_*`, `discovery_library_and_statistics`, `duplicate_detection`, `scoring_logic`, `workers`, `auth_and_api_v1`) + `6 passed` (`test_history_favorites.py`).
- Offline Integrity (`scripts/dev/verify_offline.sh --backend-only`): `create_app()` OK (`85` OpenAPI paths), Static AST DAG (`263` modules, `0` cycles, `0` boundary violations), secret scan (`481` tracked files, `0` findings).
- Frontend (`frontend/`): `tsc --noEmit`, `eslint --max-warnings=0`, `vitest run` (`10/10` passed across 3 files), and production Docker `next build` passed.
