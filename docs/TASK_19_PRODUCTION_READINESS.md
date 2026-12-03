# TASK 19 — VPS Live Deployment, Security & Quick Tunnel Report

- **Date**: 2026-12-03 (UTC+7)
- **Status**: **DONE — VPS LIVE ACCEPTANCE DEPLOYED**; TASK 04 remains IN PROGRESS.
- **Alembic Head**: `c72a1fb32644`; dedicated Neon identity and all 40 ORM tables inspected read-only. No migration/reset was run. Production data is now present.
- **Runtime**: Gateway, collector and configured Vision enabled; social video URL sources, automatic source scans, destructive cleanup and SePay remain disabled.

## Customer dashboard 502 recovery — 2026-12-03

Both the public Customer homepage and its loopback nginx listener returned HTTP 502, while the tunnel remained active, the API returned 200 and nginx could reach the frontend directly at its current Docker address. Nginx error logs showed connection refusal at the frontend's previous container address. The frontend had been recreated after nginx started, leaving the statically resolved `proxy_pass http://frontend:3000` address stale.

A validated nginx reload immediately restored the public Customer homepage to HTTP 200. The mounted source configuration now gives both frontend and admin their own shared upstream zones with `resolve`, reusing Docker DNS at `127.0.0.11` and the existing 10-second validity setting, following the backend's existing dynamic upstream pattern. The candidate passed `nginx -t` in a disposable container using the running nginx image, and the mounted runtime configuration passed `nginx -t` before reload. No application image/container recreation or database operation was needed.

Post-change HTTP checks passed: public Customer homepage, `/login`, `/api/v1/health` and `/api/v1/ready` all **200**; local Admin homepage **200**; Customer access to the Admin API remains **403**. The existing public Customer URL was retained and is not recorded in Git. Container recreation was not deliberately triggered as a production test.

## CI recovery — 2026-12-03

GitHub Actions run `46997171963` for commit `4e148a5d7f4c2dc3e50bda81893e458b97ec20c8` failed at backend Ruff rule `I001` in `tests/integration/test_campaign_builder_postgres.py:551`. Customer Frontend and Admin Console jobs passed; backend steps after Ruff and the dependent image-build job were skipped.

Recovery changes:

- Format the campaign integration-test import without changing test behavior.
- Update the database foundation test's expected revision from superseded `c72a1fb32644` to existing head `f2a9c4e1b803`.
- Preserve exact Library ID/Page ID matches and normalized Fanpage-name token matches when applying local ad-copy relevance filtering. Existing campaign/local-search integration tests reproduce the regression; the metadata-search test now also asserts exact Page ID results.
- Bring Customer Search and Discovery Feed test doubles up to the current subscription contract: provide `resolve_entitlements` and the actor role, and assert entitlement lookup follows the existing quota gates. Production quota/auth behavior is unchanged.

Verification uses the failed commit plus these fixes in a detached temporary worktree, excluding the active checkout's pre-existing uncommitted auth changes. The first broad integration attempt against the existing local test database was contaminated by leftover benchmark rows; it is not clean CI acceptance evidence. That database was preserved, and verification switched to a new disposable, loopback-only PostgreSQL 17.12 container with an empty test database and all live flags disabled.

Confirmed checks: affected PostgreSQL tests **18 passed**; Ruff across backend/tests/migrations; workflow-scoped Mypy **52 source files** plus Mypy on the changed local search service; socket-blocked reverse imports of **265 modules**; offline startup with **86 OpenAPI paths**; AST DAG/boundary checks; tracked-file secret scan; fresh ephemeral `alembic upgrade head` and `alembic check` with no drift. Production Neon was not accessed or migrated.

The first clean full pytest run reported **1064 passed, 3 failed**: all PostgreSQL integration cases passed, while three Customer Search/Discovery Feed cases failed because their subscription/actor mocks predated entitlement resolution. After correcting only those mocks and adding lookup assertions, the affected unit files pass **10 tests**. The final full offline run on fresh PostgreSQL 17 completed with **1067 passed, 0 failed, 0 skipped** in **140.00 seconds**, with one existing Starlette/httpx deprecation warning. The final combined Mypy scope passed **53 source files**; offline startup/DAG/secret checks passed again.

No commit, push, workflow rerun or deployment has been performed for this recovery; the historical failed run is not a green CI result.

## Current live acceptance

Customer Dashboard and Admin Dashboard run behind separate runtime Quick Tunnel URLs stored privately on the VPS (never recorded in Git).

The Customer URL serves the actual Next.js application; `/`, `/api/v1/health`, `/api/v1/ready` and payment status return HTTP 200. The Admin URL redirects unauthenticated requests to Cloudflare email authentication (HTTP 302) and requires Cloudflare's email one-time PIN for the configured operator allowlist email, followed by application JWT/session authentication. `cloudflared` process arguments and the systemd supervisor were checked; the actual OTP email round-trip still needs an administrator browser session. After application login, the real Admin Overview returns HTTP 200; a request without JWT returns 401. The Customer listener rejects Admin API paths with 403. Customer Dashboard Local Library returned **7 stored ADS**, and the authenticated ADS Detail returned HTTP 200 with 55 response fields. Exact-origin CORS accepts the configured URLs; untrusted origins are rejected with HTTP 400 and no `Access-Control-Allow-Origin` header.

Compose project `ads-search` has 6 healthy containers: backend, frontend, admin, nginx, collector and tracker. Only nginx ports `127.0.0.1:8080/8081` are published. Customer `/` proxies to `frontend:3000`, Admin `/` to `admin:3001`, and `/api/v1/` to the backend on port 8000. Internal frontend/admin/API ports are not published. Application images run as non-root; resources and logs are bounded. Existing ENV secrets and the verified Gateway URL are reused. Feature flags come directly from `env_file`, avoiding inherited coding-shell offline flags overriding live deployment configuration. `ads-search-cloudflared.service` is enabled and active under systemd, uses separate Quick Tunnels, applies `--allowed-mail` to Admin only, reconciles rotating URLs/CORS and recreates only the backend. The previous unprotected tunnel pair was stopped.

One authorized production collection, performed to populate Neon rather than repeat the prior Gateway verification, queried `thịt trâu gác bếp` in VN (one page). Gateway returned success/toolzerhub/cache miss. Its real response is saved privately for ingestion recovery; Collector Mode A persisted **7 ads, 7 observations, 7 immutable ad snapshots, 6 fanpages and 368 creative references**, with no skipped/failed records. This Mode A ingestion reports zero additional Gateway calls; the preceding collection made one request. A separate authenticated Gateway `/api/v1/providers` call returned HTTP 200. No direct provider, synthetic ad/metric, media file, benchmark or payment transaction was created. Source storage permission is recorded as user/operator authorization with 30-day retention, not independently verified provider terms. The collector and tracker runners now poll live and report idle with 0 queued/scoring work; there is no automatic source scan or repeated ADS request.

The actual operator email in ENV was provisioned as an admin with a private 30-day acceptance subscription. Credentials are stored privately on the VPS (mode 0600), never in Git/output. The same account may log into Customer and Admin. New registrations get the configured Free local-only plan; paid upstream/AI features are not enabled for public signups. SePay and banking are deferred.

Keyword submit calls the new `/api/v1/search/ads` service, which reuses existing local-first orchestration and Gateway→Collector ingestion. Existing `/search/local`, browsing, tabs, sorting and cursor pagination stay local. Persistent quota reservations/idempotency locks and a daily Gateway limit (ENV: 2/day) bound customer supplementation. The collector consumes only explicit durable queue jobs. Tracker refreshes scoring on actual persisted snapshots, without calling upstream or inventing observations. Source evidence, growth history, nullable scores and analytics remain authoritative; missing impressions/reach/spend/messaging destinations display **Chưa có dữ liệu**. Direct CDN/HTTP 302 downloading is unchanged.

Vision model presence was confirmed by metadata-only `GET /models`; runtime Vision is enabled with the existing key/model and recognition quotas. One end-to-end Vision recognition returned HTTP 200 using a real public product photograph (not a fixture); the bytes were not stored, and it consumed one authorized image-recognition use from the internal acceptance plan (3/day). No additional image/video requests were made. External social-video URL adapters remain disabled until contracts are sufficient. Benchmarks remain empty; incomplete numeric estimates and growth are unavailable.

### HTTP 400 incident and live correction

An earlier temporary Admin URL returned HTTP 400 during an email-protected tunnel callback, before nginx. The current pair has been moved to the systemd supervisor and Admin `--allowed-mail` protection is active; unauthenticated public Admin requests now redirect to Cloudflare's email authentication service (HTTP 302). The one-time PIN handoff has not been completed in an interactive browser. The old URL is obsolete. Both clients use the build-time `/api/v1` URL.

Enabled optional `--allowed-mail` specifically on the Admin Quick Tunnel, in addition to JWT/session/RBAC. Nginx keeps separate loopback listeners, forwards Host/X-Forwarded-Host and HTTPS, and rejects Admin API paths on the Customer listener. A stale callback path redirects relatively to `/login`; `absolute_redirect off` prevents HTTP/8080/8081 origin URLs leaking through HTTPS redirects. `nginx -t` passes.

Enabled `ads-search-cloudflared.service` with a lock to prevent duplicate tunnel supervisors. It writes current HTTPS hostnames to mode-0600 runtime state and `.env`, then recreates only the backend to load exact CORS origins. The current Admin tunnel starts an email challenge before the protected Dashboard/API; email-code completion requires an interactive administrator. Customer public health and same-origin API, authenticated Admin API, real Customer Library and authorized Detail were verified. No schema migration, bulk pytest run or unbounded live request was performed.

`CUSTOMER_DOMAIN`, `ADMIN_DOMAIN` and `CORS_ALLOWED_ORIGINS` match the current URLs above; no wildcard CORS is used. Previous Quick Tunnel hostnames are obsolete. Tunnel restart generates new hostnames and systemd reconciles ENV/backend CORS.

### Operations and validation

```bash
# Start/reconcile containers from the repository root.
docker compose --env-file .env -p ads-search -f infra/docker/docker-compose.yml up -d --wait

# Persistent Cloudflare Quick Tunnel supervision, including email OTP on Admin.
systemctl status ads-search-cloudflared.service
systemctl restart ads-search-cloudflared.service

# Current URLs and process/log state (check private VPS runtime directory or systemd journal).
journalctl -u ads-search-cloudflared.service -n 30 --no-pager

# Observe application health without triggering any ADS/AI calls.
docker compose --env-file .env -p ads-search -f infra/docker/docker-compose.yml ps
```

Quick Tunnels are supervised by enabled **systemd + flock**, restart on tunnel failure, reconcile hostnames and survive VPS reboot. URLs remain temporary and can change after restart. Do not launch the legacy nohup script concurrently. Roll back application images via `IMAGE_TAG`/Compose without touching Neon schema or volumes.

Before the live HTTP correction, scoped validation passed: **17 affected Python tests**, Ruff across backend/tests/migrations/scripts, Mypy on 17 source files, startup with 81 OpenAPI paths, 259-module DAG with no cycles/boundary violations, secret scan, both clients' typecheck/lint/Vitest (2/2 each), and all production image builds. A full isolated-PG17 run with inherited production configuration reported **1036 passed, 6 failed**; all six failing cases then passed with the verification process isolated from production ENV/dotenv. A subsequent full run was stopped when the user requested no bulk unit testing; there is no claim of a final all-green full suite. The tunnel correction used live HTTP, nginx validation and configuration checks only. CI is intentionally skipped on the deployment commit to respect that instruction; no new green CI result is claimed.

## Historical offline preparation — 2026-12-02

The records below describe the pre-deployment state and do not override the current runtime evidence above.

## 1. Scope Implemented

### 1.1 HTTP Security Headers & Fail-Closed CORS Middleware (`backend/`)
- **Settings** ([config.py](file:///root/ToolNet-ADS-Search/backend/app/core/config.py), [.env.example](file:///root/ToolNet-ADS-Search/.env.example)):
  - Added `CORS_ALLOWED_ORIGINS` (default `http://localhost:3000,http://localhost:3001`) with `Settings.parsed_cors_origins` stripping whitespace/trailing slashes and rejecting wildcards (`*`) or non-HTTP(S) schemes.
- **Middleware** ([middleware/security.py](file:///root/ToolNet-ADS-Search/backend/app/middleware/security.py), [middleware/__init__.py](file:///root/ToolNet-ADS-Search/backend/app/middleware/__init__.py)):
  - `SecurityHeadersMiddleware` sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Permissions-Policy: camera=(), microphone=(), geolocation=()` on all responses, plus `Cache-Control: no-store` and `Pragma: no-cache` on sensitive `/api/v1/auth*`, `/api/v1/admin*`, and `/api/v1/users/me*` endpoints.
  - `register_security_middleware` wires both `SecurityHeadersMiddleware` and explicit-origin `CORSMiddleware` inside [main.py](file:///root/ToolNet-ADS-Search/backend/app/main.py) (`create_app()`), performing zero network or database I/O.
- **Tests** ([test_security_middleware.py](file:///root/ToolNet-ADS-Search/tests/unit/test_security_middleware.py)):
  - Verifies security headers on health & sensitive routes, `no-store` cache headers on `/api/v1/admin/*`, and fail-closed CORS origin matching (rejecting `*` and untrusted origins).

### 1.2 Container & Compose Offline Templates (`infra/docker/` & `.dockerignore`)
- [.dockerignore](file:///root/ToolNet-ADS-Search/.dockerignore): excludes `.git`, `.venv`, `.env*`, `node_modules`, `.next`, caches, logs, and runtime media artifacts.
- [backend.Dockerfile](file:///root/ToolNet-ADS-Search/infra/docker/backend.Dockerfile): multi-stage Python 3.12-slim image with `ffmpeg`, non-root `appuser`, `/api/v1/health` `HEALTHCHECK`, and explicit `*_LIVE_REQUESTS_ENABLED=false` defaults.
- [frontend.Dockerfile](file:///root/ToolNet-ADS-Search/infra/docker/frontend.Dockerfile): multi-stage Node 22-alpine Next.js 15 production build running as non-root `nextjs` on port `3000`.
- [admin.Dockerfile](file:///root/ToolNet-ADS-Search/infra/docker/admin.Dockerfile): multi-stage Node 22-alpine Next.js 15 production build running as non-root `nextjs` on port `3001`.
- [docker-compose.yml](file:///root/ToolNet-ADS-Search/infra/docker/docker-compose.yml): offline local/staging composition (`postgres:17-alpine`, `backend`, `frontend`, `admin`) with required env placeholders (zero hardcoded secrets) and all live switches disabled by default.

### 1.3 CI/CD & Verification Scripts (`.github/workflows/` & `scripts/`)
- [ci.yml](file:///root/ToolNet-ADS-Search/.github/workflows/ci.yml): 3-job GitHub Actions workflow (`backend` with PG17 service container running Ruff, scoped Mypy, offline DAG/secret scan, `alembic upgrade head && alembic check`, and full offline `pytest`; `frontend` running `typecheck/lint/test/build`; `admin` running `typecheck/lint/test/build`).
- [verify_offline.sh](file:///root/ToolNet-ADS-Search/scripts/dev/verify_offline.sh): verifies `create_app()` offline startup, all 8 live/cleanup defaults `False`, static AST module DAG (`0` cycles, `0` architectural boundary violations), repository secret scan, and optional `frontend`/`admin` builds.
- [verify_neon_readonly.py](file:///root/ToolNet-ADS-Search/scripts/database/verify_neon_readonly.py): pooled `SET TRANSACTION READ ONLY` verifier confirming dedicated `toolnet-ads-search` identity, Alembic head, ORM table presence & row counts, and live flags without printing any secret or connection string.

## 2. Final Verification Results

- **Security Middleware & Startup Unit Tests**: `tests/unit/test_security_middleware.py` + `tests/unit/test_application_startup.py` — **`5 passed`** (`7.97s`).
- **Offline Startup, Static DAG & Secret Scan** (`bash scripts/dev/verify_offline.sh --backend-only`):
  - `create_app() OK — OpenAPI paths: 79`
  - `Static AST DAG OK — 255 modules, 0 cycles, 0 boundary violations`
  - `Tracked files scanned: 441, findings: 0`
- **YAML Validation**: `.github/workflows/ci.yml` & `infra/docker/docker-compose.yml` — `YAML OK`.
- **Lint & Static Types**:
  - Ruff (`backend tests migrations scripts`, excluding 2 unrelated uncommitted user files outside TASK 19): **All checks passed!**
  - Scoped Mypy (TASK 15–19, `39` source files): **`Success: no issues found in 39 source files`**.
- **Dedicated Neon Read-Only & Alembic Verification**:
  - `verify_neon_readonly.py`: `database=toolnet-ads-search`, `pg_version=17.12 (82f091e)`, `alembic_head=c72a1fb32644`, `orm_tables_verified=40`, `nonzero_tables={}`, `live_flags=ads:False,vision:False,collector:False,video_source:False,retention_cleanup:False`.
  - `.venv/bin/alembic current`: `c72a1fb32644 (head)`.
  - `.venv/bin/alembic check`: `No new upgrade operations detected.`
- **Client Builds & Tests** (verified prior to TASK 19 commit with zero code changes afterward):
  - `frontend/`: `tsc --noEmit` (0 errors), `eslint . --max-warnings=0` (0 warnings), `vitest run` (`2/2 passed`), `next build` (`12/12` routes).
  - `admin/`: `tsc --noEmit` (0 errors), `eslint . --max-warnings=0` (0 warnings), `vitest run` (`2/2 passed`), `next build` (`11/11` pages).
- **Historical initial baseline**: `1028 passed, 1 failed` in the PG17 run recorded before this preflight. Source inspection verified the failing six-platform test passed `platforms=...` through `make_normalized_ad`, while `NormalizedAd` only declared `publisher_platforms`; with `extra="allow"`, the legacy input was retained as extra data and the declared distribution list defaulted to empty. The code fix now accepts legacy input and emits only canonical `publisher_platforms`.
- **Current host full pytest** (`.venv/bin/pytest -q`): **`953 passed, 81 skipped`** (`55.67s`, one existing Starlette/httpx deprecation warning). `TASK_06_1_TEST_DATABASE_URL` is absent, so the PG integration cases—including `test_pg_all_six_platforms_single_card_no_double_count_and_destination_app`—were skipped. Offline schema tests directly cover old/new aliases, canonical serialization, placement/destination separation and Gateway filter normalization. Do not treat this host run as PG17 regression acceptance.
- **Current targeted offline tests**: `55 passed` across multi-platform schema/search/Gateway, auth/API, subscriptions/SePay, security middleware, and startup tests. Full Ruff (`backend tests migrations scripts`) and scoped Mypy (17 source files) pass. `verify_offline.sh --backend-only`: 79 OpenAPI paths, 255-module DAG with 0 cycles/boundary issues, 454 tracked files scanned with 0 findings; live defaults remain false.
- **Current clients**: frontend and admin both pass TypeScript, ESLint, Vitest (`2/2`) and Next.js build (`12` and `11` routes).
- **GitHub Actions**: run `46919743816` for base SHA `6679eeb24d43c8aff21657aae737c2da49de7d28` failed at backend Ruff due to the two I001 import-order findings now fixed in the working tree. Frontend and Admin jobs passed. Backend Mypy/DAG/Alembic/pytest steps were skipped after lint stopped the job. There is no Actions result yet for the uncommitted fixes.
- **Alembic/Neon**: the latest recorded verified head remains `c72a1fb32644` with a clean `alembic check` from prior TASK 19 acceptance. This source-only preflight adds no SQLAlchemy model or migration changes; no fresh Neon connection/check or migration was run.
- **Commit/Push**: current base SHA is `6679eeb24d43c8aff21657aae737c2da49de7d28`. No acceptance commit or push was made because the isolated PG17 integration regression and CI on the fixed source remain unverified. Preserve TASK 04 as IN PROGRESS and TASK 19 as LIVE DEPLOYMENT PENDING.

## 3. Live Acceptance — 2026-12-03

- Dedicated Neon read-only verifier confirms `toolnet-ads-search`, PostgreSQL 17.12, Alembic `c72a1fb32644`, and all 40 mapped tables. Existing nonzero application data was inspected and preserved; no migration/reset/schema change was executed. The verification login, account session and one authorized Vision usage are real audit/usage records.
- Real administrator credentials were read only from the private VPS credentials store (mode `0600`); JWT login, `role=admin`, Admin Overview and existing 30-day `acceptance` subscription returned HTTP 200. Cloudflare's Admin email challenge returns HTTP 302 and the exact `--allowed-mail` value matches the authorized address; a human OTP completion was not tested.
- Payment endpoint reports `DEFERRED`. Checkout and SePay webhook each return `503 PAYMENT_DEFERRED`; no payment or webhook-event record was created. Manual plan/entitlement assignment remains available in Admin and no assignment was repeated.
- Gateway metadata endpoint returned HTTP 200 using the real internal key; the documented one-page live collection is the only ADS collection used, with no direct provider request or extra Gateway acceptance search. One real Vision recognition returned HTTP 200; no mock or fixture was used in live deployment.
- Live URL checks: Customer root/health/readiness/payment status `200`; authenticated real Local Library has 7 ADS and authorized detail `200`; Admin public URL is OTP-gated, application Admin API is JWT/RBAC-gated (`401` without JWT), and Customer cannot access Admin APIs (`403`). Exact CORS origin returns `200` with the exact allow-origin value; untrusted origin is rejected (`400`, no allow-origin).
- All six containers are healthy. Current Docker limits total `2.30 CPU` / `2,944 MiB`; Cloudflare tunnel systemd limits `0.20 CPU` / `256 MiB`. Host reports 3 vCPU / 5.8 GiB RAM. A runtime sample used about 0.4 GiB across the six containers.
- Verification this run: targeted Python suite **30 passed**; Ruff passed on changed backend/runner files; scoped Mypy passed on 12 source files; frontend/admin typecheck and ESLint passed and Vitest **2/2 each**; offline DAG scan **258 modules, 0 cycles/boundary errors**; Compose and nginx configuration checks passed. No final full pytest run or new green GitHub Actions run is claimed; the caller explicitly requested no bulk unit suite.

## Remaining acceptance limits

- TASK 04 social-video contracts remain incomplete; no source support is inferred from configured tokens.
- AI/product matching accuracy and long-term growth/estimation need real user evidence; no fake recognition/history/benchmarks were generated.
- Source policy records operator authorization only; field-level provenance for future multi-provider merges remains technical debt.
- Quick Tunnel hostnames are temporary; the active systemd supervisor reconciles new URLs, but the human Admin OTP handoff has not been exercised end-to-end.
- Vendor storage terms have not been independently confirmed beyond the existing Neon `operator_authorized` permission record and its bounded 30-day/VN scope. TASK 04 Facebook/Instagram/TikTok source contracts are still blocked/unverified.
- SePay/banking remain deferred. No schema migration or full-suite green signoff is implied by the live deployment.

## GitHub Actions CI recovery, 2026-12-03

[Run #19](https://github.com/ToolNetWorks/ToolNet-ADS-Search/actions/runs/47062832179) passed Backend, Customer, Admin and Production Docker Images on commit `53aba4f`. GitHub built all three production images.

- Reproduced two of the nine run #17 failures on the synchronized baseline with isolated PostgreSQL 17. Cache replay replaced existing impression and click evidence. The collector now permits cached, source-timestamped records to fill missing metrics and restricts replacements to newer live/source revisions. Analytics refresh uses the evidence fingerprints actually written by PostgreSQL. The regression covers a hit, a later stale response, and a subsequent fresh update.
- The other seven tests already passed on the baseline. Five exercised browser auth and write routes with the updated cookie, trusted-origin and double-submit CSRF fixtures. Two exercised keyword and detail responses with the updated normalized Gateway fixture.
- Fixed the four run #18 Ruff findings. The worker now awaits the benchmark registry on its existing event loop. Database availability errors produce a structured warning containing only the exception type and fall back to the empty registry.
- Local verification passed all 122 tests in the eight requested files and all 1,079 tests in the full suite. Ruff, scoped Mypy, offline startup, import DAG, secret scan and Alembic drift check passed. Both dashboards passed typecheck, lint, Vitest and build. All three Dockerfiles built locally. Database checks used a disposable loopback PostgreSQL 17 container.
