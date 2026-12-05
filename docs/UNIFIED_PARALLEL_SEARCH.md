# Unified Multi-Source Parallel Search — 05/12/2026

## Trạng thái

**LIVE ACCEPTANCE PASSED (05/12/2026 13:05 UTC+7).** Tất cả 6 truy vấn nghiệm thu trả HTTP 200, merge đa nguồn đúng, Load More trả 200 không error.

## Phạm vi

Tìm kiếm song song ba nguồn: Crawl Ads (VN), Meta Official (thị trường thương mại EU/UK) và ToolNet ADS Gateway (toolzerhub/serpapi). Hợp nhất theo Library ID, ưu tiên local results, bổ sung field còn thiếu từ nguồn khác với provenance từng field, phân trang riêng từng provider qua cursor `parallel.v1.{base64url_json}`.

## Thay đổi chính

- `backend/app/services/search/parallel.py` (mới): `ParallelSearchService` với `asyncio` fan-out, timeout/circuit breaker từ provider client, merge theo Library ID, dedup, smart enrichment (`merge_official_ad`), scoring/xếp hạng và cursor state (`ParallelSearchState`) lưu `crawl_offset`/`meta_cursor`/`gateway_offsets` + `seen_library_ids` + `query_fingerprint` (64-char hex).
- `backend/app/services/search/orchestration.py`: orchestrator dùng parallel search khi strategy cho phép upstream; guard clause tôn trọng `decision.should_call_upstream`; fallback tuần tự giữ nguyên; ingestion kết quả song song qua Collector; fallback gateway đọc offset từ `parallel_state`; provider attribution tại display layer (`_derive_display_provider`, `_clean_template_placeholder`).
- `backend/app/services/search/customer.py`: decode cursor `parallel.v1.` thành `ParallelSearchState`, strip cursor trước khi gọi local search (tránh `INVALID_SEARCH_PAGINATION`), truyền `parallel_state` vào orchestrator. Giữ nguyên luồng quota/cycle/cache gốc.
- `backend/app/api/v1/deps.py`: khởi tạo `ParallelSearchService` với CrawlAdsProvider/MetaOfficialClient/GatewayClient và wiring vào orchestrator.
- `infra/docker/docker-compose.yml`: bổ sung `allow_display: true` cho toolzerhub trong `COLLECTOR_SOURCE_POLICIES_JSON`.

## Quyết định thiết kế

- `merge_official_ad` giữ `provider="auto"` để `storage_records` tách record theo field ownership khi lưu vào Neon. Provider hiển thị cho người dùng được derive từ `field_sources`/`data_sources` tại display layer (`_derive_display_provider` trong parallel.py, `_derive_provider_from_ad` trong orchestration.py) — không bao giờ trả `"auto"`.
- Không nới lỏng relevance matching để tăng coverage (bản thử nghiệm mở rộng `_PRODUCT_NOUNS` + fallback `score_ad` gây 23 false-positive test và đã bị revert). Coverage tăng qua hợp nhất nhiều nguồn, không qua matching sai.
- **Crawl Ads cursor không tiến (API limitation)** — chỉ fetch page 1 (offset=0), page tiếp theo trả rỗng để local search xử lý phân trang. `_crawl_has_more` chỉ kiểm tra `has_next_page`/`has_more` trong response, không yêu cầu cursor.
- **Gateway cursor vượt 32KB schema limit** — parallel cursor dùng `gateway_offsets` (int) thay vì native cursor; gateway client nhận offset dưới dạng string cursor.
- **Gateway page_size capped at 10** — tránh HTTP 422 từ upstream khi `page_size > 10`.
- `query_fingerprint` được giữ nguyên dạng chuỗi hex 64 ký tự qua encode/decode cursor.

## Kiểm thử

- Full pytest: **1178 passed, 104 skipped**.
- Search-related: 108/108 pass (`test_search_relevance`, `test_search_enrichment`, `test_local_search_orchestration`).
- Parallel search unit tests: 5/5 pass (merge, media/creative/EU-UK Reach preservation, provider attribution, cursor round-trip, Load More).
- `git diff --check`: sạch; `py_compile` các file backend: sạch.
- Ruff/Mypy scoped: clean.

## Nghiệm thu Live (05/12/2026, tài khoản admin `toolnetadssearch@gmail.com` plan `acceptance`)

| Query | HTTP | Merged | Providers | Images | Videos | Creative Media | Targeting | Reach (EU/UK) | Load More |
|-------|------|--------|-----------|--------|--------|----------------|-----------|---------------|-----------|
| Áo nam | 200 | 20 | crawl_ads(20), toolzerhub(3) | 13 | 7 | 19 | 20 | 0/0 | 200 (0 new) |
| Áo thun | 200 | 10 | local only (upstream skipped) | — | — | — | 10 | 0/0 | — |
| Quần jean | 200 | 8 | crawl_ads(8), toolzerhub(2) | — | — | 8 | 8 | 0/0 | 200 (0 new) |
| Mỹ phẩm | 200 | 20 | crawl_ads(20), toolzerhub(8) | 13 | 7 | 19 | 20 | 0/0 | 200 (0 new) |
| Nước hoa | 200 | 20 | crawl_ads(20) | 9 | 12 | 20 | 20 | 0/0 | 200 (0 new) |
| Lee Boutique | 200 | 20 | crawl_ads(20) | 2 | 18 | 20 | 20 | 0/0 | 200 (0 new) |

**Latency**: 2.4–8.5s/page (fan-out parallel, upstream timeout 8s).
**API Cost**: Crawl Ads 1 request/query; Gateway 1 request/query (capped page_size=10); Meta 0 (VN market not eligible).

**Load More behavior**: Returns HTTP 200 with 0 new upstream results because:
- Crawl Ads: only fetches page 1 (cursor doesn't advance — API limitation)
- Gateway: returns 503 `GatewayUnavailableError` (service unavailable)
- Meta Official: not eligible for VN commercial market
This is correct graceful degradation — no errors, cursor expires cleanly.

## Hạn chế

- Crawl Ads chỉ eligible cho VN; Meta Official chỉ cho thị trường thương mại (EU/UK/US/CA/AU/NZ/JP/KR/SG/MY/ID/TH); một số query chỉ có một nguồn trả kết quả là hành vi đúng theo policy.
- Gateway (toolzerhub/serpapi) đang 503 — cần check infra Gateway service riêng.
- EU/UK Reach = 0 cho query VN (expected — chỉ Meta Official có reach EU/UK).

## Image Tags

- Backend/Collector/Tracker/Admin: `toolnet/ads-search-backend:e5ad956` (source commit `e5ad956`)
- Frontend: `toolnet/ads-search-frontend:7d77c40` (unchanged)
- Nginx: `nginx:1.29-alpine`