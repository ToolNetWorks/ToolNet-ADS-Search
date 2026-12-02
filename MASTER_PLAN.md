# ToolNet ADS Search — MASTER PLAN

Updated: 2026-12-02 (UTC+7) | Roadmap v0.3
Repository: ToolNetWorks/ToolNet-ADS-Search

## Mục tiêu

Nền tảng ADS Intelligence cho khách hàng thuê theo tháng: tìm quảng cáo Meta theo từ khóa, ảnh, video, Fanpage; phân tích creative, đối thủ, domain, lịch sử tăng trưởng, sản phẩm tiềm năng và xây dựng mẫu chiến dịch. Tham chiếu chức năng từ bốn ảnh ads-spy-tool.tech do người dùng gửi, không sao chép thương hiệu hoặc khẳng định biết công thức/nguồn dữ liệu của đối thủ.

## Kiến trúc

- ToolNet ADS API (Render, Neon riêng): provider, key pool, quota, cache, normalization. Gateway HTTPS, Internal API Key chỉ ở backend.
- ToolNet ADS Search (DEV VPS): search, vision, video, matching, collector, analytics, khách hàng, subscription và UI.
- Neon riêng cho ADS Search ở TASK 06; không dùng chung DB nghiệp vụ với gateway.
- Dự kiến Vercel cho website, VPS cho collector/worker; chọn hạ tầng backend khi kiểm chứng tài nguyên. Không mặc định thêm Turso, Cloudflare hay dịch vụ trả phí. R2 chỉ cân nhắc khi có quyền lưu media và nhu cầu thực tế.
- Thu thập theo nhu cầu trước, tích lũy dần dữ liệu được phép lưu, không quét hàng loạt mặc định. Tôn trọng điều khoản nguồn, quota và rate limit; các key chung subscription dùng chung quota.
- Local-first: ưu tiên Neon Database của ADS Search qua Search Engine hiện tại; ADS API Gateway chỉ bổ sung dữ liệu khi cần, được phép và còn cả hạn mức khách hàng lẫn quota nhà cung cấp. Keyword thông thường không cần AI; không mặc định triển khai Elasticsearch/OpenSearch.

## Roadmap 19 task

| Task | Module | Status | Đầu ra và tiêu chí nghiệm thu |
|---|---|---|---|
| 01 | Gateway Integration | DONE | Server-side gateway, schema chuẩn, cache/error, không retry POST/fallback trực tiếp. Báo cáo 27 tests pass, health/ready/providers OK. |
| 02 | Search Engine | DONE | Keyword/product/exact, Fanpage/detail, filters theo capability, relevance tiếng Việt, dedupe và cursor. 123 tests pass, coverage 98% theo báo cáo; fixture 10 ADS; commit 01250c6. |
| 03 | AI Product Recognition | DONE (offline) | JPEG/PNG/WebP, tối đa 10 MiB, 40M pixels, cạnh dài 1600 px, EXIF, SHA-256, OpenAI-compatible vision JSON, keywords và SearchQuery. Tối đa 1 AI request, không auto search. 179 tests pass, vision coverage 96%, scoped Ruff/Mypy pass; commit 6b78e8e. Chưa chọn/test model thật. |
| 04 | Video & Reels Analysis | IN PROGRESS — 04.1/04.2 DONE (offline); 04.3 framework offline, social sources BLOCKED | 04.1: service video local MP4/MOV/WebM, metadata/rotation, giới hạn bytes/duration/pixels, tối đa 12 frame ứng viên → 4 frame chất lượng/khác biệt, tái sử dụng Vision preprocessing; deadline/concurrency/cleanup, không gọi AI. Commit a30dcb7; báo cáo docs/TASK_04_1_VIDEO_PROCESSING.md. 04.2: dùng chung Vision client/schema/KeywordGenerator, 1–4 frame theo thời gian trong tối đa 1 request multimodal, budget tổng 10 MiB mặc định, kết quả metadata/keywords/SearchQuery, không auto-search; nghiệm thu offline 351 tests pass (74 mới), coverage Media/Vision 96%, scoped Ruff/Mypy pass. Commit 8458e5a; báo cáo docs/TASK_04_2_VIDEO_PRODUCT_RECOGNITION.md. 04.3: resolver/registry, grant backend, downloader streaming với DNS pinning/peer verification/redirect/cleanup, nối service 04.2; kiểm chứng bổ sung d124a54 sửa cancellation khi close và chặn IPv6 site-local, full pytest 524 passed/0 skipped, coverage Media/Vision 96%, scoped Ruff/Mypy pass; báo cáo docs/TASK_04_3_VIDEO_URL_ADAPTER.md. Facebook/Instagram/TikTok thiếu contract/quyền nên giữ interface disabled/BLOCKED; Direct/ADS media chỉ có protocol/schema offline, chưa đăng ký nguồn production. Không có nguồn LIVE VERIFIED; chưa đủ điều kiện đánh dấu TASK 04 tổng thể DONE. |
| 05 | Product Matching | DONE (offline) | Module matching nhận độc lập Keyword/SearchQuery, kết quả nhận diện ảnh hoặc video; chuẩn hóa profile, text/attribute/SHA-256/dHash, score 0–100 có weight/version/breakdown, contradiction, 5 classification, ranking và dedup theo provider + Library ID. Dùng quảng cáo/thuộc tính/hash caller đã có, không AI/Gateway/download/detail/alternative-keyword loop. Commit 8c956d6; báo cáo docs/TASK_05_PRODUCT_MATCHING.md. 77 test mới; regression liên quan 302 passed; full pytest cuối một lần 601 passed/0 skipped, matching coverage 99%, Media/Vision giữ 96%, scoped Ruff/Mypy pass (12 file Python). Chưa hiệu chuẩn dữ liệu thực, không DB/UI/live/deploy; TASK 04 vẫn IN PROGRESS. |
| 06 | ADS Database & Collector | IN PROGRESS — 06.1 DONE; 06.A DONE; 06.2 NEXT | 06.1 Database Foundation: 9 PostgreSQL tables, provenance/history schema, repositories and Alembic revision `188e470f575e`; local PostgreSQL 17 and dedicated Neon schema/migration verified with `alembic check` clean; full pytest 658 passed/0 skipped. Report: docs/TASK_06_1_DATABASE_FOUNDATION.md. 06.A Architecture Standardization: `ARCHITECTURE.md`, `AGENTS.md`, FastAPI Application Factory (`backend/app/main.py`), `api/error_handlers.py`, `utils/url_safety.py`, shared `schemas/{ads,search}.py`, `providers/vision/`, integration test reorganization and compatibility verification; Ruff 0 errors across `backend tests migrations`, Mypy 97 backend + 3 test files pass, 95 `backend.app.*` offline imports pass with 0 runtime cycles, full pytest 660 passed/0 skipped. Report: docs/TASK_06_A_ARCHITECTURE_STANDARDIZATION.md. Collector execution, local-first search, retention and workload validation remain for TASK 06.2 (NEXT). |
| 07 | ADS Duplicate Detection | TODO | Tách trùng Library ID, creative trùng và creative tương đồng; fingerprints khi được phép. Không coi số creative là số Ad Set/campaign thật. |
| 08 | Domain & Fanpage Analyzer | TODO | Chuẩn hóa registrable domain, nhóm ads theo domain/Fanpage, số đếm theo phạm vi quan sát; loại URL nền tảng/tracking không phù hợp. |
| 09 | ADS Tracking & Growth History | TODO | First seen, last seen, lịch sử trạng thái và nhóm creative; phân biệt ngày chạy công bố/ngày quét. Không suy ra stopped chỉ vì không thấy. |
| 10 | Burst Index & Scaling Score | TODO | Tín hiệu tăng trưởng từ snapshot theo cửa sổ thời gian, công thức versioned, mẫu số rõ ràng. Thiếu mốc => null; không coi là ROAS hoặc tăng ngân sách đã xác minh. |
| 11 | Spend & Reach Estimation | TODO | Chỉ ước tính với đầu vào có căn cứ, công thức/khoảng/đơn vị/nguồn/giả định rõ. Phân biệt dữ liệu gốc và mô hình; thiếu căn cứ => null, không bịa spend/reach/doanh thu. |
| 12 | Winning Product Discovery | TODO | Xếp hạng sản phẩm theo tín hiệu quan sát, số creative, thời gian chạy và tăng trưởng. Giải thích giới hạn, không bảo đảm có lãi. |
| 13 | Campaign Builder | TODO | Mẫu cấu trúc campaign, audience, creative và nội dung gợi ý có thể chỉnh; không khẳng định lấy được cấu hình riêng đối thủ, không tự chạy ADS. |
| 14 | Search History & Favorites | TODO | Lịch sử, lưu ADS, phân trang, xóa theo quyền, retention; không public trước khi có auth/tenant isolation. |
| 15 | User Management | TODO | Đăng ký/đăng nhập, admin/customer, session, tenant isolation, rate limit, quản lý dữ liệu cá nhân. |
| 16 | Subscription & Payment | TODO | Gói thuê tháng, entitlement server-side, hạn mức, webhook xác minh/idempotency, hết hạn/gia hạn. |
| 17 | Customer Dashboard | TODO | Responsive search theo keyword/ảnh/video, ADS detail, related ads, bộ lọc, analytics, favorites, winning products và campaign builder. |
| 18 | Admin Dashboard | TODO | Quản trị người dùng/gói/thanh toán/collector/chi phí/lỗi, audit, không hiển thị secret. |
| 19 | Production Deployment | TODO | CI/CD, migration, health/ready, bảo mật, quyền dữ liệu, kiểm thử tích hợp với ngân sách được duyệt, rollout/rollback. |

Tiến độ: **4/19** (TASK 01–03 và TASK 05 hoàn thành theo phạm vi đã nghiệm thu). **TASK 05 DONE OFFLINE** cho matching trên dữ liệu caller đã có; chưa có database/UI hoặc kiểm chứng matching trên dữ liệu thật. TASK 04 đang thực hiện: **04.1 và 04.2 hoàn thành offline**; **04.3 framework/protocol đã kiểm thử offline, adapter nguồn mạng xã hội BLOCKED** vì chưa xác minh contract/quyền backend. TASK 04.2 tạo keywords/SearchQuery qua một request nhiều ảnh, không gọi ADS Search hoặc model thật. URL/Reels chỉ nhận diện permalink; chưa có nguồn LIVE VERIFIED hoặc grant tải Direct/ADS CDN production. TASK 04 tổng thể vẫn IN PROGRESS. TASK 06 tổng thể IN PROGRESS: **06.1 Database Foundation DONE trong phạm vi đã nghiệm thu**, **06.A Architecture Standardization DONE**, **06.2 NEXT (chưa bắt đầu)**.

## Yêu cầu bổ sung v0.3 — Keyword Search & ADS Discovery

Các yêu cầu bổ sung dưới đây giữ trạng thái **CHƯA NGHIỆM THU**, ngoại trừ phạm vi service **TASK 05 đã nghiệm thu offline** được ghi rõ bên dưới. Giữ nguyên 19 TASK, số thứ tự và bằng chứng đã xác nhận trong bảng roadmap. TASK 02 DONE và TASK 03 DONE (offline) chỉ phản ánh phạm vi đã nghiệm thu trước đây; TASK 05 DONE (offline) cũng không có nghĩa các phần mở rộng, tích hợp database hoặc giao diện mới đã hoàn thành. Các mục dưới đây thuộc TASK hiện có, không tạo TASK cấp cao thứ 20.

### Ba phương thức tìm kiếm độc lập

| Phương thức | Yêu cầu nghiệp vụ | TASK phụ trách và phụ thuộc |
|---|---|---|
| Keyword | Tìm theo tên sản phẩm, từ khóa quảng cáo, tên thương hiệu, tên Fanpage, nội dung bài quảng cáo; hỗ trợ tìm chính xác và tiếng Việt có dấu/không dấu. Ví dụ: “Dép”, “Dép nam”, “Thịt trâu gác bếp” hoặc tên Fanpage. Không bắt buộc AI cho tìm kiếm từ khóa thông thường. | TASK 02; TASK 06 cho tìm kiếm local; TASK 08 cho liên kết Fanpage. |
| Image | Upload ảnh sản phẩm → AI nhận diện → đề xuất từ khóa → tìm quảng cáo có sản phẩm tương đồng bằng Search Engine hiện tại và Product Matching. | Tái sử dụng TASK 03; phụ thuộc TASK 02, 05, 06; upload/UI ở TASK 17, auth/hạn mức ở TASK 15–16. |
| Video / URL | Upload video quảng cáo hoặc nhập URL Facebook Reels, TikTok hay nguồn được hỗ trợ hợp lệ → phân tích sản phẩm từ video → tìm quảng cáo liên quan bằng Search Engine hiện tại. | TASK 04.1 → 04.2 → 04.3/adapter URL theo roadmap; kết quả dùng TASK 02, 05, 06; UI ở TASK 17. |

- Keyword hoạt động độc lập với dịch vụ AI; lỗi/cấu hình thiếu của Image hoặc Video không chặn Keyword. Image và Video cũng không bắt buộc chạy qua phương thức còn lại. Upload ảnh và upload video không bắt buộc có URL; URL chỉ nhận qua adapter có quyền truy cập và contract đã xác minh, bảo vệ SSRF, không vượt hạn chế nguồn.
- Cả ba phương thức dùng chung contract truy vấn, filter, phân trang, provenance, quyền truy cập và Search Engine; không tạo engine riêng cho từng phương thức. Nhận diện chỉ tạo gợi ý/SearchQuery, không tự chạy hàng loạt keyword hoặc provider.
- **Nghiệm thu:** kiểm thử riêng từng đường vào và khả năng dùng chung engine; Keyword không phát sinh AI request; URL không được hỗ trợ bị từ chối rõ ràng, không ngầm tải từ nguồn khác. Chưa coi mock/offline là xác nhận hỗ trợ nguồn hoặc model thật.

### Contract chung — bộ lọc nâng cao và sắp xếp

Yêu cầu contract thuộc TASK 02; lưu trữ/index/điều phối ở TASK 06; tín hiệu được bổ sung tại TASK 07–11; UI ở TASK 17; quyền sử dụng ở TASK 16 và cấu hình ở TASK 18. Phạm vi lọc nội bộ chỉ bao gồm dữ liệu được phép truy cập và đã tích lũy, không đại diện toàn bộ Meta Ads Library.

| Bộ lọc cần hỗ trợ | Nguồn dữ liệu / xử lý nội bộ | Khả năng gửi upstream |
|---|---|---|
| Quốc gia | Metadata có nguồn/phạm vi rõ; TASK 06. | Profile ToolzerHub hiện đã xác nhận country; nguồn khác phải xác minh. |
| Ngôn ngữ | Ngôn ngữ được cung cấp hoặc suy luận có nhãn; TASK 06. | Chưa xác minh, không tự gửi hoặc coi là được hỗ trợ. |
| Danh mục sản phẩm | Danh mục và nguồn phân loại; TASK 05–06. | Chưa xác minh. |
| Nền tảng Facebook, Instagram, Messenger, Threads | Metadata platforms; TASK 06; thiếu dữ liệu giữ Unknown. | Có field response chưa đồng nghĩa có filter request; cần xác minh. |
| Loại quảng cáo ảnh / video | Media chuẩn hóa; TASK 06. | Profile ToolzerHub hiện đã xác nhận image/video. |
| Active / Paused / Unknown | Contract trạng thái chuẩn hóa, giữ trạng thái nguồn; TASK 06, 09. | Profile hiện có active/inactive/all; không đồng nhất inactive với Paused nếu chưa đủ căn cứ, Unknown không bị ép sang inactive. |
| Ngày bắt đầu chạy | Start date từ nguồn có căn cứ; TASK 06, 09. | Chưa xác minh khả năng lọc khoảng ngày. |
| Ngày kết thúc | End date từ nguồn; TASK 06, 09; chưa biết giữ null. | Chưa xác minh. |
| Số ngày chạy | Dẫn xuất từ thời gian chạy có căn cứ và mốc tính rõ; TASK 09. | Chưa xác minh. |
| Fanpage | Page ID/tên đã chuẩn hóa; TASK 08. | Thao tác PageAdsQuery đã có, chưa đồng nghĩa kết hợp được mọi filter của keyword search. |
| Domain | Registrable domain của landing page hợp lệ; TASK 08. | Chưa xác minh. |
| Số creative trùng hoặc tương đồng | Số đếm quan sát và phương pháp nhóm; TASK 07. | Tính/lọc nội bộ; không giả định upstream hỗ trợ. |
| Chi tiêu ước tính | Giá trị/khoảng, đơn vị, phương pháp, nguồn; TASK 11. | Tính/lọc nội bộ; chỉ gửi upstream nếu contract được xác minh sau này. |
| Lượt tiếp cận ước tính | Giá trị/khoảng và căn cứ; TASK 11. | Tính/lọc nội bộ; không giả định upstream hỗ trợ. |
| Impressions nếu nguồn cung cấp | Dữ liệu gốc/khoảng do nguồn cung cấp; TASK 06, 11. | Field response đã có; khả năng lọc upstream chưa xác minh. |
| Burst Index | Chỉ số có version và cửa sổ quan sát; TASK 09–10. | Tính/lọc nội bộ. |
| Scaling Score | Điểm có version và đủ lịch sử; TASK 09–10. | Tính/lọc nội bộ. |

- Hỗ trợ kết hợp nhiều filter cùng lúc theo điều kiện giao nhau. Capability phải xác định theo provider và operation; tách rõ filter upstream, filter chỉ áp dụng trên database, và filter chưa thể thực hiện. Các giá trị/profile hiện đã xác minh chỉ là bằng chứng offline theo TASK 02.
- Không âm thầm bỏ filter, đổi giá trị hoặc thay provider để có kết quả. Filter nội bộ chỉ được áp dụng khi có dữ liệu/trường tương ứng; trường hợp chưa hỗ trợ phải báo lỗi/giới hạn rõ. Nếu bổ sung từ upstream rồi lọc local, phải nêu phạm vi trang đã thu thập; không quét thêm trang ngầm để bù kết quả.
- Với trường còn thiếu, không dùng số 0 giả để lọc. Quy định rõ điều kiện lọc loại bỏ dữ liệu chưa xác định hay người dùng chủ động chọn nhóm Unknown; không suy luận Paused từ việc quảng cáo biến mất khỏi một lần quét.
- **Các tiêu chí sắp xếp:** mới xuất bản nhất; cũ nhất; liên quan nhất; thời gian chạy dài nhất; nhiều creative tương đồng nhất; chi tiêu ước tính cao nhất; lượt tiếp cận ước tính cao nhất; tăng trưởng nhanh nhất; Scaling Score cao nhất. Cho phép tăng dần/giảm dần cho từng trường; mới nhất/cũ nhất là hai preset của ngày xuất bản đã biết.
- Ngày xuất bản, ngày bắt đầu chạy và first seen là các mốc khác nhau; thiếu ngày xuất bản không tự thay bằng first seen. Sort tăng trưởng phải công bố chỉ số/cửa sổ; sort metric dạng khoảng phải công bố khóa so sánh và đơn vị, không tự chọn giá trị có lợi.
- Dữ liệu chưa xác định tách nhóm ở cuối cho cả hai chiều sort và hiển thị “Chưa đủ dữ liệu”; thêm khóa phụ ổn định để phân trang. Relevance chỉ có khi có truy vấn; tab thư viện trống query không tự gán relevance. Không tuyên bố xếp hạng toàn kho từ một trang upstream.
- **Nghiệm thu:** kết hợp filter upstream và local; filter không tương thích bị báo rõ trước lời gọi không hợp lệ; kiểm tra Active/Paused/Unknown, null, khoảng metric và cả hai chiều sort. Phân trang giữ đúng query/filter/sort/phạm vi, không lặp hoặc bỏ kết quả vì thứ tự không ổn định trên cùng snapshot; mở rộng capability phải có bằng chứng contract.

### TASK 02 — Keyword Search: phần mở rộng chưa nghiệm thu

- **Yêu cầu:** mở rộng tìm kiếm vào tên sản phẩm, keyword quảng cáo, thương hiệu, tên Fanpage và nội dung quảng cáo trên dữ liệu nội bộ; giữ Unicode gốc để hiển thị, chuẩn hóa truy vấn tiếng Việt có dấu/không dấu, khoảng trắng và chữ hoa/thường. Exact match giữ thứ tự và ranh giới từ, không nối các field để tạo khớp giả.
- **Yêu cầu:** chỉ submit mới thực hiện tìm kiếm; gõ từng ký tự không gọi upstream. Tái sử dụng SearchQuery/SearchService, relevance và cursor hiện tại; mở rộng contract filter/sort ở trên và trả metadata nguồn, phạm vi, độ mới, giới hạn coverage.
- **Nghiệm thu:** “Dép”/“dep”, “Dép nam”/“dep nam”, “Thịt trâu gác bếp”/“thit trau gac bep”, thương hiệu và tên Fanpage trả đúng dữ liệu mẫu liên quan; exact không khớp sai ranh giới/thứ tự. Keyword vẫn chạy khi AI tắt; truy vấn chưa submit không phát sinh request tìm kiếm.
- **Phụ thuộc:** giữ baseline TASK 01–02 đã nghiệm thu; tìm kiếm toàn tập local và index cần TASK 06; Fanpage/domain cần TASK 08; filter/sort theo creative, lịch sử và metric cần TASK 07–11; kiểm soát truy cập/hạn mức ở TASK 15–16. Đây là phần tích hợp theo các TASK sau, không đổi TASK 02 DONE thành xác nhận hoàn thành yêu cầu mới và không chen trước TASK 04.2.

### TASK 05 — Product Matching

- **Yêu cầu:** kết hợp tín hiệu sản phẩm từ văn bản, ảnh và frame video; kết quả Image/Video có thể tìm quảng cáo chứa sản phẩm tương đồng qua Search Engine hiện tại. Phân biệt cùng sản phẩm, tương đồng và chưa xác định; danh mục sản phẩm có nguồn, mức tin cậy/giới hạn rõ, không tự xác nhận brand/model thiếu bằng chứng.
- **Nghiệm thu:** cùng sản phẩm và sản phẩm khác nhau có thứ hạng giải thích được; thông tin thiếu trả chưa xác định; không tự sinh vòng gọi nhiều keyword/provider hoặc AI cho mỗi card. Matching sản phẩm không bị coi là creative trùng hay bằng chứng cùng campaign.
- **Phụ thuộc:** TASK 02–04 cho truy vấn/nhận diện; TASK 06 cho lưu/index khi đến giai đoạn DB; phối hợp TASK 07 cho nhóm creative, TASK 12 cho khám phá. Có thể nghiệm thu service bằng fixture trước DB, không tuyên bố tích hợp production đã xong.
- **Đã nghiệm thu offline:** commit 8c956d6, service nhận độc lập keyword/kết quả ảnh/kết quả video và quảng cáo hiện có; 5 classification, công thức `product-match-v1.0`, tín hiệu nullable, contradiction/cap, ranking ổn định và dedup record theo provider + Library ID. Không suy diễn thuộc tính từ Fanpage/media URL hoặc extra field chưa có contract; không coi trùng từ khóa/ảnh là cùng sản phẩm, không gộp creative/campaign. Dữ liệu thật, semantic taxonomy, tích hợp DB/UI và độ chính xác production chưa nghiệm thu; báo cáo docs/TASK_05_PRODUCT_MATCHING.md.

### TASK 06 — Local-first Search, ADS Database & Collector

Luồng bắt buộc cho Keyword; truy vấn từ Image/Video cũng dùng chung đường tìm kiếm sau nhận diện:

```text
Keyword
→ Normalize Query
→ Search Local Database
→ Relevance Ranking
→ Kiểm tra độ mới và độ đầy đủ dữ liệu
→ ADS API Gateway nếu thực sự cần thiết và còn quota
→ Normalize
→ Upsert Database
→ Deduplicate
→ Return Results
```

- **Yêu cầu:** ưu tiên Neon Database riêng của ADS Search; đánh giá PostgreSQL Full Text Search, `pg_trgm` và `unaccent` cho tiếng Việt, exact, tên Fanpage/brand và truy vấn ngắn. Ghi phương án index, khả năng extension, chất lượng relevance và bằng chứng truy vấn/hiệu năng trước khi chọn; xây dựng index tìm kiếm tiếng Việt theo phương án được chọn, không mặc định thêm Elasticsearch/OpenSearch.
- **Yêu cầu:** chính sách freshness/completeness phải cấu hình được, có lý do gọi upstream theo query/filter/phạm vi; không chỉ vì khách vừa mở website hoặc dữ liệu có ít item. Local đủ mới/đủ dữ liệu trả ngay. Chỉ bổ sung qua gateway khi chính sách cho phép, còn entitlement/hạn mức khách hàng và quota thực của provider; không bypass gateway hoặc tự đổi provider.
- **Yêu cầu:** chuẩn hóa, upsert idempotent, khóa nhận dạng và dedupe trước trả kết quả; xếp hạng/lọc lại tập kết quả hợp lệ sau bổ sung. Chống request trùng đang chạy bằng fingerprint gồm truy vấn chuẩn hóa, filter, sort, cursor và phạm vi quyền truy cập; không trộn dữ liệu giữa tenant, không tính phí/lượt nhiều lần cho cùng thao tác idempotent.
- **Yêu cầu:** collector theo nhu cầu và budget; chỉ lấy trang tiếp khi người dùng/quy trình được phép thực sự yêu cầu. Không gọi upstream theo từng ký tự, không tự quét toàn bộ Fanpage khi mở một ADS; mở detail không kéo theo quét related/Fanpage hàng loạt.
- **Yêu cầu:** tích lũy dữ liệu được phép lưu phục vụ lần tìm sau; provenance gồm provider/nguồn, phạm vi truy vấn, thời điểm thu thập/cập nhật, mốc ngày từ nguồn và observation. Có retention/quyền sử dụng và giới hạn lưu media; không coi quyền xem URL là quyền sao chép media vĩnh viễn.
- **Thư viện mặc định:** khách truy cập thấy ngay quảng cáo mới nhất từ database nội bộ trong phạm vi được phép, không cần keyword. Dùng ngày xuất bản có căn cứ; nếu chỉ có thời điểm cập nhật/quan sát thì ghi rõ và tách nhóm thiếu ngày xuất bản. Có phân trang, ảnh/video lazy loading, không tự phát video hàng loạt; mở website/đổi trang thư viện local không tự gọi API upstream.
- **Thư viện mặc định:** production không dùng dữ liệu DEMO/fixture hoặc chuyển sang demo khi upstream lỗi. Database rỗng hiển thị trạng thái trống phù hợp; local cũ hoặc provider hết quota trả dữ liệu local hợp lệ cùng thông báo độ mới/giới hạn, không tạo dữ liệu để lấp chỗ trống.
- **Minh bạch:** trả và hiển thị nguồn, phạm vi, thời điểm cập nhật, trạng thái thiếu/cũ; không tuyên bố kho nội bộ bao phủ toàn bộ Meta Ads Library. Tách độ đầy đủ của phạm vi đang biết khỏi tuyên bố bao phủ toàn nguồn.
- **Nghiệm thu:** kiểm thử Keyword local đủ dữ liệu có 0 gateway/AI call; local thiếu/cũ chỉ gọi gateway khi đủ điều kiện; hết hạn mức/quota/lỗi provider không gọi lặp. Hai submit đồng thời tương đương không tạo request/upsert trùng; trang tiếp chỉ tải theo yêu cầu; DB rỗng không tự gọi upstream khi mở thư viện mặc định. Kiểm tra quyền truy cập, retention, provenance và thư viện production không lẫn fixture; đánh giá index có dữ liệu thử hợp lệ và kết quả đo khi triển khai TASK 06.
- **Phụ thuộc:** TASK 01–02 cho gateway/engine; TASK 05 cho metadata sản phẩm khi có; dedupe định danh cơ bản tại TASK 06, nhóm creative nâng cao mở rộng ở TASK 07, history ở TASK 09. TASK 15–16 bổ sung auth/tenant/usage trước khi public; UI thư viện ở TASK 17. Chỉ thiết kế trong lần cập nhật tài liệu này, chưa tạo database/migration hoặc collector chạy thật.

### TASK 07 — Duplicate Detection

- **Yêu cầu:** tách ad trùng Library ID, creative trùng và creative tương đồng; cập nhật nhóm và số đếm đã quan sát để dùng cho filter, sort, card, related ads và tín hiệu tăng trưởng. Lưu phương pháp/version/ngưỡng và phạm vi đếm; không đếm lại cùng ad qua nhiều lần upsert thành creative mới.
- **Nghiệm thu:** kiểm thử trùng trong/giữa trang và nhiều lần thu thập; phân biệt creative khác với cùng sản phẩm; thiếu fingerprint không tự gán nhóm tương đồng. Card công bố số đã quan sát, không gọi đó là số Ad Set/campaign thực hoặc toàn bộ creative trên Meta.
- **Phụ thuộc:** TASK 05–06; cung cấp dữ liệu cho TASK 08–12 và TASK 17, không chặn dedupe định danh cơ bản của TASK 06.

### TASK 08 — Domain & Fanpage Analyzer

- **Yêu cầu:** tìm/lọc theo Fanpage và domain; chuẩn hóa Page ID, tên/link/avatar nếu nguồn cung cấp, registrable domain và landing URL hợp lệ. Nhóm quảng cáo cùng Fanpage/domain và liên kết phân tích đối thủ; loại domain nền tảng/tracking không đại diện landing page sản phẩm.
- **Nghiệm thu:** tên Fanpage có/không dấu và domain chuẩn hóa dùng được với filter kết hợp; related chỉ hiển thị quảng cáo trong quyền/phạm vi đã quan sát. Mở ADS Detail hoặc Fanpage link không tự quét toàn bộ page; yêu cầu thu thập thêm phải rõ ràng và qua hạn mức/gateway.
- **Phụ thuộc:** TASK 02, 06–07; entitlement phân tích đối thủ ở TASK 16; UI và liên kết ngoài ở TASK 17.

### TASK 09 — Growth History

- **Yêu cầu:** lưu first seen, last seen, snapshot trạng thái/nhóm creative, thời điểm cập nhật, start/end do nguồn công bố và độ tin cậy. Tính số ngày chạy từ mốc có căn cứ, công bố ngày chốt và cách xử lý end/Unknown; không thay ngày bắt đầu bằng ngày quét đầu tiên.
- **Yêu cầu:** cửa sổ 5 ngày dùng để xác định ADS mới lên; lịch sử 7 ngày phục vụ bứt phá tuần. Phân biệt quảng cáo mới chạy với quảng cáo mới được hệ thống nhìn thấy; không suy ra dừng/Paused chỉ vì mất khỏi một lần thu thập.
- **Nghiệm thu:** snapshot và biểu đồ chỉ chứa dữ liệu đã quan sát; phân biệt start date/first seen và khoảng trống dữ liệu. Trường hợp chưa đủ mốc hoặc trạng thái không rõ trả null/chưa đủ dữ liệu; không nội suy thành lịch sử thật hoặc bịa tăng trưởng trước thời điểm quan sát.
- **Phụ thuộc:** TASK 06–08; là đầu vào bắt buộc cho TASK 10, các tab tăng trưởng ở TASK 12 và biểu đồ TASK 17.

### TASK 10 — Burst Index & Scaling Score

- **Yêu cầu:** tính Burst Index và Scaling Score theo công thức có version, cửa sổ thời gian, mẫu số và ngưỡng đủ dữ liệu rõ. Sử dụng số creative tương đồng, thay đổi qua lịch sử quan sát, thời gian chạy và trạng thái hoạt động; nêu giới hạn của từng tín hiệu và chất lượng dữ liệu.
- **Yêu cầu:** phục vụ filter/sort, tín hiệu trên ADS Card, tab Sẵn sàng Scale và ADS bứt phá tuần. Score chỉ là tín hiệu quan sát, không phải bằng chứng chắc chắn nhà quảng cáo tăng ngân sách, không phải ROAS hoặc cam kết hiệu quả.
- **Nghiệm thu:** có thể tính lại cùng kết quả từ snapshot và version; đủ lịch sử mới xếp hạng. Thiếu mốc, mẫu số hoặc căn cứ trả null/chưa đủ dữ liệu; không tự tạo Scaling Score hay lịch sử tăng trưởng, không thay Unknown bằng 0 để xếp hạng.
- **Phụ thuộc:** TASK 06–09; đầu ra cho TASK 12 và TASK 17; không triển khai chỉ số thật trước khi có lịch sử phù hợp.

### TASK 11 — Spend & Reach Estimation

- **Yêu cầu:** bổ sung filter/sort và hiển thị estimated spend/reach khi đủ căn cứ; giữ tách biệt số liệu gốc, khoảng do nguồn công bố và kết quả mô hình. Mỗi ước tính có phương pháp/version, đầu vào, khoảng, tiền tệ/đơn vị, nguồn, thời gian và giả định; impressions chỉ dùng nếu nguồn cung cấp.
- **Nghiệm thu:** đầu vào thiếu hoặc không đủ căn cứ trả null và “Chưa đủ dữ liệu”; không suy diễn impressions/reach/spend từ số creative một cách tùy ý. So sánh/sắp xếp metric phải có quy tắc cho khoảng và đơn vị tương thích, không dùng 0 giả; ADS Card và Detail truy được căn cứ ước tính.
- **Phụ thuộc:** TASK 06, 09 và dữ liệu nguồn hợp lệ; TASK 02/06 dùng cho filter/sort, TASK 12/17 dùng để hiển thị khi có dữ liệu. Không bắt buộc phải có ước tính để một quảng cáo được xuất hiện trong thư viện.

### TASK 12 — ADS Discovery & Winning Product

| Tab khám phá | Điều kiện và hành vi bắt buộc |
|---|---|
| Tất cả ADS | Toàn bộ quảng cáo phù hợp với quyền truy cập, query và filter trong kho nội bộ; không ngụ ý toàn bộ Meta. Là tab mặc định khi chưa nhập từ khóa. |
| ADS mới lên | Chỉ quảng cáo có ngày bắt đầu chạy đã xác minh nằm trong 5 ngày gần nhất; hiển thị mốc tính/múi giờ. Quảng cáo chỉ mới first seen không tự được đưa vào tab này. |
| Sẵn sàng Scale | Tín hiệu từ số creative tương đồng đã quan sát, lịch sử, thời gian chạy và trạng thái hoạt động; giải thích điều kiện xếp hạng và độ đầy đủ dữ liệu. Không coi là xác nhận tăng ngân sách. |
| ADS bứt phá tuần | Quảng cáo hoặc nhóm sản phẩm có tín hiệu tăng trưởng nổi bật trong cửa sổ 7 ngày; định nghĩa metric, baseline, ngưỡng lịch sử và phạm vi so sánh trước khi xếp hạng. |

- **Yêu cầu:** cả bốn tab dùng query/filter/sort và phân trang chung; Winning Product nhóm/xếp hạng từ tín hiệu quan sát, không khẳng định sản phẩm chắc chắn có lãi. Tab tăng trưởng chỉ dùng lịch sử đủ điều kiện, không điền điểm hoặc snapshot giả khi kho mới.
- **Nghiệm thu:** dữ liệu kiểm thử có đủ/thiếu lịch sử, ngày bắt đầu không rõ và nhóm sản phẩm; kết quả tuân thủ cửa sổ 5/7 ngày, không dùng first seen thay start date. Thiếu dữ liệu hiển thị trống/chưa đủ dữ liệu để xếp hạng; mọi lý do xếp hạng truy được nguồn/công thức. Khi không nhập keyword vẫn khám phá được dữ liệu local, không phát sinh upstream vì đổi tab.
- **Phụ thuộc:** TASK 02, 05–10; TASK 11 chỉ cho metric ước tính khi đủ căn cứ, không là điều kiện để hiện thư viện. TASK 17 trình bày UI của bốn tab; TASK 15–16 kiểm soát quyền tính năng/dữ liệu.

### TASK 16 — Subscription & Usage Limits

- **Yêu cầu:** chuẩn bị gói Free, Basic, Pro và Unlimited với chính sách sử dụng hợp lý. Giá bán, hạn mức và chính sách gói là dữ liệu cấu hình, không hardcode giá hoặc số lượt ở giai đoạn này; tên Unlimited không đồng nghĩa quota upstream vô hạn.
- **Yêu cầu:** entitlement/hạn mức riêng cho lượt search mỗi ngày, nhận diện ảnh, nhận diện video, làm mới upstream, quyền filter nâng cao, phân tích đối thủ và Campaign Builder. Quy định rõ thao tác nào tính lượt, cửa sổ ngày/múi giờ, xử lý cache/lỗi/hủy và idempotency; không thu nhiều lượt vì cùng request bị lặp.
- **Yêu cầu:** tách sổ usage khách hàng khỏi quota/credit thực của gateway/provider và quota AI. Chỉ thực hiện tác vụ trả phí khi đồng thời được entitlement, còn hạn mức khách hàng, còn quota thực và budget cho phép; thay key cùng subscription không tạo quota mới. Unlimited vẫn chịu fair use, rate limit, concurrency và quota nhà cung cấp.
- **Nghiệm thu:** cấu hình được bốn gói không sửa source; backend kiểm tra quyền trước tác vụ; submit đồng thời không vượt hạn mức/đếm trùng. Hết hạn mức search, ảnh, video hoặc refresh được báo đúng loại, không lẫn với hết quota provider; kiểm thử khóa tính năng nâng cao và hết hạn/gia hạn, giữ yêu cầu webhook xác minh/idempotency của roadmap.
- **Phụ thuộc:** TASK 15 cho tài khoản/tenant; hook search/refresh tại TASK 02, 06 và nhận diện TASK 03–04; TASK 18 quản trị cấu hình, TASK 17 hiển thị phần còn lại/nâng cấp. Contract có thể chuẩn bị trước UI quản trị, không tạo vòng phụ thuộc triển khai.

### TASK 17 — Customer Dashboard & ADS Card

- **Customer Dashboard:** thanh tìm kiếm lớn, chuyển Keyword/Image/Video (Video có upload và URL được hỗ trợ), bộ lọc nâng cao thu gọn, bốn tab khám phá, lưới ADS Card responsive, bộ chọn sort/chiều sort và phân trang. Có ADS Detail, quảng cáo liên quan, lịch sử/yêu thích, hạn mức còn lại và nút nâng cấp gói; quyền tính năng phải đồng bộ backend.
- **Thư viện khi mở website:** lấy dữ liệu local mới nhất đúng nhãn mốc ngày, có trạng thái loading/rỗng/lỗi và thông tin nguồn/phạm vi/thời điểm cập nhật. Lazy loading media, video phát khi người dùng chủ động, không autoplay hàng loạt; không gọi upstream chỉ để mở website/tab hoặc gõ query, không dùng DEMO trong production.
- **ADS Card — creative:** ảnh hoặc thumbnail video; loại quảng cáo; trạng thái hoạt động; tên và avatar Fanpage nếu có; tiêu đề; nội dung rút gọn; danh mục sản phẩm. Thiếu avatar/media/nội dung dùng placeholder trung tính, không thay bằng quảng cáo mẫu hoặc dữ liệu giả.
- **ADS Card — số liệu:** chi tiêu ước tính và lượt tiếp cận ước tính nếu đủ căn cứ; số creative tương đồng đã quan sát; số ngày chạy có mốc tính; tín hiệu tăng trưởng có nguồn/cửa sổ. Null hiển thị chưa đủ dữ liệu; không thay bằng 0 hoặc điểm giả, không gán hiệu quả kinh doanh từ tín hiệu quan sát.
- **ADS Card — thao tác:** lưu yêu thích; mở Fanpage; mở Meta Ads Library; mở Landing Page. Link phải hợp lệ và có dữ liệu nguồn; khi thiếu thì vô hiệu/ẩn kèm lý do phù hợp. Click quảng cáo mở ADS Detail theo phần hiện có bên dưới, gồm thông tin đầy đủ, biểu đồ và quảng cáo liên quan; không tự quét Fanpage hoặc thu thập related hàng loạt.
- **Thiết kế:** tham khảo chức năng ads-spy-tool.tech và bốn ảnh đã nhận, nhưng dùng nhận diện riêng ToolNet ADS Search; không sao chép nguyên bản giao diện/thương hiệu đối thủ hoặc tuyên bố biết công thức nội bộ của họ.
- **Nghiệm thu:** kiểm tra desktop/mobile; tìm kiếm chỉ sau submit; đổi filter/tab/sort giữ contract và đặt lại cursor đúng khi query đổi. Lưới/card/detail đầy đủ dữ liệu khi có, xử lý null/rỗng/thiếu lịch sử đúng; không autoplay, không request upstream khi mở thư viện local. Cả ba phương thức hoạt động độc lập; favorites/history và hạn mức theo đúng user, thông báo giới hạn rõ, không lộ dữ liệu tenant khác.
- **Phụ thuộc:** TASK 02–12 cho dữ liệu/tìm kiếm/analytics, TASK 14–16 cho history/favorites/auth/subscription; TASK 13 cho Campaign Builder theo quyền. Chỉ hiển thị metric đã được nghiệm thu hoặc trạng thái chưa đủ dữ liệu; không dùng UI để tạo ấn tượng tính năng chưa triển khai đã hoạt động.

### TASK 18 — Admin: quản lý hạn mức và cấu hình

- **Yêu cầu:** Admin cấu hình gói Free/Basic/Pro/Unlimited và fair use; số lượt search/ngày, nhận diện ảnh/video, refresh upstream; quyền filter nâng cao, phân tích đối thủ, Campaign Builder. Không hardcode giá/hạn mức; quản lý lifecycle gói/thanh toán theo roadmap hiện tại.
- **Yêu cầu:** quản lý chính sách freshness/completeness, budget/rate/concurrency collector/refresh và theo dõi usage khách hàng tách khỏi quota thực của provider. Hiển thị lỗi/quota phù hợp, audit người sửa/giá trị trước-sau/thời điểm/hiệu lực; không hiển thị secret hoặc cho phép cấu hình vượt quyền/điều khoản nguồn.
- **Nghiệm thu:** chỉ Admin có quyền mới sửa; giá trị không hợp lệ bị từ chối; thay cấu hình áp dụng qua backend với thời điểm hiệu lực rõ. Customer Dashboard phản ánh entitlement/hạn mức mới; thay gói/limit không tự gọi API, mua credit hoặc làm mới dữ liệu. Giữ audit và không biến quota nhà cung cấp thành hạn mức khách hàng.
- **Phụ thuộc:** TASK 15–16 cho quyền và mô hình gói/usage; TASK 06 cho chính sách collector/local-first; TASK 17 để đồng bộ hiển thị. Không thêm task quản lý hạn mức ngoài 19 TASK.

### Thứ tự tiếp tục và điều kiện ghi nhận tiến độ

- **TASK 05 đã nghiệm thu service offline độc lập** trên schema Search/Vision/Media hiện có; không phụ thuộc việc kích hoạt nguồn video live. TASK 04.2 đã nghiệm thu offline, TASK 04.3 framework đã kiểm thử mock và có bản sửa bổ sung; TASK 04 vẫn IN PROGRESS vì blocker contract/quyền nguồn chưa được gỡ. TASK 06.1 Database Foundation đã nghiệm thu riêng theo docs/TASK_06_1_DATABASE_FOUNDATION.md; TASK 06.A Architecture Standardization đã nghiệm thu theo docs/TASK_06_A_ARCHITECTURE_STANDARDIZATION.md; TASK 06 tổng thể vẫn IN PROGRESS và TASK 06.2 là bước tiếp theo (chưa bắt đầu). Không triển khai Keyword/Discovery/UI hoặc task ngoài phạm vi được giao.
- Các mở rộng TASK 02 được tích hợp theo các phụ thuộc TASK 05–11/16–17 khi đến lượt; không mở nhánh Master Plan riêng và không thay đổi tiến độ baseline. Nếu adapter URL thiếu nguồn/contract hợp lệ, ghi blocker và phạm vi chưa hoàn thành, không đánh dấu TASK 04 DONE hoặc tuyên bố hỗ trợ live.
- **Phạm vi bản cập nhật tài liệu v0.3 (lịch sử):** chỉ sửa `MASTER_PLAN.md`, kiểm tra diff/tính đầy đủ, commit và push tài liệu. Không sửa source/test/config, không triển khai TASK 04.2 trong thay đổi tài liệu, không tạo DB, không gọi AI/ToolzerHub/RapidAPI, không dùng credit và không deploy dịch vụ. TASK 04.2 là điểm tiếp tục tại thời điểm cập nhật tài liệu; lần triển khai sau chỉ nghiệm thu riêng 04.2 offline theo báo cáo bên dưới.
- Chỉ cập nhật trạng thái phần mở rộng khi có triển khai và kiểm thử tương ứng; ghi rõ kết quả thực tế, phạm vi offline/live, commit và giới hạn. Kiểm tra tài liệu không được tính là nghiệm thu nghiệp vụ hoặc tăng tổng TASK hoàn thành.

## ADS Detail — tham chiếu đối thủ

- Header: Fanpage, trạng thái, danh mục, favorite, link Fanpage/Meta Ads Library.
- Creative: nội dung, ảnh/video, thumbnail, CTA, landing URL, provenance.
- Mạng liên quan: cùng domain, cùng Fanpage, creative trùng/tương đồng; hiển thị phạm vi đếm, không ngụ ý bao phủ toàn Meta.
- Hiệu suất: estimated spend/reach nếu đủ căn cứ; phương pháp, khoảng, giả định và nguồn rõ; thiếu dữ liệu hiển thị chưa đủ dữ liệu, không dùng 0 giả.
- Tăng trưởng: số creative quan sát, thời gian chạy, Burst Index, Scaling Score, biểu đồ snapshot. Không tạo lịch sử trước ngày quan sát.
- Kỹ thuật: Library ID, platforms, quốc gia công bố hoặc ghi rõ suy luận/ngữ cảnh, start/end, first detected, last scanned.
- Carousel related ads theo tiêu chí rõ. Phân biệt dữ liệu gốc, quan sát, suy luận, ước tính; demo chỉ dùng DEV/test và phải ghi nhãn demo, không dùng trong production. Click ADS Card mở Detail; thiếu dữ liệu/biểu đồ phải hiện trạng thái phù hợp, không tạo lịch sử giả hoặc tự quét toàn bộ Fanpage.

## Bằng chứng và giới hạn hiện tại

- ADS API đã deploy theo báo cáo agent; gateway đã xác thực health/ready/providers, chưa kiểm thử ADS live.
- TASK 02: docs/TASK_02_ADS_SEARCH_ENGINE.md; ToolzerHub tối đa 10 item/trang, detail cần Page ID hoặc context, relevance chỉ trong trang nhận được. RapidAPI cần mapping/capabilities đã xác minh.
- Phần mở rộng v0.3 chưa được triển khai/nghiệm thu: tìm database local trước, index tiếng Việt trong PostgreSQL, thư viện mặc định, filter/sort mở rộng, bốn tab discovery, ADS Card, usage/subscription và cấu hình Admin. SearchService hiện gọi gateway cho từng thao tác hợp lệ; không được coi đây là local-first đã có. TASK 03 mới là service bytes → nhận diện/SearchQuery, chưa là luồng upload/tìm quảng cáo tương đồng hoàn chỉnh; TASK 04.2 đã nghiệm thu service offline, 04.3 có framework/protocol offline nhưng các nguồn thực tế vẫn BLOCKED/chưa LIVE VERIFIED.
- TASK 03: docs/TASK_03_AI_PRODUCT_RECOGNITION.md; commit 6b78e8e27003e3f66932ec49b86675521136a95b; 179 tests passed, 96% Vision coverage, Ruff phạm vi task/Mypy pass. Toàn repo còn 6 lỗi style cũ và một StarletteDeprecationWarning. Chưa có upload route, cache thực tế, provider/model thật, auth/quota user hay frontend. SHA-256 chỉ là metadata chuẩn bị cache. Confidence của AI chưa hiệu chuẩn.
- TASK 04.1: docs/TASK_04_1_VIDEO_PROCESSING.md; commit a30dcb7. Đã cài và chạy thật FFmpeg/FFprobe 6.1.1-3ubuntu5 trên VPS. Full suite **277 passed, 0 skipped**, gồm 98 test mới; media branch coverage 94%; scoped Ruff/Mypy pass (17 source files). Kiểm chứng MP4/MOV/WebM, ngang/dọc/rotation, no-audio, bytes/duration, black/blur/dedupe, timeout/cancel ở probe/extraction, kill/reap, cleanup và PreparedImage tương thích Vision. Mặc định 100 MiB, 180 giây, 12→4 frame, cạnh dài 1280, deadline 60 giây, concurrency 1/event loop, decoder/encoder threads 2 mỗi bên. Chưa có AI, downloader, upload route hay deploy; quality/occlusion chỉ là heuristic, timestamp là seek target, chưa benchmark production/distributed limiter. Giữ một StarletteDeprecationWarning hiện hữu; lỗi style cũ ngoài phạm vi không sửa.
- TASK 04.2: docs/TASK_04_2_VIDEO_PRODUCT_RECOGNITION.md; commit 8458e5a899716d51c8acba96b09173943f999fc5. Một request joint Vision chứa 1–4 frame đã chuẩn hóa và seek target, không tiền xử lý lại frame; tổng bytes tối đa VISION_MAX_IMAGE_BYTES (mặc định 10 MiB), response tối đa 1 MiB, pha HTTP có deadline VISION_TIMEOUT (90 giây mặc định), không retry/fallback. Video không có frame phù hợp không gọi AI; không xác định sản phẩm chính thì keywords/query rỗng. Full suite **351 passed, 0 skipped**, gồm **74 test mới**; coverage tổng Media/Vision gồm branch **96%**, service/schema nhận diện video mới **100%**, Vision client **96%**; scoped Ruff pass, Mypy pass **19 source files**. Đã kiểm tra FFmpeg local → Vision Mock → SearchQuery, lỗi/timeout/hủy/cleanup, regression ảnh; giữ một StarletteDeprecationWarning cũ. Không có AI/upstream thật, credit, DB, upload route, URL adapter hoặc deploy; chưa hiệu chuẩn confidence/độ chính xác model, chưa có cache hay distributed AI limiter.
- Kiểm chứng 04.2: sửa riêng race assertion `/proc` trong regression test tiến trình con bị thu hồi; không đổi runtime TASK 04.1. Kiểm tra staged allowlist và quét secret trên 14 file source/test + 2 tài liệu: 0 findings; không đưa credential hoặc media/artifact runtime vào Git.
- TASK 04.3: docs/TASK_04_3_VIDEO_URL_ADAPTER.md; commit 6e209665d6076436cbc3eca1ac9821c7afedceee. Đã kiểm tra chỉ đọc các project hiện thấy trên VPS; chưa tìm thấy backend/contract video Facebook/Instagram/TikTok phù hợp. ADS API chỉ xác minh schema AdMedia URL, không xác minh quyền/CDN downloader. URL Resolver nhận diện permalink; generic Direct/ADS media yêu cầu grant backend có exact hosts, contract/permission reference; không đăng ký nguồn production. Downloader giới hạn HTTPS/public IP, pin DNS vào numeric address, kiểm tra peer trước HTTP/sau TLS, kiểm tra mọi redirect và bỏ credential khi đổi host, stream tối đa VIDEO_MAX_BYTES rồi dùng nguyên engine 04.1/04.2 để kiểm tra duration/nhận diện. Tất cả feature flags nguồn mặc định false; không endpoint bịa, scraper/browser/cookie cá nhân, retry, auto ADS Search, AI/source live, DB hoặc deploy. Framework/schema/protocol **DONE OFFLINE**; social adapters **BLOCKED** và không nguồn nào **LIVE VERIFIED**. Test mới/regression 393 passed; full pytest chạy một lần: **516 passed, 0 skipped** (165 mới), coverage tổng Media/Vision **96%**, scoped Ruff/Mypy pass (32 file Python); secret scan 23 file staged + 2 tài liệu: 0 findings. TASK 04 giữ IN PROGRESS, tổng tiến độ 3/19.
- TASK 04.3 kiểm chứng bổ sung: commit **d124a54**. Sửa cancellation/timeout khi đóng response EOF/redirect để cleanup hoàn tất rồi truyền lỗi, không đi tiếp download/nhận diện; transport vẫn đóng nếu response close lỗi. Chặn IPv6 site-local `fec0::/10` kể cả DNS trộn public/site-local. Thêm 8 ca test; riêng nguồn URL **173 passed**, regression Media/Vision **401 passed**. Full pytest lần kiểm chứng này chạy **một lần: 524 passed, 0 skipped** (46.24 giây), coverage tổng Media/Vision gồm branch **96%**, scoped Ruff/Mypy pass (32 file Python), `git diff --check` pass; scan 4 file source/test + 2 tài liệu staged: **0 secret findings**, quét lại 6 file đã commit trước push. Kiểm tra hạ tầng chỉ đọc không tìm được contract nguồn mới; không đổi engine 04.1/04.2, flag live hay trạng thái blocker. TASK 04 vẫn **IN PROGRESS**, tiến độ **3/19**, không thực hiện TASK khác hoặc live/deploy.
- TASK 05: docs/TASK_05_PRODUCT_MATCHING.md; commit **8c956d6**. **DONE OFFLINE** cho ba nguồn input độc lập và matching trên tập quảng cáo đã có. Formula `product-match-v1.0` cố định weight 30/15/20/10/5/5/5/10 cho text/brand/model/category/colors/materials/features/visual; thiếu signal giữ null, không renormalize; same candidate cần brand/model chính xác, text và điểm đủ ngưỡng, không contradiction. Penalty/cap và nguồn signal được giải thích; ranking 5 nhóm, dedup theo provider + Library ID, không creative clustering. **77 test mới**, regression liên quan **302 passed**, full pytest cuối chạy **một lần: 601 passed, 0 skipped** (46.82 giây), matching branch coverage **99%**, Media/Vision **96%**, tổng ba module **96%**; scoped Ruff/Mypy pass **12 file Python**, `git diff --check` pass. Secret scan 12 file source/test + 2 tài liệu: **0 findings**, quét lại 14 file đã commit trước push. Không sửa engine đã hoàn thành/TASK 04.3/ADS API, không AI/Gateway/download/credit/DB/UI/deploy; scoring lexical/dHash chưa hiệu chuẩn tập dữ liệu thật. Tổng tiến độ **4/19**, TASK 04 giữ IN PROGRESS, TASK 06 TODO.
- Số liệu TASK 01–03 ở trên giữ theo báo cáo trước; TASK 04.1 đã chạy lại toàn bộ pytest offline trên VPS và ghi kết quả thực tế. Không gọi API quảng cáo/AI thật để kiểm thử hoặc cập nhật tài liệu.
- TASK 06.A: docs/TASK_06_A_ARCHITECTURE_STANDARDIZATION.md. Chuẩn hóa kiến trúc modular monolith (`ARCHITECTURE.md`, `AGENTS.md`), tạo Application Factory `backend/app/main.py` (`create_app()`), chuyển `api/error_handlers.py` và `utils/url_safety.py` kèm compatibility shim, tách shared contracts `schemas/{ads,search}.py` và `providers/vision/client.py`, xóa 6 placeholder rỗng (và thay `schemas/__init__.py` bằng module thực tế), đưa 2 integration test về `tests/integration/`, sửa dứt điểm các lỗi import order/style Ruff (`backend/app/providers/toolzerhub/` và `tests/unit/test_error_handlers.py`). Offline import 95 `backend.app.*` modules (96 `backend.*` modules riêng lẻ) pass, 0 runtime circular imports, Ruff pass toàn repo (`backend tests migrations`), Mypy pass 97 backend + 3 test files, `git diff --check` pass, full pytest một lần cuối **660 passed, 0 skipped** (39.39s, giữ 1 Starlette deprecation warning). Chưa có product API routes, collector/local-first (TASK 06.2 NEXT), auth/subscription hoặc UI; không gọi AI/API quảng cáo, không sửa ToolNet ADS API, không chạy migration Neon và không deploy.

## Quy tắc coding agent

1. Đọc MASTER_PLAN.md, ARCHITECTURE.md, AGENTS.md và báo cáo task liên quan. Chỉ làm task được giao, giữ ranh giới hai project.
2. Guard Clauses/Early Return; typing, validation, error handling; logging không chứa secret hay dữ liệu người dùng.
3. DEV offline: HTTP Mock/fixture, không gọi AI/ToolzerHub/RapidAPI thật, không bật live requests/rotation, không retry POST tự động hay fallback trực tiếp. Không vượt quota.
4. Không commit .env, credential, token, ảnh/video upload, cache hoặc raw dữ liệu nhạy cảm. Fixture đã version cần review/redact. Không tự đổi visibility repo.
5. Không sửa ADS API, reset DB hoặc deploy ngoài phạm vi. Kiểm tra migration và rollback khi đến giai đoạn DB.
6. Sau mỗi task, cập nhật chính MASTER_PLAN.md: trạng thái, commit, báo cáo, test thực tế, blockers/technical debt và task tiếp theo. Không đánh dấu DONE nếu mới có prompt hoặc chưa kiểm chứng. Không tạo master plan song song.
7. Chỉ kích hoạt live/deploy khi được phép, sau kiểm tra quota, điều khoản khai thác, bảo mật, dữ liệu thực.

## Change log

- 2026-12-02: mở rộng roadmap thành 19 task dựa trên tham chiếu ADS Intelligence; ghi nhận TASK 01–03 hoàn thành offline, TASK 04 tiếp theo. Không thay đổi source code hoặc kích hoạt API.
- 2026-12-02: hoàn thành TASK 04.1 offline (a30dcb7), bổ sung video local/frame extraction và báo cáo nghiệm thu; 277 tests pass, media coverage 94%, scoped Ruff/Mypy pass. TASK 04 chuyển IN PROGRESS, tiến độ vẫn 3/19; chưa làm 04.2/04.3, không dùng credit hoặc deploy.
- 2026-12-02: v0.3 bổ sung Keyword Search & ADS Discovery: ba phương thức độc lập dùng chung engine, thư viện local mặc định, bốn tab, filter/sort, ADS Card/Detail, local-first/PostgreSQL tiếng Việt, provenance, subscription/usage và Admin. Phân bổ yêu cầu/tiêu chí nghiệm thu/phụ thuộc vào TASK 02, 05–12, 16–18, liên kết baseline TASK 03–04 và 14–15; toàn bộ phần mới chưa nghiệm thu. Giữ nguyên 19 TASK, tiến độ 3/19 và điểm tiếp tục TASK 04.2; chỉ cập nhật tài liệu, không tạo DB, gọi AI/upstream, dùng credit hoặc deploy.
- 2026-12-02: nghiệm thu TASK 04.2 Multi-Frame AI Video Product Recognition offline (8458e5a): 1–4 frame trong một Vision request qua MockTransport, keywords/SearchQuery và metadata không chứa bytes/path. Full suite 351 passed, 0 skipped (74 test mới), coverage tổng Media/Vision 96%, service/schema mới 100%, scoped Ruff/Mypy pass. Giữ nguyên yêu cầu Keyword/Local-first/ADS Discovery v0.3, số thứ tự 19 TASK và tiến độ 3/19; TASK 04 vẫn IN PROGRESS, bước kế tiếp 04.3 chỉ với contract/nguồn hợp lệ. Không gọi AI/API quảng cáo thật, dùng credit, tạo DB, deploy hoặc triển khai TASK khác.
- 2026-12-02: TASK 04.3 (6e20966) bổ sung framework Video URL & Reels Adapter, authorized Direct/ADS media protocol, SSRF/DNS pinning/peer verification, streaming/temp cleanup và tích hợp nguyên service 04.2. Framework/protocol/schema DONE OFFLINE: 393 test mới/regression pass; full pytest một lần 516 passed, 0 skipped (165 mới), coverage Media/Vision 96%, scoped Ruff/Mypy pass; secret scan 25 file: 0 findings. Facebook/Instagram/TikTok thiếu contract/quyền, giữ adapter interface disabled/BLOCKED; không có nguồn LIVE VERIFIED. Giữ toàn bộ yêu cầu v0.3 và 19 TASK, tiến độ 3/19; TASK 04 IN PROGRESS, chưa thực hiện TASK 05 hoặc gọi nguồn/AI/quảng cáo thật, dùng credit, DB, frontend hay deploy.
- 2026-12-02: kiểm chứng bổ sung TASK 04.3 (d124a54), sửa lifecycle đóng response khi hủy/deadline và chặn IPv6 site-local. Thêm 8 ca test; full pytest một lần 524 passed/0 skipped, coverage Media/Vision 96%, scoped Ruff/Mypy pass; secret scan 6 file thay đổi: 0 findings. Giữ contract/blocker nguồn, TASK 04 IN PROGRESS và tiến độ 3/19; không gọi API/video thật, dùng credit hoặc mở rộng task.
- 2026-12-02: nghiệm thu TASK 05 Product Matching Engine offline (8c956d6): keyword/kết quả ảnh/kết quả video → profile → text/attribute/hash evidence → contradiction/score có version → 5 classification/ranking/dedup record. 77 test mới, regression liên quan 302 passed; full pytest cuối một lần **601 passed/0 skipped**, matching coverage 99%, Media/Vision 96%, scoped Ruff/Mypy pass; secret scan 14 file thay đổi: 0 findings. Tiến độ **4/19**, giữ roadmap 19 TASK và yêu cầu v0.3; TASK 04 IN PROGRESS do contract nguồn, TASK 06 TODO. Không sửa 04.3/ADS API hoặc triển khai DB, AI/Gateway/download, credit, frontend, deploy hay task tiếp theo.
- 2026-12-02: TASK 06.1 Database Foundation nghiệm thu trong phạm vi đã giao. Đồng bộ biểu thức PostgreSQL FTS giữa model/migration, khôi phục Alembic index comparison, hoàn tất commit transaction preflight cho migration online; revision `188e470f575e`. PostgreSQL 17 local: downgrade/upgrade, current/check, catalog và truy vấn FTS qua GIN pass; 57 DB/repository tests pass. Neon pooled/direct đã xác minh đúng database ADS Search; upgrade bằng direct, current/check pass, chỉ tạo schema và không ghi dữ liệu ADS. Full pytest chạy đúng một lần cuối: **658 passed, 0 skipped**, 38.63 giây, một Starlette deprecation warning; scoped Ruff/Mypy pass; staged secret scan **0 findings/33 files**; `git diff --cached --check` và `git diff --check` pass. TASK 06 vẫn IN PROGRESS, chỉ 06.1 DONE; TASK 06.2 chưa bắt đầu; TASK 04 vẫn IN PROGRESS; tổng tiến độ giữ **4/19** và yêu cầu v0.3/19 TASK không đổi.
- 2026-12-02: TASK 06.A Architecture Standardization **DONE** (docs/TASK_06_A_ARCHITECTURE_STANDARDIZATION.md). Chuẩn hóa cấu trúc và quy định kiến trúc dài hạn trong `ARCHITECTURE.md` và `AGENTS.md`; tạo FastAPI Application Factory (`backend/app/main.py`), chuẩn hóa `api/error_handlers.py`, `utils/url_safety.py`, shared `schemas/{ads,search}.py` và `providers/vision/client.py`, giữ compatibility shims; xóa placeholder rỗng; chuyển `test_matching_integration.py` và `test_video_source_integration.py` sang `tests/integration/`; sửa dứt điểm lỗi import order/style Ruff (`tests/unit/test_error_handlers.py`, `providers/toolzerhub/`). Kiểm thử: 95 `backend.app.*` modules (96 `backend.*` riêng lẻ) import offline pass, 0 runtime circular imports, Ruff pass toàn repo, Mypy pass 97 backend + 3 test files, full pytest cuối một lần **660 passed, 0 skipped** (39.39s). TASK 06.1 DONE, TASK 06.A DONE, TASK 06.2 NEXT, TASK 06 và TASK 04 giữ IN PROGRESS, tổng tiến độ giữ **4/19**, nguyên vẹn 19 TASK và toàn bộ yêu cầu v0.3.
