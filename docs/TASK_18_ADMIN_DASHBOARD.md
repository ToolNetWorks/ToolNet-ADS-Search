# TASK 18 — Admin Dashboard, Benchmark Database & Governance Report

- **Date**: 2026-12-02 (UTC+7)
- **Status**: **DONE — Neon schema verified** (Backend + Neon migration `c72a1fb32644` + Independent `admin/` Next.js Console)
- **Alembic Head**: `c72a1fb32644` (`down_revision = 661b47270aac`)
- **Live Flags**: All strictly `False` (`ADS_LIVE_REQUESTS_ENABLED`, `VISION_LIVE_REQUESTS_ENABLED`, `COLLECTOR_LIVE_REQUESTS_ENABLED`, `VIDEO_SOURCE_LIVE_REQUESTS_ENABLED`, `ADS_RETENTION_CLEANUP_ENABLED`)

## 1. Scope Implemented

### 1.1 Backend Governance & Persistence (`backend/`)
- **ORM Models** ([admin.py](file:///root/ToolNet-ADS-Search/backend/app/models/admin.py)):
  - `BenchmarkRecordRow` (`benchmark_records`): authoritative database-backed benchmark storage reusing the TASK 11.1 `MetricBenchmark` contract (`kind`, `geographic_scope`, `platform`, `media_type`, `currency`, `industry`, `ad_objective`, `rate_unit`, `lower_bound`, `upper_bound`, `base_value`, `valid_from`, `valid_until`, `source_reference`, `methodology`, `benchmark_version`, `configuration_version`, `verified`, `is_revoked`, `revoked_at`, `revoked_reason`).
  - `AdminPolicyConfigRow` (`admin_policy_configs`): persistent collector/freshness/retention configuration (`freshness_threshold_seconds`, `collector_batch_size`, `collector_max_pages_per_job`, `collector_max_concurrent_jobs`, `history_retention_days`, `retention_batch_size`, `allow_live_refresh_for_paid_tiers`, `effective_from`, `notes`).
  - `AdminAuditLogRow` (`admin_audit_logs`): immutable audit log recording `actor_user_id`, `actor_email`, `action`, `target_type`, `target_id`, sanitized `before_state`, `after_state`, and `effective_at`.
- **Alembic Migration** ([c72a1fb32644_add_admin_benchmarks_policy_config_and_.py](file:///root/ToolNet-ADS-Search/migrations/versions/c72a1fb32644_add_admin_benchmarks_policy_config_and_.py)):
  - Cleanly upgrades `661b47270aac → c72a1fb32644` and downgrades back to `661b47270aac`.
- **Repositories** ([admin.py](file:///root/ToolNet-ADS-Search/backend/app/repositories/admin.py)):
  - `AdminBenchmarkRepository`: CRUD + `list_active_verified()` + `invalidate_dependent_results()` marking existing `AdvertisementMetricEstimate` and `AdvertisementAnalytics` rows `is_valid=False` with `invalidated_at` and `invalidation_reason` whenever a benchmark changes or is revoked.
  - `AdminPolicyRepository`, `AdminAuditRepository`, `AdminOperationsRepository`: strictly separate customer daily usage counters from real upstream gateway requests (`upstream_requests_today`) and AI vision requests (`ai_requests_today`), and aggregate masked payments, masked webhook events, and collector jobs without exposing secrets.
- **Services** ([services/admin/](file:///root/ToolNet-ADS-Search/backend/app/services/admin/service.py)):
  - `AdminService` enforces fail-closed `actor.role == "admin"` checks on every method and records before/after sanitized audit entries for every mutation.
  - `load_active_benchmark_registry()` dynamically populates the TASK 11.1 `BenchmarkRegistry` from verified, active, non-revoked database rows (empty on clean deployments; zero synthetic benchmarks).
  - Supports user status suspend/reactivate, dynamic subscription plan creation/updates, manual tenant plan assignment, benchmark CRUD + revocation with automatic dependent estimate/analytics invalidation, collector/retention policy configuration, dry-run/gated retention execution, and TASK 04.4 `MediaDownloadUsageStats` separating `authorized_requests_granted` vs `reported_client_completions` vs `rejected_before_authorization`.
- **HTTP Router** ([routers/admin.py](file:///root/ToolNet-ADS-Search/backend/app/api/v1/routers/admin.py)):
  - Mounted under `/api/v1/admin` (`79` total OpenAPI paths across the API shell).

### 1.2 Independent Admin Console (`admin/`)
- Independent Next.js 15 App Router + TypeScript + Tailwind CSS v4 + `lucide-react` client running on port `3001` (zero DB imports, zero backend secrets, monochrome SaaS styling, desktop + mobile responsive).
- Routes built and verified (`11/11` build entries):
  - `/` — Operational Overview & Quota Separation (`AdminOverviewPanel`): customer daily operations vs real upstream/AI counts, TASK 04.4 media download grants vs client completions vs pre-auth rejections, and recent collector jobs.
  - `/login` — Fail-closed Admin login rejecting non-admin roles before storing tokens.
  - `/users` — User/tenant search, suspend/reactivate with audit reason, and manual plan assignment.
  - `/plans` — Dynamic subscription plan creation/editing (zero hardcoded pricing/limits).
  - `/benchmarks` — Benchmark CRUD & revocation displaying invalidated estimate/analytics counts.
  - `/policies` — Collector/freshness/retention configuration form + Dry-Run & Gated Retention Cleanup runner.
  - `/payments` — Payment ledger & masked SePay webhook event viewer.
  - `/audit` — Immutable Admin Audit Log viewer with sanitized before/after JSON snapshots.

### 1.3 Customer Dashboard Ad Detail Alignment (`frontend/`)
- Refined [ads/[libraryId]/page.tsx](file:///root/ToolNet-ADS-Search/frontend/src/app/ads/%5BlibraryId%5D/page.tsx) and [AppShell.tsx](file:///root/ToolNet-ADS-Search/frontend/src/components/layout/AppShell.tsx) to match the two-column Meta Business Suite-inspired Bento reference (left: Creative player + thumbnail strip + Technical Metadata card; right: Fanpage/copy/CTA + KPI Bento tiles + collapsible 15-metric breakdown + Snapshot trend chart + Related ADS horizontal strip; sidebar compact quota usage bar), keeping strict monochrome palette, Lucide icons, and `"Chưa đủ dữ liệu"` for missing values.

## 2. Verification Results

- **Local PostgreSQL 17 Migration Roundtrip**: `alembic upgrade head → check → downgrade 661b47270aac → upgrade head → check` passed cleanly at `c72a1fb32644 (head)`.
- **Neon Production-Dedicated Database (`toolnet-ads-search`)**:
  - Upgraded via direct endpoint `661b47270aac → c72a1fb32644 (head)`.
  - `alembic check`: `No new upgrade operations detected.`
  - Pooled `SET TRANSACTION READ ONLY` verification: **`40/40` ORM tables verified with `0` rows**, active benchmark registry length `0`, all live flags `False`.
- **Backend Quality & Tests**:
  - `.venv/bin/ruff check backend tests migrations`: passed cleanly.
  - Scoped `.venv/bin/mypy --follow-imports=silent` (11 files): `0` errors.
  - Offline OpenAPI check: `79` paths, zero I/O at `create_app()`.
  - Local PG17 targeted integration suite (`test_application_startup.py`, `test_auth_and_api_v1.py`, `test_database_foundation_postgres.py`, `test_admin_postgres.py`): **`24 passed`** (`10.36s`), verifying RBAC fail-closed (`403` for customers), benchmark CRUD + invalidation of dependent `AdvertisementMetricEstimate` & `AdvertisementAnalytics`, policy persistence, dry-run retention, masked payment/webhook views, quota separation, and audit logs.
- **Admin Console (`admin/`)**:
  - `npm run typecheck` (`tsc --noEmit`): passed (`0` errors).
  - `npm run lint` (`eslint . --max-warnings=0`): passed (`0` warnings/errors).
  - `npm run test` (`vitest run`): **`2 passed (2)`** (fail-closed non-admin screen + customer usage / upstream-AI / media download grant-vs-completion separation).
  - `npm run build` (`next build`): passed (`11/11` pages compiled).
- **Customer Dashboard Refinement (`frontend/`)**:
  - `npm run typecheck` (`tsc --noEmit`): passed (`0` errors).
  - `npm run lint` (`eslint . --max-warnings=0`): passed (`0` warnings/errors).
  - `npm run test` (`vitest run`): **`2 passed (2)`**.
  - `npm run build` (`next build`): passed (`12/12` routes compiled).

## 3. Remaining Boundaries / Next Step
- No synthetic benchmark rows or seed users were inserted into Neon; Neon remains cleanly empty at schema `c72a1fb32644`.
- Live upstream/AI requests and live deployment remain disabled.
- **Next**: **TASK 19** — Offline Production Readiness (Security headers & CORS middleware, Docker multi-stage templates, GitHub Actions CI workflow, offline verification/Neon read-only scripts, and final full verification suite).
