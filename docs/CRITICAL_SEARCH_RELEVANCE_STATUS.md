# Critical Search Relevance — in progress

## Production keyword acceptance, 2026-12-03

For “Váy body nữ” in VN, the Gateway exhausted its previous UTC daily allowance of 20 before dispatch. Render deploy `dep-dc8n4k4ipgvc73c98v50` raised the operational ceiling to 35. One browser submission then reached the Gateway on a cache miss. SerpApi and ToolzerHub returned HTTP 200 under one request ID. The unified page contained ten distinct ads. Search returned zero in 23.3 seconds. The featured dress listing included “Váy body” next to its purchase link at character offset 88 and “nữ” at offset 494. The existing 200-character check dropped it.

Search now admits one later query term when the other terms form a multiword phrase in the title, opening copy or description. All terms must still match with the existing Vietnamese accent rules. The nine other candidates failed the product check, including a bag ad mentioning a dress as an outfit suggestion. The corrected public website replayed the original charged submission from Gateway cache in 8.8 seconds. The Search API and Chromium both returned one distinct ad, Library ID `1440685301449255`. Collector persisted its permitted ToolzerHub source record. Search displayed the unified data. FREE usage was 0 before the LIVE submission, 1 afterwards and 1 after replay.

The text relevance scorer and exact-phrase check now retain Vietnamese diacritics when the query contains them, with NFC normalization. Unaccented queries retain the existing folded behavior. The focused offline relevance suite passed (24 tests), including Dép/đẹp, Bán/bàn, Sữa/sửa and Đá/da.

This change alone does not fix search: local SQL candidates still use folded fields and SQL relevance, and the result path does not yet reliably filter unrelated candidates. Gateway results, local sufficiency, error propagation, media attribution, analytics, responsive layout, and end-to-end acceptance remain to be investigated and corrected. No live Gateway calls, credit usage, Neon writes, deployment or production acceptance were performed. The five requested live-search counts and actual credit usage are unavailable.

## Follow-up investigation (not deployed)

Local SQL now gives a bonus to original-text matches; the local path filters candidates before its freshness and coverage assessment, and Mode A receives only Gateway ads passing a conservative text check. This is incomplete: token matches can still be unrelated products, and filtering after SQL pagination can omit relevant results. The mobile search grid now stays single-column below the medium breakpoint. Changes remain uncommitted and undeployed.

Real Gateway diagnostic: `Dép`, page size 10, returned 10 records on a cache miss; all were unrelated. `dép nam` returned 10 with no `dép` token. `giày dép` returned 10, one with `dép` in the copy, but it advertised laundry bleach and mentioned shoes only as a use case. These three cache misses were direct diagnostics, not website acceptance, and bypassed the application's daily request counter (configured limit 2); actual provider credit usage is unavailable. Two preceding invalid page-size 20 requests returned HTTP 422. One additional `giày dép` request was a cache hit. No diagnostic records were ingested.

Read-only Neon check: 7 ads, none with impressions; 8 history snapshots across 7 ads. The 275-media ad has 275 distinct stored media URLs and its observation records 275 creatives. This does not establish source attribution; original per-ad evidence is needed before correction. No media or Neon data was changed.

Additional read-only counts: 20 benchmark records, 7 score records, 0 metric-evidence records and 0 metric-estimate records. Their existence does not establish that benchmarks apply to these ads. Targeted checks: relevance/freshness 35 passed; search service/orchestration/customer 70 passed; frontend TypeScript check passed. Website and mobile browser acceptance have not been performed.

## Further investigation

The Gateway provider metadata advertises ToolzerHub, SerpApi, and Meta Official, but the current source policy authorizes storage only for ToolzerHub. No alternate-provider search was attempted: the prior three direct cache-miss searches already bypassed the configured two-request daily application budget. The local SQL candidate path now applies an NFC-aware accented token predicate before pagination, in addition to the existing conservative post-filter; a read-only real Neon query for `Dép` returned zero results. The customer orchestration now preserves Gateway request/cache metadata after its tracking refresh. Eleven targeted orchestration/customer tests and scoped Ruff passed. Product-context validation remains heuristic; no website deployment or acceptance is claimed.

## Gateway ownership correction

The actual Gateway contract supports `provider=auto`; keyword orchestration now sends that value and accepts a normalized response identifying the selected actual provider. Collector still checks storage rights for the actual source; only ToolzerHub currently has a verified policy. The Gateway advertises SerpApi and Meta Official, but their storage rights remain unverified. The change is undeployed and not live-accepted. The Gateway ToolzerHub adapter sends the keyword as `q`; existing evidence does not establish why upstream returned unrelated ads, so no speculative Gateway modification was made. One focused offline auto-contract test passed.
