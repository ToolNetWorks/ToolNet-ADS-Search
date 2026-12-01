# ToolNet ADS Search — MASTER PLAN

Updated: 2026-12-02 (UTC+7) | Roadmap v0.2
Repository: ToolNetWorks/ToolNet-ADS-Search

## Mục tiêu

Nền tảng ADS Intelligence cho khách hàng thuê theo tháng: tìm quảng cáo Meta theo từ khóa, ảnh, video, Fanpage; phân tích creative, đối thủ, domain, lịch sử tăng trưởng, sản phẩm tiềm năng và xây dựng mẫu chiến dịch. Tham chiếu chức năng từ bốn ảnh ads-spy-tool.tech do người dùng gửi, không sao chép thương hiệu hoặc khẳng định biết công thức/nguồn dữ liệu của đối thủ.

## Kiến trúc

- ToolNet ADS API (Render, Neon riêng): provider, key pool, quota, cache, normalization. Gateway HTTPS, Internal API Key chỉ ở backend.
- ToolNet ADS Search (DEV VPS): search, vision, video, matching, collector, analytics, khách hàng, subscription và UI.
- Neon riêng cho ADS Search ở TASK 06; không dùng chung DB nghiệp vụ với gateway.
- Dự kiến Vercel cho website, VPS cho collector/worker; chọn hạ tầng backend khi kiểm chứng tài nguyên. Không mặc định thêm Turso, Cloudflare hay dịch vụ trả phí. R2 chỉ cân nhắc khi có quyền lưu media và nhu cầu thực tế.
- Thu thập theo nhu cầu trước, tích lũy dần dữ liệu được phép lưu, không quét hàng loạt mặc định. Tôn trọng điều khoản nguồn, quota và rate limit; các key chung subscription dùng chung quota.

## Roadmap 19 task

| Task | Module | Status | Đầu ra và tiêu chí nghiệm thu |
|---|---|---|---|
| 01 | Gateway Integration | DONE | Server-side gateway, schema chuẩn, cache/error, không retry POST/fallback trực tiếp. Báo cáo 27 tests pass, health/ready/providers OK. |
| 02 | Search Engine | DONE | Keyword/product/exact, Fanpage/detail, filters theo capability, relevance tiếng Việt, dedupe và cursor. 123 tests pass, coverage 98% theo báo cáo; fixture 10 ADS; commit 01250c6. |
| 03 | AI Product Recognition | DONE (offline) | JPEG/PNG/WebP, tối đa 10 MiB, 40M pixels, cạnh dài 1600 px, EXIF, SHA-256, OpenAI-compatible vision JSON, keywords và SearchQuery. Tối đa 1 AI request, không auto search. 179 tests pass, vision coverage 96%, scoped Ruff/Mypy pass; commit 6b78e8e. Chưa chọn/test model thật. |
| 04 | Video & Reels Analysis | IN PROGRESS — 04.1 DONE (offline) | 04.1: service video local MP4/MOV/WebM, metadata/rotation, giới hạn bytes/duration/pixels, tối đa 12 frame ứng viên → 4 frame chất lượng/khác biệt, tái sử dụng Vision preprocessing; deadline/concurrency/cleanup, không gọi AI. Commit a30dcb7; báo cáo docs/TASK_04_1_VIDEO_PROCESSING.md. 04.2 nhận diện/keywords/SearchQuery và 04.3/adapter URL chưa thực hiện; URL chỉ qua nguồn được phép, SSRF-safe. |
| 05 | Product Matching | TODO | Tín hiệu hình ảnh/văn bản, nhóm cùng sản phẩm/tương đồng/chưa xác định, xếp hạng giải thích được; không tự gọi hàng loạt keywords/providers. |
| 06 | ADS Database & Collector | TODO | Neon Search riêng, migrations, ads/creative/page/domain và observation history, upsert/dedupe, provenance, retention, budget, idempotency. Tích lũy theo nhu cầu. |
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

Tiến độ: **3/19** (hoàn thành theo báo cáo offline). TASK 04 đang thực hiện: **04.1 hoàn thành offline**, **04.2/04.3 chưa thực hiện**. TASK 04.2 sẽ tích hợp nhận diện từ frame với Vision; URL/Reels adapter chỉ triển khai với nguồn được phép và hợp đồng đã xác minh. Chưa đánh dấu TASK 04 tổng thể DONE.

## ADS Detail — tham chiếu đối thủ

- Header: Fanpage, trạng thái, danh mục, favorite, link Fanpage/Meta Ads Library.
- Creative: nội dung, ảnh/video, thumbnail, CTA, landing URL, provenance.
- Mạng liên quan: cùng domain, cùng Fanpage, creative trùng/tương đồng; hiển thị phạm vi đếm, không ngụ ý bao phủ toàn Meta.
- Hiệu suất: estimated spend/reach nếu đủ căn cứ; phương pháp, khoảng, giả định và nguồn rõ; thiếu dữ liệu hiển thị chưa đủ dữ liệu, không dùng 0 giả.
- Tăng trưởng: số creative quan sát, thời gian chạy, Burst Index, Scaling Score, biểu đồ snapshot. Không tạo lịch sử trước ngày quan sát.
- Kỹ thuật: Library ID, platforms, quốc gia công bố hoặc ghi rõ suy luận/ngữ cảnh, start/end, first detected, last scanned.
- Carousel related ads theo tiêu chí rõ. Phân biệt dữ liệu gốc, quan sát, suy luận, ước tính; demo phải ghi nhãn demo.

## Bằng chứng và giới hạn hiện tại

- ADS API đã deploy theo báo cáo agent; gateway đã xác thực health/ready/providers, chưa kiểm thử ADS live.
- TASK 02: docs/TASK_02_ADS_SEARCH_ENGINE.md; ToolzerHub tối đa 10 item/trang, detail cần Page ID hoặc context, relevance chỉ trong trang nhận được. RapidAPI cần mapping/capabilities đã xác minh.
- TASK 03: docs/TASK_03_AI_PRODUCT_RECOGNITION.md; commit 6b78e8e27003e3f66932ec49b86675521136a95b; 179 tests passed, 96% Vision coverage, Ruff phạm vi task/Mypy pass. Toàn repo còn 6 lỗi style cũ và một StarletteDeprecationWarning. Chưa có upload route, cache thực tế, provider/model thật, auth/quota user hay frontend. SHA-256 chỉ là metadata chuẩn bị cache. Confidence của AI chưa hiệu chuẩn.
- TASK 04.1: docs/TASK_04_1_VIDEO_PROCESSING.md; commit a30dcb7. Đã cài và chạy thật FFmpeg/FFprobe 6.1.1-3ubuntu5 trên VPS. Full suite **277 passed, 0 skipped**, gồm 98 test mới; media branch coverage 94%; scoped Ruff/Mypy pass (17 source files). Kiểm chứng MP4/MOV/WebM, ngang/dọc/rotation, no-audio, bytes/duration, black/blur/dedupe, timeout/cancel ở probe/extraction, kill/reap, cleanup và PreparedImage tương thích Vision. Mặc định 100 MiB, 180 giây, 12→4 frame, cạnh dài 1280, deadline 60 giây, concurrency 1/event loop, decoder/encoder threads 2 mỗi bên. Chưa có AI, downloader, upload route hay deploy; quality/occlusion chỉ là heuristic, timestamp là seek target, chưa benchmark production/distributed limiter. Giữ một StarletteDeprecationWarning hiện hữu; lỗi style cũ ngoài phạm vi không sửa.
- Số liệu TASK 01–03 ở trên giữ theo báo cáo trước; TASK 04.1 đã chạy lại toàn bộ pytest offline trên VPS và ghi kết quả thực tế. Không gọi API quảng cáo/AI thật để kiểm thử hoặc cập nhật tài liệu.

## Quy tắc coding agent

1. Đọc MASTER_PLAN.md và báo cáo task liên quan. Chỉ làm task được giao, giữ ranh giới hai project.
2. Guard Clauses/Early Return; typing, validation, error handling; logging không chứa secret hay dữ liệu người dùng.
3. DEV offline: HTTP Mock/fixture, không gọi AI/ToolzerHub/RapidAPI thật, không bật live requests/rotation, không retry POST tự động hay fallback trực tiếp. Không vượt quota.
4. Không commit .env, credential, token, ảnh/video upload, cache hoặc raw dữ liệu nhạy cảm. Fixture đã version cần review/redact. Không tự đổi visibility repo.
5. Không sửa ADS API, reset DB hoặc deploy ngoài phạm vi. Kiểm tra migration và rollback khi đến giai đoạn DB.
6. Sau mỗi task, cập nhật chính MASTER_PLAN.md: trạng thái, commit, báo cáo, test thực tế, blockers/technical debt và task tiếp theo. Không đánh dấu DONE nếu mới có prompt hoặc chưa kiểm chứng. Không tạo master plan song song.
7. Chỉ kích hoạt live/deploy khi được phép, sau kiểm tra quota, điều khoản khai thác, bảo mật, dữ liệu thực.

## Change log

- 2026-12-02: mở rộng roadmap thành 19 task dựa trên tham chiếu ADS Intelligence; ghi nhận TASK 01–03 hoàn thành offline, TASK 04 tiếp theo. Không thay đổi source code hoặc kích hoạt API.
- 2026-12-02: hoàn thành TASK 04.1 offline (a30dcb7), bổ sung video local/frame extraction và báo cáo nghiệm thu; 277 tests pass, media coverage 94%, scoped Ruff/Mypy pass. TASK 04 chuyển IN PROGRESS, tiến độ vẫn 3/19; chưa làm 04.2/04.3, không dùng credit hoặc deploy.
