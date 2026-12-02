# TASK 19 — Offline Production Readiness, Security, Docker & CI/CD Report

- **Date**: 2026-12-02 (UTC+7)
- **Status**: **DONE OFFLINE / DEPLOYMENT TEMPLATES READY — LIVE DEPLOYMENT PENDING**
- **Alembic Head**: `c72a1fb32644` (verified on local PG17 and dedicated Neon `toolnet-ads-search`, `40/40` ORM tables empty, `alembic check` clean)
- **Live Flags & Deployment Guard**: All live provider/AI/collector/cleanup flags strictly `False`; **no live production deployment executed**.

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
- **Full Local PG17 Pytest Run** (`APP_ENV=testing` on local PG17):
  - **`1028 passed, 1 failed`** (`138.74s`, `1` pre-existing Starlette deprecation warning).
  - The sole failure (`tests/integration/test_v03_multiplatform_and_task17_api.py::test_pg_all_six_platforms_single_card_no_double_count_and_destination_app`) is caused strictly by **uncommitted external working-tree edits** in `backend/app/schemas/ads.py` (which renamed `NormalizedAd.platforms` → `publisher_platforms` without a `validation_alias=AliasChoices("publisher_platforms", "platforms")`, leaving `make_normalized_ad(..., platforms=[...])` with empty `publisher_platforms`). Per `AGENTS.md`, those unrelated uncommitted changes were preserved untouched.

## 3. Authorized Pre-Live Checklist (Pending User Approval)
Before enabling live traffic or deploying to production:
1. Verify/finalize external video source contracts (TASK 04.3 Facebook single-video endpoint, Instagram typed schema, TikTok API) and keep TASK 04 `IN PROGRESS` until live-verified.
2. Obtain written provider storage/terms compliance signoff & configure real `.env` secrets (`JWT_SECRET`, `SEPAY_WEBHOOK_SECRET`, `ADS_API_INTERNAL_KEY`, `VISION_API_KEY`, `CORS_ALLOWED_ORIGINS`) exclusively in deployment secret managers.
3. Run controlled staging integration tests with an approved credit budget before flipping any `*_LIVE_REQUESTS_ENABLED` flag from `false` to `true`.
4. Provision initial production subscription plans and admin user via authorized operational runbook, and verify rollout/rollback plan (`alembic upgrade head` / tag rollback).
