# SourcePolicyRegistry boundary refactor

Date: 2026-12-03

## Scope

This is a narrow ADS Search client refactor. It does not add a policy engine, change the ToolNet ADS API, change the Internal API Key, migrate/reset the database, or call a live ADS/AI endpoint.

## Result

- Customer search calls the configured Gateway URL with `provider=auto`.
- Gateway-selected normalized responses are eligible for display; a Collector storage denial no longer discards the whole search response.
- Durable storage remains source-specific and is enforced only at the Collector persistence boundary.
- Stored local reads and detail hydration use the configured display grant plus recorded source retention/permission state. Display-only grants do not become storage or download grants.
- Country scope restrictions remain isolated to the affected source. Creative URLs remain redacted unless the source media configuration and URL safety checks permit them.
- The source configuration is cached once per backend process. Search strategy does not perform provider verification or storage checks before calling Gateway.
- No ToolNet ADS API, Gateway implementation, Internal API Key, Alembic migration, or Neon data was changed.

## Verification

- Focused offline search, Gateway contract, collector policy, and orchestration suite: **126 passed**.
- Scoped Ruff: **passed**.
- Backend compile/import check and `git diff --check`: **passed**.
- No bulk unit-test run and no live credit-consuming API call.

## Deployment

The VPS Compose stack was rebuilt/restarted from the existing repository checkout without migrations or database resets. Health verification used container status/startup checks only; no ADS or AI endpoint was called.
