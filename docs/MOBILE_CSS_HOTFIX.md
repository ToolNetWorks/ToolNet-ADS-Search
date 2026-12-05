# Mobile layout and CSS hotfix — 2026-12-05

## Scope and diagnosis

Customer frontend only. No backend, API contract, database, quota, source policy or Admin changes belong to this hotfix. Existing work on `backend/app/services/search/parallel.py` and `docs/UNIFIED_PARALLEL_SEARCH.md` is outside this change and must be preserved.

Before the fix, both Chromium and WebKit against `https://ads.toolnet.tech` at 390 px reported a transparent sidebar (`rgba(0, 0, 0, 0)`) with z-index 300. The actual WebKit screenshot shows page text and controls through the drawer, dark borders and an overlay darkening the drawer itself.

The component layer refers to eleven unbound semantic variables, including `--color-bg-surface`, `--color-border-hairline` and `--color-text-primary`. The token stylesheet only declared the corresponding unprefixed names. The invalid background declarations became transparent; invalid borders inherited the current text color. The drawer and overlay also shared z-index 300. The font aliases in globals.css referenced the same family variables in reverse and formed a cycle with the token definitions. The result grid reached four columns at 1280 px while the main container was still capped at 1280 px and shared the viewport with a 256 px sidebar.

## Fix

- Bind existing semantic token spellings to the same palette, register the font families with Tailwind v4 and use independent next/font variables. Keep surfaces white, canvas light gray, borders 1 px light gray and actions brand blue.
- Give the drawer z-index 310 above the 300 overlay and 200 sticky header. Use dynamic viewport height, a reachable close control, a scrolling navigation area and bottom safe-area padding. Lock the root and fix the body while open, restore the exact previous scroll position/styles, contain focus and make background content inert. Close via the close control, overlay, Escape, navigation or resizing to desktop.
- Keep one column below 768 px, two at 768 px, three at 1200 px, four at 1600 px and five at 1920 px. Use zero-minimum grid tracks, shrinkable input wrappers and wrapping IDs/filter chips. Loading skeletons share the result grid. Mobile controls use 16 px text to avoid Safari focus zoom. The viewport meta explicitly preserves device width, scale 1 and safe areas.
- Keep one refresh control. Show Analyze, Save and More on cards; downloads, copy, similar ads and source links remain available from More.
- Select the first safe media URL, show image loading/error states and compact missing-media explanations. A failed video thumbnail no longer disables the video source. Missing media never produces an invented image or video.

## Verification

The committed `frontend/e2e/mobile-layout.mjs` uses synthetic, explicitly labeled test fixtures and fulfills all API/media requests locally. Run a production build on port 3100, then `cd frontend && npm run test:layout`. Install browser runtimes with `npx playwright-core install --with-deps chromium webkit` if needed. Output defaults to `/tmp/opencode/mobile-layout`; override with `LAYOUT_BASE_URL` and `LAYOUT_OUTPUT_DIR`.

The matrix covers Chromium and WebKit at 375, 390, 430, 768, 1440, 1600 and 1920 px, including computed backgrounds, token resolution, z-indices, layout/visual viewport width, overflow, grid columns, advanced filters, loading/error/missing media, thumbnail failure, close/overlay/Escape/resize, scroll restoration and screenshots. Production checks separately use authenticated real Discovery data, with previously collected Search responses replayed in the browser to avoid provider calls, search metering or history writes.

Local acceptance passed all 14 engine/width combinations. Screenshots were opened and visually reviewed, including the menu and advanced filters at the five required widths. Tailwind v4 serializes the black overlay as either RGBA or OKLab depending on the browser; the regression verifies the rendered black pixel and 30% alpha instead of relying on a single serialization format. Playwright mobile WebKit does not implement mouse wheel input, so its scroll-lock check uses attempted programmatic scrolling plus the fixed-body/root-overflow/scroll-restoration checks. This is browser emulation, not a physical iPhone touch test.

Frontend typecheck, zero-warning ESLint, all 31 Vitest tests and the Next production build pass. The offline startup/DAG/secret scan passed (88 API paths, 288 modules, no cycles or boundary violations, 583 tracked paths, no secret findings). The first full pytest run in the shared working tree recorded 1,175 passed, 104 skipped and three failures: a process-exit timing race and two cursor tests while another session was changing the parallel backend implementation. An isolated archive of the original committed backend (`7f5a8cf`) passed the full suite: **1,178 passed, 104 skipped**. The skipped integration tests require an isolated PostgreSQL test URL. No backend fix, test deletion or database operation was performed for this UI task.

Evidence is stored outside Git under `/tmp/opencode/mobile-layout`, `/tmp/opencode/ui-hotfix-production-before`, `/tmp/opencode/ui-hotfix-pytest.log` and `/tmp/opencode/ui-hotfix-pytest-baseline.log`. Runtime screenshots, authentication state, build outputs and production data are not committed.

The final Docker image also passed all 14 engine/width combinations at `http://127.0.0.1:3101`; evidence is in `/tmp/opencode/mobile-layout-image`. It was rolled out using only `docker compose ... up -d --no-deps --no-build frontend`, image tag `ui-mobile-hotfix-20261205`. The Compose output lists only frontend recreation. Other sessions independently changed/recreated backend-related services during this task; their changes and deployments are not part of this hotfix, and this report does not claim they remained untouched by those sessions.

## Production acceptance

Final image: `toolnet/ads-search-frontend:ui-mobile-hotfix-20261205`, ID `sha256:9955c232724f16a009d36be2753afc5220976c7c25047e99dba05a4939e66b0c`. The public compiled CSS was checked for the surface alias, sidebar token and font fix. Public health/readiness returned HTTP 200 with database readiness `ok`, and all six application containers were healthy after verification.

| Viewport | Chromium | WebKit | Columns | Horizontal overflow |
| --- | --- | --- | --- | --- |
| 375 px | PASS | PASS | 1 | 0 px |
| 390 px | PASS | PASS | 1 | 0 px |
| 430 px | PASS | PASS | 1 | 0 px |
| 768 px | PASS | PASS | 2 | 0 px |
| 1440 px | PASS | PASS | 3 | 0 px |

All ten final cases used real authenticated profiles and real Discovery data read from the production backend. The Search view replayed a previously collected production response in the browser: no fresh Search, history write, detail enrichment, download or provider/AI request was submitted by this UI acceptance. Other sessions concurrently performed backend deployments/search acceptance; this report does not claim zero global quota movement.

Sidebar computed background is `rgb(255, 255, 255)`, sidebar z-index 310, overlay 300 and root overflow hidden/body fixed while open. Close and Escape restore scrolling; one refresh button remains. Card surfaces are white with `rgb(228, 228, 231)` borders. CDN requests recorded HTTP 200; every final case loaded 20 Discovery images and 10 Search replay images. The screenshots use the real CDN assets. For full-page media review, native lazy images were switched to eager loading in the inspection browser and awaited, preventing screenshots from recording offscreen images before their requests started. No production source or media URL was changed by that inspection.

Production screenshots were opened and visually reviewed for both engines and all required widths: menu open/closed, card actions, search and actual media. The transparent menu, page bleed-through, black outlines and horizontal overflow from the before screenshots are absent in the final screenshots. Initial production runs encountered timeouts while the backend was independently changing; the final isolated engine runs each completed all five cases with no JavaScript errors or blocked unexpected mutations.

Final evidence: `/tmp/opencode/ui-hotfix-production-chromium/results.json`, `/tmp/opencode/ui-hotfix-production-webkit/results.json`, with PNGs and `menu-review.jpg`/`cards-review.jpg` alongside them. This verifies Playwright mobile WebKit, not Safari on a physical iPhone; device toolbar, physical touch and an older Safari version remain outside the available hardware.

## Git publication

Publication uses the existing isolated worktree on `hotfix/mobile-css-20261205`. Before finalizing, that branch was advanced from `90239bd` to the current `origin/main`, `f16e3dc`, by a clean fast-forward. The two intervening backend commits were already published independently; they remain the base, and are not changes introduced by this hotfix. The hotfix diff contains only 22 frontend/documentation paths. In particular, the shared working tree's uncommitted `tests/integration/test_subscriptions_postgres.py` is excluded, and the original shared working tree is preserved.

Final publication verification reran typecheck, zero-warning ESLint and all **31 Vitest tests** in the isolated worktree. The production builder completed successfully. Full offline pytest on the current committed backend base passed **1,178 tests, 104 skipped**, with the existing Starlette deprecation warning; the skips require an isolated PostgreSQL test URL. Startup and the 288-module AST DAG passed without cycles or boundary violations. The tracked-file secret scan had zero findings; the explicit 22-path staged allowlist and secret/runtime-artifact checks passed, with no backend, Admin, infrastructure, credentials or generated files staged.

All **89 indexed frontend files** match the accepted frontend and the verification builder's source. Their canonical manifest SHA-256 is `9e492b287327a0134dcf0f857d400ab0b3fcd2eb384bfdc3af1f995a8f648d36` (sorted frontend paths, NUL, SHA-256 of each file, newline). Rebuilding that source with the existing Dockerfile and `/api/v1` public API base produced **43 static files whose contents match the running production image byte for byte**. Only the random Next.js BUILD_ID directory names were normalized for the three generated manifest paths; no file content was normalized or excluded. All 12 CSS/JavaScript assets referenced by the public page also match the running container, and public page/health/readiness return HTTP 200. BuildKit's original image record identifies an earlier Git revision because the hotfix was deployed from an uncommitted tree; the source and generated-artifact comparisons establish the actual correspondence without relying on that label.

Publication targets the hotfix branch followed by a non-forced fast-forward of remote `main`, after a fresh fetch, ancestry/conflict check and staged review. The shared local `main` checkout is intentionally left at its original commit with all pre-existing changes intact. No application source changes, service recreation, migration or provider/AI requests were needed during finalization. Verification manifests and logs remain outside Git under `/tmp/opencode/mobile-css-publication`.
