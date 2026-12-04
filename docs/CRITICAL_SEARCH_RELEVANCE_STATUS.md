# Critical Search Relevance — in progress

## Vietnamese wallet search on 2026-12-03

The Search backend returned HTTP 200 at 15:48:25 and 15:50:09 UTC. Search history recorded both submissions as empty. A scoped cache-only replay of the broad VN search for “Ví da” with all activity statuses returned the same 30 IDs as unified cache entry 201. The generic history replay template records the default active status. The active-only cache lookup missed. Render returned no HTTP log entries for the incident interval. The Gateway usage ledger contained zero provider dispatches from 15:44 through 15:55 UTC.

The cached source pages were created under Gateway request `affe6656c4e44ac88637d6c37fc48a61` at 13:51 UTC. SerpApi returned HTTP 200 and 30 normalized IDs in entry 198. ToolzerHub returned HTTP 200 and 10 normalized IDs in entry 200. The ten IDs also appeared on the primary page. Each source recorded zero skipped and zero duplicate items. The unified response contained the 30 primary IDs and a continuation cursor. There were zero wallet offers after the Search filter. Phone cases, skin care and other unrelated offers explain the exclusions. Only normalized pages were retained. Byte-level upstream HTTP bodies could not be recovered from the Gateway.

The old paid path requested the same unified cache identity again and stopped after one page. The customer path now probes a bounded set of quoted searches, product synonyms and the signed continuation through the Gateway. It returns the first cached page containing an eligible offer, or passes one untried query through the existing live admission checks. A cold broad cache miss can still use the original live query. A settled replay only reads cache. The customer’s original query controls ranking and exact matching. PostgreSQL candidates and the final filter include product-noun synonyms while retaining the material and other qualifiers. A differently accented source word such as “vì” cannot satisfy the product noun “ví”.

The incident's exact, synonym and continuation cache entries all missed during verification. No advertising provider was called to obtain an acceptance result. Supplemental sources and per-job reservation remain the responsibility of the Gateway. On the traced page the supplemental source had zero additional IDs.

## Production keyword acceptance, 2026-12-03

At 13:55 UTC an authenticated cache-only read from the Search backend credential returned HTTP 200, a cache hit, ten results and no Gateway error code. The Render environment for live deploy `dep-dc8n5ouq1p3s738kkmig` reported `DAILY_REQUEST_LIMIT=35`, `MAX_REQUESTS_PER_JOB=100`, a 90-second provider timeout, LIVE enabled and paid overage disabled. The earlier incident snapshot and the committed Render manifest specified 3 requests per job. Application access logging was disabled on Render. The five original failed customer submissions appear in Search history. The Gateway ledger and the quota guard identify the exhausted daily limit, which maps to HTTP 429 `QUOTA_EXCEEDED`. The original HTTP error bodies were unavailable.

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

## Final Search Relevance Fix — offline replay, 2026-12-05

This section supersedes prior “incomplete/undeployed” search-filter status for the current Search relevance implementation; its historical observations above remain as dated evidence. The fix changes only ADS Search relevance/local candidate handling. It does not change Crawl Ads HTTP, ToolNet ADS API, UI, Neon schema, provider configuration or request budget.

### Implementation and regressions

- Search relevance now reads full title/body/description/CTA, creative captions/text, and every creative variant. It does not require a caption. Local Search also scores hydrated variants and retrieves authorized, unexpired variant text in its existing SQL page query.
- NFC/NFD and Vietnamese accented/unaccented product text match. Accent folding remains sensitive when both compared words have conflicting diacritics (e.g. “dép” versus “đẹp”). Product phrase evidence ranks above free-standing query tokens; styling, compatibility, gifting, carrying and compatibility-list contexts do not establish the offered product.
- Regression covers “Áo Thun Cổ Tròn Logo Yamaha” in a DCO card, jogger copy that only suggests áo thun, unrelated Shopee DCO products, accented-query/unaccented-source text, absent caption, full body/CTA, database candidate retrieval and post-filtering under source grants.

### Replay of previously collected live source data

The archived Crawl Ads pages contain 10 returned ads each for five queries (50 total), captured on 2026-12-04. Replay is offline and reuses the previous raw payloads; it made **0 fresh provider requests**. An operator reviewed each returned title/body and the actual variant titles/descriptions to label an offer relevant only when the requested product was being sold.

| Query | Source returned / source total | Old filter | Relevant offers in returned 10 | New filter | Attribution |
|---|---:|---:|---:|---:|---|
| Áo thun | 10 / 22,234 | 0 | 2 | 2 | Internal false negatives fixed: Yamaha T-shirt and Good-T T-shirt existed only in creative variants. Eight other source items lacked an áo thun offer. |
| Quần jean | 10 / 13,046 | 3 | 4 | 4 | One DCO product variant was missed before. Four are direct jean/jeans/quần-bò offers; accessory button and hanger mentions are excluded. Six source items are unrelated. |
| Mỹ phẩm | 10 / 50,001 | 1 | 4 | 4 | Old result was an unrelated cabinet lock (internal false positive). New results are four actual cosmetic/skincare offers; six source items are outside the offer category. A brand tagline alone does not qualify. |
| Giày nam | 10 / 50,001 | 0 | 0 | 0 | All 10 returned source items were unrelated to men's shoes; no internal false-negative evidence in the captured page. |
| Nước hoa | 10 / 50,001 | 0 | 0 | 0 | All 10 returned source items were unrelated to perfume; no internal false-negative evidence in the captured page. |

Across the returned sample, source pages contained 10 manually relevant ads and 40 unrelated source results. The old filter retained 3 relevant and one irrelevant ad (3/4 precision, 3/10 recall); the new filter retained all 10 audited offers and no irrelevant ad in this sample (10/10 precision and recall). These are sample-specific results, not a claim about the full upstream totals. The 40 unrelated items originate in the source result pages; they must not be attributed to the internal filter. Conversely, the missed DCO items and old cabinet-lock inclusion were internal filter errors.

Offline verification (current workspace): **1273 passed, 1 deselected**, one existing Starlette/httpx deprecation warning, with the dedicated loopback PostgreSQL 17 test DB. The deselected unrelated AI-quota route test attempts to construct its active benchmark dependency from the ambient database configuration; the offline test guard correctly blocked a non-loopback Neon DNS lookup. A targeted local PostgreSQL 17 test verifies that a stored authorized DCO variant is found and that a jogger variant mentioning styling is still rejected, for keyword and exact modes. Ruff, scoped Mypy, `create_app()`, import-DAG and offline secret scan pass. Deployment and one bounded fresh LIVE probe are still pending.
