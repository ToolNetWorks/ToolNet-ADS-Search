# TASK 19 — VPS Live Deployment, Security & Quick Tunnel Report

- **Date**: 2026-12-03 (UTC+7)
- **Status**: **DONE — VPS LIVE ACCEPTANCE DEPLOYED**; TASK 04 remains IN PROGRESS.
- **Alembic Head**: `c72a1fb32644`; dedicated Neon identity and all 40 ORM tables inspected read-only. No migration/reset was run. Production data is now present.
- **Runtime**: Gateway, collector and configured Vision enabled; social video URL sources, automatic source scans, destructive cleanup and SePay remain disabled.

## Current live acceptance

Customer Dashboard: **https://berkeley-halloween-standings-sci.trycloudflare.com**

Admin Dashboard: **https://staying-revisions-highway-sacred.trycloudflare.com**

Both `/` and `/login` return real Next.js HTML with HTTP 200. Login form and referenced JS assets were verified through public HTTPS. Both dashboards log in to the real backend successfully. Customer library returns 7 stored ads; authorized ADS Detail returns the `ads-intelligence-v1.0` analytics contract, and Admin overview returns 200. Unauthenticated Admin API returns 401; Customer listener blocks Admin API with 403. Exact-origin CORS accepts only the two configured domains and rejects an untrusted origin with 400.

Compose project `ads-search` has 6 healthy containers: backend, frontend, admin, nginx, collector and tracker. Only nginx ports `127.0.0.1:8080/8081` are published. Customer `/` proxies to `frontend:3000`, Admin `/` to `admin:3001`, and `/api/v1/` to the backend on port 8000. Internal frontend/admin/API ports are not published. Application images run as non-root; resources and logs are bounded. Existing ENV secrets and the verified Gateway URL are reused. Feature flags come directly from `env_file`, avoiding inherited coding-shell offline flags overriding live deployment configuration.

One authorized production collection, performed to populate Neon rather than repeat the prior Gateway verification, queried `thịt trâu gác bếp` in VN (one page). Gateway returned success/toolzerhub/cache miss. Its real response is saved privately for ingestion recovery; Collector Mode A persisted **7 ads, 7 observations, 7 immutable ad snapshots, 6 fanpages and 368 creative references**, with no skipped/failed records. This Mode A ingestion reports zero additional Gateway calls; the preceding collection made one request. No direct provider, synthetic ad/metric, media file, benchmark or payment transaction was created. Source storage permission is recorded as user/operator authorization with 30-day retention, not independently verified provider terms.

The actual operator email in ENV was provisioned as an admin with a private 30-day acceptance subscription. Credentials are in `/var/lib/ads-search/admin-credentials.json` (0600), never in Git/output. The same account may log into Customer and Admin. New registrations get the configured Free local-only plan; paid upstream/AI features are not enabled for public signups. SePay and banking are deferred.

Keyword submit calls the new `/api/v1/search/ads` service, which reuses existing local-first orchestration and Gateway→Collector ingestion. Existing `/search/local`, browsing, tabs, sorting and cursor pagination stay local. Persistent quota reservations/idempotency locks and a daily Gateway limit (ENV: 2/day) bound customer supplementation. The collector consumes only explicit durable queue jobs. Tracker refreshes scoring on actual persisted snapshots, without calling upstream or inventing observations. Source evidence, growth history, nullable scores and analytics remain authoritative; missing impressions/reach/spend/messaging destinations display **Chưa có dữ liệu**. Direct CDN/HTTP 302 downloading is unchanged.

Vision model presence was confirmed by metadata-only `GET /models`; runtime Vision is enabled with the existing key/model and recognition quotas. Image/video upload recognition and Product Matching use the real backend; no image/video completion was generated during deployment. External social-video URL adapters remain disabled until contracts are sufficient. Benchmarks remain empty; incomplete numeric estimates and growth are unavailable.

### HTTP 400 incident and live correction

The reported `https://enclosed-art-side-grammar.trycloudflare.com` was the **previous Admin Tunnel**, not Customer. Its root returned 302 to `login.trycloudflare.com/authorize`; `/.cloudflared/qt-auth/callback` returned plain HTTP 400 **in the protected Quick Tunnel authentication layer, before nginx**. Origin requests with the same Host and forwarded headers returned 200 on both ports. Nginx logs showed no corresponding callback 400. FastAPI has security-header and exact-origin CORS middleware, with no `TrustedHostMiddleware`/`ALLOWED_HOSTS` configured; neither Next.js app has request middleware or a host allowlist causing the incident. Both clients use the build-time `/api/v1` URL.

Removed optional `--allowed-mail` Quick Tunnel authentication, retaining application login/JWT/session/RBAC and all security middleware. Added explicit `X-Forwarded-Host` alongside Host and HTTPS forwarding. Nginx keeps `server_name _` on separate loopback listeners and routes by port; backend addresses resolve through Docker DNS. A stale callback path redirects relatively to `/login`; `absolute_redirect off` prevents HTTP/8080/8081 origin URLs leaking through HTTPS redirects.

Reloaded nginx after `nginx -t`, restarted only the nohup tunnel supervisor and recreated backend for the new exact CORS list. No image rebuild, provider call, AI request, migration or bulk unit suite was performed for this correction. Current public callback URLs follow to HTTPS `/login` with HTTP 200/password form on both domains. Both public login endpoints succeeded, Customer returned 7 real ads and Admin overview returned 200.

`CUSTOMER_DOMAIN`, `ADMIN_DOMAIN` and `CORS_ALLOWED_ORIGINS` now match the URLs above; no wildcard CORS is used. Previous Quick Tunnel hostnames are obsolete. Tunnel restart generates new hostnames and the supervisor reconciles ENV/backend CORS.

### Operations and validation

```bash
# Start/reconcile containers from the repository root.
docker compose --env-file .env -p ads-search -f infra/docker/docker-compose.yml up -d --wait

# Start detached Quick Tunnels. systemd tunnel supervision is disabled.
bash scripts/deploy/start_quick_tunnels.sh

# Current URLs and process/log state (private runtime directory).
cat /var/lib/ads-search/tunnel-urls.json
cat /var/lib/ads-search/quick-tunnels.pid

# Observe application health without triggering any ADS/AI calls.
docker compose --env-file .env -p ads-search -f infra/docker/docker-compose.yml ps
```

Quick Tunnels run under **nohup/flock**, restart on tunnel failure, and survive SSH disconnect. The supervisor must be relaunched after a VPS reboot. URLs are temporary. Do not start a second supervisor or enable the optional systemd unit concurrently. Roll back application images via `IMAGE_TAG`/Compose without touching Neon schema or volumes.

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

## Remaining acceptance limits

- TASK 04 social-video contracts remain incomplete; no source support is inferred from configured tokens.
- AI/product matching accuracy and long-term growth/estimation need real user evidence; no fake recognition/history/benchmarks were generated.
- Source policy records operator authorization only; field-level provenance for future multi-provider merges remains technical debt.
- Quick Tunnel hostnames are temporary; durable domains and reboot startup for nohup are separate operational work.
- SePay/banking remain deferred. No schema migration or full-suite green signoff is implied by the live deployment.
