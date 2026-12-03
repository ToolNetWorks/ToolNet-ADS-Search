# TASK 16 — Subscriptions, Usage Metering & SePay Payments

Status: **DONE — Neon schema verified** (offline & PostgreSQL 17 integration verified; Neon `toolnet-ads-search` migrated & smoke-checked read-only with 0 synthetic rows and live flags `false`).

## Scope & Architecture

- **Models** (`backend/app/models/subscription.py`, Alembic `661b47270aac`):
  - `subscription_plans` (`SubscriptionPlanRow`): configurable Free / Basic / Pro / Unlimited / private plan definitions (`tier_order`, `billing_cycle_days`, `price_amount`, `currency`, `is_active`, `is_public`, nullable daily limits for Unlimited fair-use, boolean feature flags for filters/analytics/campaign/history/favorites/downloads, `history_retention_days`, max limits, `max_media_declared_bytes`, `max_concurrent_media_requests`, `fair_use_rpm`, `effective_from`). No prices or limits are hardcoded in application logic.
  - `tenant_subscriptions` (`TenantSubscriptionRow`): active/expired/canceled/pending_payment tenant plan assignments with UTC starts/expires timestamps.
  - `usage_daily_counters` (`UsageDailyCounterRow`) and `usage_ledger_entries` (`UsageLedgerEntryRow`): UTC-day per-(tenant, user, operation) atomic counter and idempotent ledger tracking `search`, `image_recognition`, `video_recognition`, `upstream_refresh`, and `media_download`, separating customer quota from `upstream_requests_made` / `ai_requests_made`.
  - `media_download_ledger_events` (`MediaDownloadLedgerRow`): TASK 04.4 download audit and daily quota ledger explicitly separating `authorized_requests_granted` (`event_type="authorized"`), `reported_client_completions` (`client_completion_status="reported_by_client"`), and `pre_auth_rejected` events (not counted against customer daily quota).
  - `payment_transactions` (`PaymentTransactionRow`) and `payment_webhook_events` (`PaymentWebhookEventRow`): SePay checkout orders (`TN...`) and deduplicated inbound webhook log (`UNIQUE (provider, external_event_id)`).
- **Repositories** (`backend/app/repositories/subscriptions.py`):
  - `SubscriptionRepository`: configurable plan CRUD, `get_active_subscription`, `get_latest_effective_subscription` (prevents expired subscriptions from silently falling back open), expiration/cancellation transitions, and renewal extension.
  - `UsageMeteringRepository`: atomic `ON CONFLICT DO NOTHING` counter initialization + `WHERE used_count + units <= daily_limit` increment + idempotency key ledger check so duplicate retries do not double-charge.
  - `PaymentRepository`: order creation/lookup and atomic webhook deduplication.
  - `PostgresMediaDownloadLedger`: PostgreSQL implementation of `MediaDownloadLedgerProtocol` (`backend/app/schemas/media_download.py`, defining `MediaDownloadConcurrencyError` without service-layer imports in repositories).
- **Services** (`backend/app/services/subscriptions/`):
  - `SubscriptionService`: `list_plans`, `create_plan`, `update_plan`, `seed_plans` (caller-provided), `assign_plan`, `provision_default_free_subscription` (hooked into `AuthService` signup), `get_tenant_subscription`, fail-closed `resolve_entitlements`, `consume_customer_quota` (distinct `SearchQuotaExceededError`, `ImageRecognitionQuotaExceededError`, `VideoRecognitionQuotaExceededError`, `UpstreamRefreshQuotaExceededError`, `SubscriptionExpiredError`, and `UpstreamProviderQuotaExhaustedError`), and `get_usage_summary`.
  - `PaymentService`: `create_checkout_intent` (rejects free/inactive plans), `process_sepay_webhook` with fail-closed `SEPAY_WEBHOOK_SECRET` constant-time `hmac.compare_digest` verification, outbound transfer filter, order matching, shortfall `amount_mismatch` rejection, idempotent replay handling, and renewal expiry extension.
- **API v1 Wiring** (`backend/app/api/v1/routers/subscriptions.py`, `deps.py`, `routers/search.py`):
  - Routes: `GET /api/v1/subscriptions/plans`, `GET /api/v1/subscriptions/me`, `GET /api/v1/subscriptions/usage`, `POST /api/v1/subscriptions/checkout`, and `POST /api/v1/webhooks/sepay`.
  - Live DB-backed `get_actor_entitlements`, `AuthService(..., on_tenant_registered=...)`, `PostgresMediaDownloadLedger`, and idempotent `Idempotency-Key` search quota metering in `POST /api/v1/search/local` (`59` OpenAPI paths total).

## Verification Results

- **Local PG17 Alembic roundtrip**: `upgrade head` (`4f799bf2c318 -> 661b47270aac`), `alembic check` (`No new upgrade operations detected.`), `downgrade 4f799bf2c318`, `upgrade head`, `alembic check` — passed.
- **Static & offline checks**:
  - `.venv/bin/ruff check backend tests migrations`: **All checks passed**.
  - `.venv/bin/mypy --follow-imports=silent` on 14 TASK 16 source & test files: **Success: no issues found**.
  - Offline startup (`create_app()`): **`openapi_paths= 59`**, zero startup DB/network connections, reverse-order module import circularity test passed.
- **Unit & PostgreSQL 17 integration tests** (`tests/unit/test_subscriptions_and_payments.py`, `tests/integration/test_subscriptions_postgres.py`, plus auth/startup/media-download/persistence/foundation suites): **51 passed, 1 existing Starlette deprecation warning, 0 failed** in `12.10s`.
- **Neon verification** (`toolnet-ads-search` direct/pooled endpoints):
  - Pre-upgrade `alembic current`: `9e61a1f84c20`.
  - `.venv/bin/alembic upgrade head`: `9e61a1f84c20 -> 4f799bf2c318 -> 661b47270aac (head)`.
  - `.venv/bin/alembic check`: `No new upgrade operations detected.`
  - Read-only pooled smoke test (`SET TRANSACTION READ ONLY`): verified `neon_db= toolnet-ads-search`, `alembic_version= 661b47270aac`, all `37` ORM tables present with **0 rows across all tables**, `SubscriptionService.list_plans()` returned `()`, and all live flags (`ads_live`, `vision_live`, `collector_live`, `video_source_live`) remained `False`.

## FREE commercial search

The search allowance is configured in `subscription_plans.cycle_search_limit`. Migration `a81c6279de30` updates the existing FREE plan to 100 searches per 30-day period anchored to subscription start. The meter counts historical search units in the same period. A short database transaction serializes admission per customer and records a zero-unit reservation. A successful search settles one unit in the ledger and daily reporting counter. Failed searches release their slot and abandoned reservations expire. The calculation uses the same ledger for local, cached and fresh results.

Gateway keyword searches first probe the scope- and revision-specific cache. A miss never invokes a provider in cache-only mode. Normal collection stays subject to the Gateway daily request budget and native provider limits. FREE keyword submissions use the search allowance for both paths. Period and remaining-use information comes from the authenticated subscription API.
