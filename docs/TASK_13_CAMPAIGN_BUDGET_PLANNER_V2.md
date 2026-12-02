# TASK 13 — Campaign Budget Planner V2 Upgrade Report

## 1. Scope Overview

Upgraded the existing Campaign Builder & Budget Planner (`campaign-planner-v2.0`) end-to-end across Backend (`backend/`), Customer Dashboard (`frontend/`), and Admin Dashboard (`admin/`), reusing the existing modular monolith (`services/campaign/`, `services/analytics/estimation/`, `services/admin/`) and existing PostgreSQL/Neon schema (`campaign_drafts`, `benchmark_records`, `admin_audit_logs` at revision `c72a1fb32644` — zero duplicate tables and zero schema migrations).

## 2. Architecture & Deterministic Calculation Engine

- **Two Planning Modes** (`backend/app/services/campaign/schemas.py`, `engine_v2.py`, `planner.py`):
  - **Goal-Based Planning (`results_to_budget`)**: Computes required Total Budget (`B`) and Daily Budget (`B / Days`) from explicit positive `target_results` (`impressions`, `reach`, `clicks`, or `conversations`) and positive integer `campaign_duration_days`:
    - Impressions: `B = I × CPM / 1000`
    - Reach: `B = R × F × CPM / 1000`
    - Clicks: `B = C / CTR × CPM / 1000`
    - Conversations: `B = N / CVR × F × CPM / 1000`
  - **Budget-Based Planning (`budget_to_results`)**: Accepts either `total_budget` OR `daily_budget` (`B = Daily Budget × Days`) alongside country, industry, publisher platform, campaign objective, and campaign days:
    - `Impressions = B / CPM × 1000`
    - `Reach = Impressions / Frequency`
    - `Clicks = Impressions × CTR`
    - `Conversations = Reach × CVR`
    - `CPC = B / Clicks`, `Cost Per Conversation = B / Conversations`, `Cost Per Reach = B / Reach`, `Cost Per 1,000 Reach = B / Reach × 1000`, `Daily Budget = B / Days`.
- **Standardized Metric Definitions**:
  - `CVR` is strictly defined on **Reach** (`CVR = Conversations / Reach`, never `Conversations / Clicks`), explicitly documented in schemas (`cvr_definition`), calculation methodology, API responses, and UI labels.
  - `CTR` and `CVR` are stored and processed internally as decimals (`1.5% = 0.015`).
- **Python `Decimal` Engine & Final-Only Currency Rounding** (`backend/app/services/campaign/currency.py`, `engine_v2.py`):
  - Uses `Decimal` (`prec = 60`), rejecting `bool`, Python `float`, `NaN`, and `Infinity`.
  - Validates `CPM > 0`, `Frequency >= 1`, `0 < CTR <= 1`, `0 < CVR <= 1`, `Target > 0`, `Budget > 0`, positive integer `Days`, and guards division by zero cleanly.
  - Performs zero intermediate rounding; rounds monetary values by currency (`VND`/`JPY`/`KRW` → 0 decimals; 3-decimal ISO currencies → 3 decimals; `USD`/`EUR`/etc. → 2 decimals) and counts to integers strictly at final output.
  - Legacy `campaign-planner-v1.0` replay path remains available when explicitly stored in historical plans.
  - Missing required benchmarks return `INSUFFICIENT_DATA` (or `PARTIAL` when primary path is complete while optional funnel inputs are missing) with explicit `missing_fields` and zero fabricated defaults or `null -> 0` coercions.

## 3. Three-Scenario Projections & Benchmark Intelligence

- **Three Explicit Scenarios** (`CampaignScenarioBreakdown` in `schemas.py` / `engine_v2.py`):
  - **Conservative**: high CPM, high Frequency, low CTR, low CVR.
  - **Base**: central benchmark / reference outcome.
  - **Optimistic**: low CPM, low Frequency, high CTR, high CVR.
  - Computes strictly from sourced or user/Admin-configured intervals (never ±20%/±30% arbitrary heuristics).
- **Benchmark Intelligence & Registry Wiring** (`backend/app/api/v1/deps.py`, `services/admin/`, `services/analytics/estimation/`):
  - Wired `get_active_benchmark_registry()` (`load_active_benchmark_registry()`) into `get_campaign_builder_service` so live API calculations resolve verified active DB benchmarks while preserving offline dependency overrides.
  - Extended `MetricBenchmark`, `BenchmarkCreateRequest`, `BenchmarkUpdateRequest`, and `BenchmarkSummary` via `backend/app/services/admin/benchmark_meta.py` to persist `publisher_platform`, `data_source_type` (`OBSERVED`, `USER_PROVIDED`, `ADMIN_CONFIGURED`, `ESTIMATED`, `UNAVAILABLE`), `sample_size`, `confidence_level`, `observation_period_start`, `observation_period_end`, `formula_version`, and directional `conservative_value` / `optimistic_value` without altering Neon DB DDL.
  - Enforces EU reach scope separation (`region:EU` never mixed with non-EU country budgets) and adds specificity resolution across industry/objective/media/publisher placement while rejecting ambiguous duplicates.

## 4. Weighted Calibration & Draft Snapshot Reproducibility

- **Owned Campaign Weighted Calibration** (`backend/app/services/campaign/calibration.py`, `POST /api/v1/campaigns/benchmarks/calibrate`):
  - Computes spend/impression-weighted benchmarks (`CPM = ΣSpend / ΣImpressions × 1000`, `CTR = ΣClicks / ΣImpressions`, `CPC = ΣSpend / ΣClicks`, `Cost Per Conversation = ΣSpend / ΣConversations`).
  - Computes `Frequency` and `CVR` exclusively from valid deduplicated Reach (`reported_unique_reach` or single campaign aggregate row) and explicitly blocks summing daily or multi-campaign Reach values (`daily_reach_cannot_be_summed`, `multi_campaign_reach_cannot_be_summed`).
  - Supports 3–7 day early-campaign calibration with `early_calibration_window` flagging and explicit short-sample warnings.
- **Draft Snapshot Reproducibility** (`campaign_drafts` + `POST /api/v1/campaigns/drafts/{draft_id}/reproduce`):
  - Saves complete input payload, `budget_input_type`, `daily_budget_input`, `benchmark_snapshot`, `benchmark_version`, `formula_version`, `currency`, `tenant_id`, `owner_user_id`, `created_at`, `updated_at`, and `scenario_breakdown` inside existing `campaign_drafts` JSONB.
  - `reproduce_draft` recomputes results strictly from the stored `benchmark_snapshot` and saved inputs so historical plans remain reproducible even if live Admin benchmarks later change.

## 5. Customer Dashboard, ADS Detail & Admin UI

- **ADS Detail Integration** (`frontend/src/app/ads/[libraryId]/page.tsx`, `backend/app/services/campaign/sources.py`):
  - Upgraded primary CTA to **Lập kế hoạch chiến dịch tương tự**, transferring public ad context, detected category/industry, country, publisher platforms, creative format, copy/landing page info, and active Registry suggestions (`POST /api/v1/campaigns/benchmarks/suggest`) without copying private/missing competitor metrics.
- **Customer Planner V2** (`frontend/src/components/campaigns/{PlannerWorkspace,PlannerCharts,CalibrationModal}.tsx`, `frontend/src/lib/plannerMath.ts`):
  - Meta Business Suite-styled UI (`#0866FF` primary, `#F5F7FA` canvas, white cards, SVG comparison bar & funnel charts).
  - Instant zero-latency deterministic updates via `BigInt` fixed-point math (`plannerMath.ts`) without AI or ADS Gateway calls on input changes.
  - Integrated Registry lookup, weighted calibration drawer, Benchmark Intelligence table, and persisted draft management (save, load, snapshot reproduction, duplicate, JSON/CSV export, delete).
- **Admin Benchmark V2 Console** (`admin/src/app/benchmarks/page.tsx`):
  - Full Create, Edit (`PATCH /admin/benchmarks/{id}`), Filter (country, industry, objective, metric kind), Disable/Revoke, Conservative/Base/Optimistic configuration, observation period, sample size, confidence level, formula version tracking, expired-benchmark alert/revocation, and benchmark audit log view.

## 6. Verification Summary (Scoped — Modified Modules Only)

- **Backend Scoped Unit Tests**: `tests/unit/test_campaign_builder_and_planner.py`, `tests/unit/test_estimation_logic.py`, `tests/unit/test_auth_and_api_v1.py`, `tests/unit/test_application_startup.py` → **82 passed, 0 failed** (including exact `200 conversations` / `1,500,000 VND` / `10 days` forward & reverse daily/total acceptance checks, weighted calibration, snapshot reproducibility, and route tests).
- **Backend Isolated PostgreSQL 17 Integration Tests**: `tests/integration/test_campaign_builder_postgres.py`, `tests/integration/test_admin_postgres.py`, `tests/integration/test_estimation_postgres.py` on clean ephemeral PG17 schema → **22 passed, 0 failed**.
- **Static Checks & Offline Verification**:
  - `ruff check` on all touched modules & tests → **0 errors**.
  - `mypy --follow-imports=silent` on 31 touched source files → **0 errors**.
  - `scripts/dev/verify_offline.sh`: `create_app()` (**84 OpenAPI paths**), Static AST DAG (**263 modules, 0 cycles, 0 boundary violations**), Secret scan (**471 files, 0 findings**), Frontend (`tsc`, `eslint`, Vitest **9/9 across 3 files**, `next build` **11 routes**), Admin (`tsc`, `eslint`, Vitest **8/8 across 2 files**, `next build` **10 routes**) → **all passed cleanly**.
