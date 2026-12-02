# TASK 17 — Customer Dashboard & Unified Multi-Platform ADS Search

Status: **DONE OFFLINE** (Customer Next.js App Router UI + v0.3 Multi-Platform ADS Search backend completion & `/api/v1/search/*` routes verified; live API/AI/deployment flags remain `false`).

## Scope & Architecture

### 1. Unified Multi-Platform ADS Search Backend Completion
- `backend/app/schemas/ads.py`:
  - Exported canonical 6-platform vocabulary `META_PUBLISHER_PLATFORMS` (`facebook`, `instagram`, `whatsapp`, `messenger`, `threads`, `audience_network`), `MetaPublisherPlatform`, `MESSAGE_DESTINATION_APPS`, and `MessageDestinationApp`.
  - Added explicit optional `message_destination_app` field on `NormalizedAd` (never inferred from display `platforms` or excluded landing domains such as `wa.me`/`m.me`).
- `backend/app/models/_types.py`, `backend/app/services/collector/{provenance,deduplication}.py`, `backend/app/repositories/ad_search.py`, `backend/app/services/search/{local_schemas,local}.py`:
  - Persisted validated explicit `message_destination_app` in allowlisted `source_metadata` (reusing Neon revision `661b47270aac`, zero DDL drift) and exposed `advertisement_id` + `message_destination_app` on `LocalSearchAd`.
  - Enforced `META_PUBLISHER_PLATFORMS` allowlist on `LocalSearchFilters.publisher_platforms`.
- `backend/app/api/v1/deps.py`, `routers/media_downloads.py`, `routers/search.py`:
  - Extracted shared `load_authorized_stored_ad` helper (eliminating router duplication).
  - Exposed `/api/v1/search/platforms`, `/api/v1/search/ads/detail`, `/api/v1/search/image`, `/api/v1/search/video`, and `/api/v1/search/url` (`64` total OpenAPI paths) with quota precheck (`SubscriptionService.ensure_quota_available`) and fail-closed Vision/Video live flags.

### 2. Customer Dashboard (`frontend/`)
- Independent Next.js 15 App Router + TypeScript + Tailwind CSS v4 application (`lucide-react` icons only, black/white/gray SaaS design system, desktop sidebar + mobile responsive drawer, zero embedded secrets or fake demo data):
  - **Search & Discovery Hub (`/`)**: Keyword / Image upload / Video upload & Reels URL switcher, submit-only query execution, default `All platforms` multi-select filter for all 6 Meta platforms, collapsible Advanced Filters, 4 Discovery tabs (`Tất cả ADS`, `ADS mới lên`, `Sẵn sàng Scale`, `ADS bứt phá tuần`), sort + cursor pagination.
  - **ADS Card (`components/ads/AdCard.tsx`)**: single card per `(platform, library_id)`, 6-platform badges + distinct CTA destination badge, manual-only video playback (zero autoplay), `"Chưa đủ dữ liệu"` null fallbacks, and all mandatory TASK 04.4 / TASK 17 action buttons (`Tải video`, `Tải ảnh` / thumbnail via `DIRECT_CDN_DOWNLOAD` & `/media/ads/{id}/complete`, `Sao chép Library ID`, `Tìm quảng cáo tương tự`, `Phân tích quảng cáo`, `Lưu quảng cáo`).
  - **ADS Detail (`/ads/[libraryId]`)**: multi-creative selector, downloadable media, collapsible 15-metric `AdAnalytics` panel (Source vs Estimated vs Simulated Budget Low/Base/High), Growth History snapshot table, Related ADS switcher, Technical Metadata, and direct Campaign Builder CTA.
  - **Winning Products (`/winning-products`)**, **Domain & Fanpage Analyzer (`/competitors`)**, **Campaign Builder & Budget Planner (`/campaigns`)**, **Favorites & Collections (`/favorites`)**, **Search History (`/history`)**, and **Auth / Profile / Usage Quotas / SePay Checkout (`/login`, `/register`, `/account`)**.

## Verification Results

- **Backend**:
  - `.venv/bin/ruff check backend tests migrations`: **All checks passed**.
  - `.venv/bin/mypy --follow-imports=silent` on 12 changed source & test files: **Success: no issues found**.
  - `tests/integration/test_v03_multiplatform_and_task17_api.py` + auth/startup suites on local PG17: **10 passed, 1 warning in 8.65s** (verifying all 6 Meta platforms including `whatsapp`, zero double-counting on multi-platform ads, missing `[]` retention, explicit `message_destination_app` isolation, offline fail-closed `VISION_LIVE_REQUESTS_DISABLED` / `VIDEO_URL_DISABLED`, and mocked Image/Video pipeline routes).
  - `.venv/bin/alembic check` on Neon `toolnet-ads-search`: **No new upgrade operations detected.** (`661b47270aac`).
- **Frontend (`frontend/`)**:
  - `npm run typecheck` (`tsc --noEmit`): **0 errors**.
  - `npm run lint` (`eslint . --max-warnings=0`): **0 errors, 0 warnings**.
  - `npm run test` (`vitest run`): **2 passed** (`AdCardAndSearch.test.tsx`).
  - `npm run build` (`next build`): **Compiled & built cleanly (`12/12` routes)**.
