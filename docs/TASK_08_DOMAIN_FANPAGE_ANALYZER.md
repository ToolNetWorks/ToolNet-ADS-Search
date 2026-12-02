# TASK 08 — Domain & Fanpage Analyzer

## 1. Trạng thái tổng quan

- **Trạng thái**: **DONE OFFLINE** (test suite cục bộ và PostgreSQL 17 passed `804/804`, `0 skipped`; không phát sinh Alembic migration mới, tái sử dụng schema `6b3b8659c3af` đã nghiệm thu trên Neon).
- **Baseline kế thừa**: commit `ff7b17a` (`769 passed, 0 skipped`, TASK 07 DONE — Neon schema verified tại `6b3b8659c3af`, Roadmap `6/19`).
- **Phạm vi thực hiện**: Backend Domain & Fanpage Analyzer, Related Ads, chuẩn hóa domain/PSL offline, mở rộng repository truy vấn fail-closed theo `SourcePolicyRegistry`, và tích hợp bộ lọc `page_name` / `domain` (`exact` / `fuzzy`) vào Local Search.
- **Ngoài phạm vi (không thực hiện)**: Không chỉnh Neon database, không tạo migration mới, không gọi live API/Gateway/ToolzerHub/RapidAPI/SerpApi, không gọi AI Vision, không sửa frontend/admin, không triển khai TASK 09.

---

## 2. Kiến trúc và module đã triển khai

Tuân thủ Modular Monolith (`API → Services → Repositories → DB`), Guard Clauses / Early Return và giữ ranh giới phụ thuộc một chiều:

1. **Offline PSL & chuẩn hóa Domain (`backend/app/utils/`)**:
   - `backend/app/utils/public_suffix_icann.txt`: snapshot ICANN Public Suffix List offline (`6,883` rule, `77,202` bytes).
   - `backend/app/utils/domain_normalization.py`: module dùng chung cung cấp `NormalizedDomainTarget`, `resolve_registrable_domain`, `is_excluded_product_domain`, `inspect_domain_or_url_input`, `parse_domain_or_url_input`, `normalize_product_domain`, `normalize_domain_search_fragment`.
   - `backend/app/services/collector/deduplication.py`: ủy quyền `normalize_product_domain` về `backend.app.utils.domain_normalization`, giữ tương thích import/API hiện có của Collector.

2. **Shared Duplicate Version & Analytics Core (`backend/app/models/`, `backend/app/services/analytics/`)**:
   - `backend/app/models/duplicate.py`: định nghĩa `DUPLICATE_ALGORITHM_VERSION = "creative-dup-v1.0"` để `services/search/local.py` và `repositories/ad_search.py` dùng chung mà không tạo import vòng ngược vào `services/analytics/`.
   - `backend/app/services/analytics/exceptions.py`, `schemas.py`, `related.py`, `__init__.py`: định nghĩa hierarchy exception sạch (tránh import cycle qua `__init__.py`), `ObservedAdStatistics`, `RelationReason`, `RelatedAdItem`, `RelatedAdsPage`, và `RelatedAdsService` (`related_by_fanpage`, `related_by_domain`, `related_by_creative_group`).

3. **Fanpage Analyzer (`backend/app/services/analytics/fanpage/`)**:
   - `__init__.py`, `exceptions.py`, `parser.py`, `schemas.py`, `service.py`: `FanpageAnalyzerService`, `FanpageNotFoundError` và bộ parser URL/ID/tên Facebook Fanpage chạy hoàn toàn offline.
   - Hỗ trợ tìm theo:
     - `page_id` dạng chuỗi (bảo toàn số `0` ở đầu).
     - URL Facebook Fanpage offline (không mở kết nối mạng).
     - Tên tiếng Việt có dấu / không dấu và tìm gần đúng qua FTS/trigram của bảng `fanpages`.
   - Danh tính định danh chặt theo `(platform, page_id)`: **không gộp hai Fanpage chỉ vì trùng tên**, và không suy đoán followers, likes hoặc ngày thành lập Fanpage khi không có căn cứ quan sát.

4. **Domain Analyzer (`backend/app/services/analytics/domain/`)**:
   - `__init__.py`, `exceptions.py`, `schemas.py`, `service.py`: `DomainAnalyzerService`.
   - Hỗ trợ bare domain, subdomain, landing URL, website URL; xử lý `www.`, HTTP/HTTPS, IDNA, suffix đa cấp (`.com.vn`, `.co.uk`, ...), loại bỏ query string/tracking parameters, từ chối URL không hợp lệ và loại trừ domain mạng xã hội/shortener/tracking (`DOMAIN_EXCLUSIONS`, `url_safety`).
   - Yêu cầu `is_verified = True` kết hợp chứng cứ quảng cáo hợp lệ; **không khẳng định các Fanpage dùng chung domain có cùng chủ sở hữu**.

5. **Repository Layer & Fail-closed Source Policy (`backend/app/repositories/`)**:
   - `fanpages.py`: `get_authorized_by_page_id`, `find_authorized_by_url_candidates`, `search_authorized_fanpages`, `get_fanpage_statistics_batch`.
   - `domains.py`: `search_authorized_domains`, `get_authorized_registrable_domains_for_advertisement`.
   - `advertisements.py`: `get_authorized_page_identity`.
   - `duplicates.py`: `get_authorized_group_id_for_advertisement`.
   - Toàn bộ metadata Fanpage, liên kết Domain, landing URL, thống kê quan sát, Creative Group và Related Ads đều fail-closed theo `SourcePolicyRegistry`: dữ liệu hết hạn, bị thu hồi (`revoked`) hoặc trộn nguồn không hợp lệ đều bị ẩn.
   - Thống kê chống đếm trùng đa provider theo identity quảng cáo; tách biệt `active`, `stopped` (`inactive`/`paused`), `unknown`, và chỉ tính `new_ads_5d` dựa trên `start_date` thực tế (không dùng `first_seen_at`).

6. **Tích hợp Local Search (`backend/app/services/search/`, `backend/app/repositories/ad_search.py`)**:
   - `local_schemas.py`, `local.py`, `ad_search.py`: hỗ trợ bộ lọc `page_id`, `page_name`, `domain` với `domain_match_mode` (`"exact" | "fuzzy"`), `verified_domains_any`, `exclude_advertisement_id` kết hợp với các filter hiện có.
   - Bảo toàn contract hiện tại và keyset cursor `local.v1`; DB rỗng trả kết quả rỗng hợp lệ, không fallback DEMO/live Gateway.

7. **Kiểm thử (`tests/`)**:
   - `tests/unit/test_domain_fanpage_analytics.py` và `tests/integration/test_domain_fanpage_postgres.py`: bổ sung **35** unit và integration test mới trên PostgreSQL 17 cục bộ (ID giữ số 0 đầu, tiếng Việt có/không dấu, trùng tên không gộp, PSL `.com.vn`/`.co.uk`/IDNA/`www.`/tracking/domain bị loại trừ, domain chưa verify, chống đếm trùng đa provider, quy tắc `new_ads_5d` thiếu `start_date`, fail-closed khi thu hồi hoặc trộn nguồn, Related Ads `same_fanpage` / `same_verified_domain` / `same_creative_group`, Local Search filter kết hợp, benchmark & `EXPLAIN ANALYZE`).

---

## 3. Cơ sở dữ liệu & Index sử dụng

- **Không thêm migration mới**: tái sử dụng hoàn toàn schema tại revision `6b3b8659c3af` (đã áp dụng và xác minh trên Neon ở TASK 07):
  - `fanpages`: unique `(platform, page_id)`, GIN FTS (`ix_fanpages_page_name_fts`) và trigram.
  - `domains`: unique `hostname`, B-tree verified registrable domain (`ix_domains_verified_registrable`) và partial GIN trigram.
  - `advertisement_domains`, `advertisements`, `creative_group_members`.
- Trong kiểm thử `EXPLAIN ANALYZE` trên PostgreSQL 17 cục bộ, truy vấn xác nhận sử dụng `ix_domains_verified_registrable` và `ix_fanpages_page_name_fts`.

---

## 4. Kết quả kiểm thử & kiểm tra tĩnh đã chạy

Tất cả kiểm tra tĩnh và full test suite dưới đây được chạy **sau lần chỉnh sửa code/test cuối cùng** trên môi trường offline + PostgreSQL 17 cục bộ (`toolnet_ads_search_test`):

- **Ruff** (`.venv/bin/ruff check backend tests migrations`): `All checks passed!`
- **Mypy** (`.venv/bin/mypy --follow-imports=silent backend tests/unit/test_domain_fanpage_analytics.py tests/integration/test_domain_fanpage_postgres.py`): `Success: no issues found in 152 source files`
- **Alembic offline check** (`alembic current && alembic check` trên PG 17 cục bộ): `6b3b8659c3af (head)` | `No new upgrade operations detected.`
- **Offline import + reverse subprocess + `create_app()` + AST boundary check** (chặn `socket`): `VERIFICATION_STATIC_OK modules=149 violations=0`
- **Diff hygiene** (`git diff --check`): exit `0`
- **Full Pytest Suite** (`.venv/bin/pytest -q` với PG 17 cục bộ): **`804 passed, 1 warning in 70.48s (0:01:10)`**, **`0 skipped`** (`769` test nền + `35` test mới; 1 warning `StarletteDeprecationWarning` có sẵn từ trước).
- **Benchmark PostgreSQL 17 có mục tiêu** (`test_pg_analytics_benchmark_and_explain_indexes` với `240` ads / `24` Fanpages / `24` Domains, chạy trước khi bổ sung thêm 1 assertion `FanpageNotFoundError` trong `test_pg_domain_psl_unverified_multiprovider_and_revocation`, và `test_pg_analytics_benchmark_and_explain_indexes` tiếp tục pass nguyên trạng trong lần chạy `804 passed` cuối): `BENCHMARK_TASK08_PG17 fp_queries=5 fp_ms=92.19 dom_queries=5 dom_ms=94.57`.

---

## 5. Giới hạn còn lại

- Toàn bộ Domain Analyzer, Fanpage Analyzer, Related Ads và Local Search tích hợp mới được kiểm chứng offline với fixture và PostgreSQL 17 cục bộ; **chưa kiểm chứng với dữ liệu thu thập live** từ Gateway/Provider bên ngoài.
- Chưa kết nối UI Customer Frontend hoặc Admin cho màn hình phân tích Domain/Fanpage (thuộc các task sau).
- Chưa thực hiện đồng bộ/smoke test Neon thêm vì TASK 08 không phát sinh migration mới (`6b3b8659c3af` không đổi).
