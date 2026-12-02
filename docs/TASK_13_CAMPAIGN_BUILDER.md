# TASK 13 — Campaign Builder & Budget Planner

Updated: 2026-12-02 (UTC+7)

Status: **DONE OFFLINE** (reuses existing Alembic schema `9e61a1f84c20`; no new database migration required before TASK 15 `users`/`tenants`). **TASK 14 NEXT; TASK 04 remains IN PROGRESS; progress 12/19.**

## 1. Architecture & Implemented Modules

Implemented strictly within the modular monolith boundaries (`Services → Repositories → DB`; zero Gateway/AI/Meta Marketing API calls, zero auto-launch, zero frontend code):

- **Shared ownership & persistence contracts (`backend/app/schemas/campaign.py`)**:
  - `CampaignOwnerContext`, `CampaignEntitlementSpec`, `CampaignDraftSourceRef`, `CampaignDraftRecord`, `CampaignDraftRepositoryProtocol`.
  - Enforces explicit `(tenant_id, user_id)` ownership and server-side entitlement flags without creating temporary accounts or public unowned CRUD.
- **Repository layer (`backend/app/repositories/campaign.py`, exported in `backend/app/repositories/__init__.py`)**:
  - `CampaignSourceRepository`: read-only, `SourcePolicyRegistry`-enforced PostgreSQL queries over existing tables (`advertisements`, `advertisement_sources`, `creatives`, `domains`, `fanpages`, `creative_groups`, `advertisement_product_evidence`, `advertisement_analytics`, `advertisement_metric_evidence`) and `check_authorized_ad_statuses` / `check_winning_product_authorized` for live revocation rechecks.
  - `InMemoryCampaignDraftStore`: instance-scoped offline implementation of `CampaignDraftRepositoryProtocol` preserving `(tenant_id, owner_user_id, expected_version)` invariants until TASK 15 introduces `users` and `tenants` tables for a `campaign_drafts` table with foreign keys.
- **Campaign domain package (`backend/app/services/campaign/`)**:
  - `exceptions.py`: typed `ToolNetError` subclasses (`InvalidCampaignPlanError`, `CampaignBudgetError`, `BudgetAllocationExceededError`, `CampaignSourceUnauthorizedError`, `CampaignSourceNotFoundError`, `CampaignDraftNotFoundError`, `CampaignDraftAccessDeniedError`, `CampaignDraftConflictError`).
  - `schemas.py`: versioned contracts (`campaign-planner-v1.0`, `campaign-template-v1.0`, `campaign-draft-v1.0`), `BudgetPlanRequest`, `BudgetPlanResult`, `ManualSimulationAssumptions`, `TargetAudienceSelection`, `CustomerProductInput`, `CustomerEditableCopy`, `CampaignPlan`, `CampaignTemplatePlan`, `CampaignDraft`, `CampaignDraftUpdate`, `CampaignExportResult`.
  - `planner.py`: pure Decimal Budget Planner (`calculate_budget_plan`) reusing TASK 11.1 `estimate_intelligence`, `project_budget`, `BenchmarkRegistry`, and `arithmetic` (`available`, `combine`, `unavailable`).
  - `templates.py`: deterministic, zero-AI template builder (`build_campaign_template`) for `"reach"`, `"traffic"`, and `"messages"` objectives.
  - `sources.py`: `SourcePolicyRegistry` enforcement across all entry points plus `redact_plan_if_revoked`.
  - `export.py`: structured JSON (`export_campaign_json`) and formula-injection-safe UTF-8 CSV (`export_campaign_csv`).
  - `service.py`: `CampaignBuilderService` and `CampaignDraftService`.
  - `__init__.py`: 47 explicit public exports.

## 2. Campaign Builder, Budget Planner & Template Guarantees

- **5 Builder Entry Points**:
  - Found advertisement (`build_from_ad`, `build_from_advertisement_id` by UUID or `(platform, library_id)` — integrates directly with ADS Detail / `LocalSearchService` without Gateway calls).
  - Similar creative group (`build_from_creative_group`, `build_from_creative_group_id`).
  - Winning Product (`build_from_winning_product`, `build_from_winning_product_key` — integrates directly with TASK 12 `WinningProductService`).
  - Competitor Fanpage or Domain (`build_from_fanpage`, `build_from_fanpage_lookup`, `build_from_domain`, `build_from_domain_lookup`).
  - Customer-entered product information (`build_from_product_input`).
- **Budget Planner (Modes A & B)**:
  - Mode A (`results_to_budget`) and Mode B (`budget_to_results`) across `reach`, `impressions`, `clicks`, and `conversations` with conservative Low / Base / High Decimal scenarios.
  - Reuses TASK 11.1's 15-metric `AdAnalytics` contract and `project_budget` directly when compatible source evidence exists.
  - Computes total simulated budget, average daily budget (`daily_budget_disclaimer`: never guaranteed as Meta's exact daily charge), CPM, Cost per Reach, Cost per 1,000 Reach, CPC, Cost per Conversation, and expected results.
  - Distinguishes `VERIFIED_EVIDENCE`, `VERIFIED_BENCHMARK`, `USER_ASSUMPTION`, and `UNAVAILABLE`; manual `USER_ASSUMPTION` inputs never mutate or persist into `BenchmarkRegistry`.
  - Rejects non-positive values, `frequency < 1`, invalid rates, currency mismatches, invalid periods, zero denominators, and Decimal precision overflows; prevents combining `eu_total_reach` (`region:EU`) with non-EU benchmarks (e.g., `country:VN`).
- **Campaign Templates & Allocations**:
  - Covers `reach`, `traffic`, and `messages` with campaign structure, ad group templates, budget allocation (`ROUND_FLOOR` per scenario ensuring sum never exceeds user total budget or 100%), creative requirements, testing plan, and scaling plan.
  - Explicitly marked `is_suggested_plan=True`, `is_competitor_config=False`, `competitor_private_data_claimed=False`, `auto_launch_enabled=False`.
- **Source Policy & Revocation Redaction**:
  - Enforces `SourcePolicyRegistry` (storage rights, country allowlists, `allow_creative_urls`, retention expiry) on every DTO and DB query.
  - Revoked or expired advertisement copy, creative references, media URLs, winning-product profiles, and source evidence metrics are automatically redacted on draft read, duplicate, edit, and JSON/CSV export.

## 3. Handoff for TASK 15, TASK 16 & TASK 17

- **TASK 15 (User Management & Tenant Isolation)**:
  - Implement authenticated `CampaignOwnerContext(tenant_id, user_id, role, entitlements)` resolution from user sessions/JWT.
  - Add PostgreSQL `campaign_drafts` table with foreign keys to `tenants(id)` and `users(id)`, row/query scoping on `(tenant_id, owner_user_id)`, optimistic concurrency (`version`), and a SQLAlchemy implementation of `CampaignDraftRepositoryProtocol` replacing `InMemoryCampaignDraftStore`.
- **TASK 16 (Subscription & Entitlements)**:
  - Populate `CampaignEntitlementSpec` (`can_use_campaign_builder`, `can_export_campaign_plan`, `can_use_competitor_references`, `max_saved_drafts`) from subscription plan configuration and enforce server-side usage limits per tenant/user without relying on frontend checks.
- **TASK 17 (Customer Dashboard)**:
  - Wire Campaign Builder UI directly to `CampaignBuilderService`, `CampaignDraftService`, and `CampaignExportResult` JSON/CSV contracts from ADS Detail, Creative Groups, Winning Products, Fanpage/Domain Analyzers, and custom product forms.

## 4. Verification Summary (Local PostgreSQL 17.12, Offline)

All checks ran after the final code/test edit with outside sockets blocked in tests:

- **Ruff** (`.venv/bin/ruff check backend tests migrations`): `All checks passed!`
- **Mypy** (`.venv/bin/mypy --follow-imports=silent` on 13 campaign source and test files): `Success: no issues found in 13 source files`
- **Offline import, `create_app()`, & AST boundary check**: `OFFLINE_IMPORT_AND_AST_OK modules=195 violations=0` (0 `/api/` product routes).
- **Exports & Static Dependency DAG**: `CAMPAIGN_EXPORTS_OK count=47`, `STATIC_DAG_OK modules=196 cycles=0` (excluding `TYPE_CHECKING`).
- **Alembic local check** (`APP_ENV=testing` against `toolnet_ads_search_test`): `9e61a1f84c20 (head)` — `No new upgrade operations detected.` Neon database was not modified.
- **Targeted TASK 11/11.1/12/13 tests**: `97 passed in 4.58s`.
- **Full Pytest Suite** (single run against local PG17): **`945 passed, 1 warning in 116.36s`** (`0 skipped`; preserves pre-existing `StarletteDeprecationWarning`).

## 5. Remaining Limits

- Draft persistence uses `InMemoryCampaignDraftStore` (instance-scoped contract) until TASK 15 adds `users`/`tenants` tables and DB-backed `campaign_drafts`.
- No HTTP API routes, customer UI, or live Meta/AI/ADS API integrations are enabled (`auto_launch_enabled=False`, `BenchmarkRegistry` empty by default).
- Modelled budget plans and template allocations are planning simulations, not calibrated live market forecasts or competitor configurations.
