# TASK 20.1 — Production Auth Security Hardening

Updated: 2026-12-03 (UTC+7)

## Scope and safety

This is a post-roadmap security hardening task; it does not add a second authentication system or change the 19-task product roadmap. No schema migration is required. User, tenant and subscription records remain unchanged.

## Implementation

- Access and refresh JWTs are issued only as Secure, HttpOnly, host-only cookies with `SameSite=Lax`; login/register/refresh JSON contains identity and session metadata, not JWT values. Access, refresh and CSRF cookie names are isolated for Customer and Admin surfaces.
- Both dashboards send cookies with API requests, keep only the CSRF token in page memory, and no longer read or write JWTs in `localStorage`/`sessionStorage`. Retired token entries are removed from those stores at client initialization.
- All unsafe `/api/v1` methods require an exact configured `Origin` or (if absent) `Referer`, plus matching CSRF cookie/header. The separately signed SePay webhook remains signature-protected and exempt from browser CSRF.
- Existing Argon2id, role checks, tenant scope, rate limiters, refresh token hash/rotation and persisted session revocation are preserved. Logout supports revocation through a live access session or its refresh cookie after access expiry, then expires the matching surface cookies.
- Nginx sets the auth surface for each listener. Backend traffic is isolated to an nginx/backend Docker network, Uvicorn trusts forwarded headers only from nginx `172.31.254.10`, and Nginx trusts `CF-Connecting-IP` only from loopback/host gateway ingress. CORS remains exact-origin and non-wildcard.
- Quick Tunnel URLs continue to be installed into the runtime CORS allowlist; official domains use the same exact-origin setting.

## Verification

- `tests/unit/test_security_middleware.py` and `tests/unit/test_auth_and_api_v1.py`: **13 passed** (one existing Starlette/httpx deprecation warning).
- Frontend `CustomerDashboardFlows.test.tsx`: **5 passed**; Admin `AdminWorkflows.test.tsx`: **6 passed**. Both projects passed typecheck and ESLint.
- Scoped Ruff passed; Mypy passed for **5 changed backend modules**. Compose validation and `nginx -t` passed. Frontend and Admin production Docker builds succeeded.
- Targeted PostgreSQL auth/session integration test was **skipped** because the isolated local PostgreSQL test URL was not configured. No database migration or full pytest suite was run.

## VPS deployment and live acceptance

Status: **DEPLOYED — LIVE ACCEPTED (2026-12-03)**.

- Rebuilt/recreated only `backend`, `frontend`, `admin`, and `nginx`; `collector`/`tracker` remained running and healthy. Added the isolated `auth_proxy` network; no database migration was run.
- The first nginx start hit a Docker-assigned IP collision on the new private network. The fixed nginx address was moved to `172.31.254.10`, backend trust was aligned, and the service recovered; final health checks passed.
- All 6 application containers reported healthy. Public Customer Quick Tunnel `/api/v1/health` returned **200**; public Admin listener retained the Cloudflare email challenge (**302**). The two listener-specific CSRF cookies were verified distinct.
- Using the existing operator account through the VPS Admin nginx listener: login **200**, role `admin`, auth JSON contains no JWT fields, access/refresh cookies have Secure+HttpOnly+SameSite=Lax and no Domain. Untrusted Origin was rejected (**403**).
- Refresh returned **200** and rotated the refresh token; replay of the old refresh token returned **401**. Logout returned **200** with one session revoked and expired the cookies; subsequent profile and refresh requests returned **401**.
- The operational check created and then revoked its own Admin session (and updated the normal last-login timestamp). It did not create/delete accounts, alter subscriptions, run migrations, or invoke ADS/AI providers.

## Commit and push

Status: **pending final GitHub commit and push**.
