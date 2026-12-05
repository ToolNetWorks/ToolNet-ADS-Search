# Frontend production synchronization — 05/12/2026

## Scope

Audit and synchronize the customer frontend across the VPS working tree, GitHub
`main`, and `https://ads.toolnet.tech`. Only evidenced UI regressions were fixed;
the ADS API, backend business rules, HTTP contracts, Docker topology, and Neon
schema were not changed.

## Commits

- `8fb97b1` — keep EU/UK audience cells in their own regional scope.
- `e4eae76` — ship the V2 search workspace, design tokens, responsive shell, and
  the mobile/desktop navigation fixes.
- `ce8dc44` — keep the mobile drawer close control reachable.
- `7d77c40` — cover native search form submission with a regression test.
- Final production image: `toolnet/ads-search-frontend:7d77c40` (healthy).

## Regressions found and fixed

1. At 390 px and 768 px, `Mở menu` displayed the overlay but the sidebar stayed at
   `x=-256`; navigation links were unreachable. The drawer now uses one
   `mobileMenuOpen` state and opens to `x=0`.
2. The desktop collapse button disappeared when collapsed, so the sidebar could
   not be expanded again. Collapse is now reversible and the main content margin
   follows the collapsed width.
3. The desktop user pill was inert (`aria-expanded=false`, no handler). It now
   controls a real account menu with outside-click and Escape handling.
4. Selecting `UK` in Audience Intelligence could relabel the ad-level EU cells as
   UK. Non-EU scopes now use only their own supplied breakdown; EU may fall back
   to the ad-level EU facts. Meta `GB` cells display as `UK`.
5. The open mobile drawer covered the header's close button. A close control now
   lives inside the drawer, and the header opener is hidden while it is open.
6. Search relied on clicking a button; the input/button pair was not a native
   form. Enter now submits the keyword search.

## Verification

- `npm run typecheck`, `npm run lint`, `npm test`: **27 tests passed**.
- `next build` and the production Docker image built successfully.
- Playwright against `https://ads.toolnet.tech`:
  - 390 px and 768 px: drawer opens to `x=0`, 7 navigation links visible, overlay
    present, close returns it to `x=-256`; no horizontal overflow.
  - 1440 px: sidebar collapses from 256 px to 64 px, content moves from `x=256`
    to `x=112`, expands again, account menu opens at the right edge and closes on
    outside click; no horizontal overflow.
  - Detail `/ads/2247448109525859?platform=meta`: `Reach do nguồn công bố`
    shows `EU 43 · UK 6`; `Audience Intelligence` and the demographic table are
    present. Switching to `UK` shows only UK rows (the stored `GB` cells are
    normalized to `UK`) and does not show EU countries.
  - Real keyword search with the audit account returned HTTP 429 because its
    search quota is exhausted (0 searches; reset 04/01/2027 UTC). Enter did send
    the `POST /api/v1/search/ads` request. Successful result/card rendering was
    verified with a browser-level mock of that response using the real stored EU
    ad, without spending quota or credits.

Screenshots:

- `/tmp/opencode/prod-audit-fixed/390-mobile-menu-open.png`
- `/tmp/opencode/prod-audit-fixed/768-mobile-menu-open.png`
- `/tmp/opencode/prod-audit-fixed/1440-sidebar-collapsed.png`
- `/tmp/opencode/prod-audit-fixed/1440-account-menu-open.png`
- `/tmp/opencode/prod-audit-fixed/1440-detail-eu-uk.png`
- `/tmp/opencode/prod-audit-fixed/390-detail-eu-uk.png`
- `/tmp/opencode/prod-audit-fixed/1440-card-eu-uk.png`
- `/tmp/opencode/prod-audit-fixed/1440-search-eu-uk-mocked.png`

## Boundaries

The uncommitted backend parallel-search changes and the `docker-compose.yml`
collector-policy change were left untouched; they belong to a separate backend
task and were not committed as part of this frontend synchronization.
