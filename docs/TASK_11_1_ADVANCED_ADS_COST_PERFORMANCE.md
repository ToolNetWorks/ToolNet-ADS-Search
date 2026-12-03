# TASK 11.1 — Advanced ADS Cost & Performance Intelligence

Updated: 2026-12-02 (UTC+7)

Status: **DONE — Neon schema verified** (`d4ca08fcb15b`). Đây là phần mở rộng TASK 11 trong roadmap **19 TASK**, không phải TASK 20. Baseline TASK 11 đã nghiệm thu và push tại `75074bb`, Neon `3488a1c99641`; chỉ sau đó mới triển khai phần mở rộng này. **TASK 11 DONE; TASK 11.1 DONE — Neon schema verified; TASK 12 NEXT; TASK 04 IN PROGRESS; tiến độ 10/19.**

## Backend đã triển khai

- Tái sử dụng `AdEstimationService`, `BenchmarkRegistry`, source policy, metric evidence, collector transaction và Local-first Search. Không viết lại calculator `estimate_metric` của TASK 11; bộ tính mới gọi lại công thức spend/reach đã nghiệm thu khi dùng benchmark với source impressions, rồi bổ sung các metric phụ thuộc.
- `schemas/analytics.py`: contract chung `AdAnalytics`, 14 metric chi phí/hiệu suất và `projected_budget`; Low/Base/High, Decimal, đơn vị/tiền tệ, trạng thái, classification, reason codes, nguồn, benchmark configuration, phương pháp và thời điểm cập nhật. `AnalyzedAd` dùng chung cho search/detail; `SearchAd` bổ sung relevance riêng cho kết quả tìm kiếm. Thiếu căn cứ giữ null và reason.
- `services/analytics/estimation/{arithmetic,intelligence,intelligence_service}.py`: phép tính khoảng Decimal có kiểm tra mẫu số, pipeline source/benchmark, mô phỏng ngân sách và refresh batch theo quyền. Kết quả nguồn, `TOOLNET_ESTIMATED` và `SIMULATED_BUDGET` được phân biệt.
- `AdvertisementAnalytics` trong `models/estimation.py`, `repositories/ad_analytics.py`: cache theo advertisement/provider/context, lưu dependency fingerprints, benchmark fingerprint, expiry và payload. Repository chỉ flush; transaction thuộc service/caller.
- Collector tự động tính khi ingest/cập nhật evidence hợp lệ; cache hit/stale không tạo evidence hoặc tính toán mới. Batch có tối đa 500 bundle/context; evidence được bulk read một lần, analytics bulk upsert một lần kể cả khi mỗi quảng cáo có kỳ đo/ngành hàng khác nhau. Không query riêng cho từng quảng cáo.
- Search chỉ đọc cache hợp lệ; không refresh database, gọi AI hoặc bổ sung ADS API. Thứ tự chọn khi không chỉ định context là một context lưu sẵn mới nhất, có tie-breaker; response công bố chính context đó, không cộng vùng/kỳ/provider. Search giữ **6 SELECT mỗi trang** trên fixture kiểm chứng.
- Filter/sort spend/reach của TASK 11 tái sử dụng kết quả tự tính có classification `TOOLNET_ESTIMATED` khi chưa có estimate legacy phù hợp; giữ quy tắc cận dưới, context và null. Source-reported spend vẫn giữ classification riêng trong analytics.

## Metric và phương pháp

| Nhóm | Field |
|---|---|
| Estimated metrics | `estimated_total_spend`, `estimated_daily_spend`, `estimated_impressions`, `estimated_reach`, `estimated_frequency` |
| Cost metrics | `estimated_cpm`, `estimated_cost_per_reach`, `estimated_cost_per_1000_reach`, `estimated_cpc`, `estimated_cost_per_conversation` |
| Performance metrics | `estimated_ctr`, `estimated_clicks`, `estimated_conversations`, `estimated_conversation_rate` |
| Budget projection | `projected_budget` và target Reach/Clicks/Conversations |
| Tín hiệu khác | Burst Index, Scaling Score và duplicate statistics hiện có, với trạng thái/evidence riêng |

Áp dụng công thức người dùng yêu cầu: Impressions = Reach × Frequency; Spend = Impressions × CPM / 1000; Daily Spend = Spend / Measurement Days; Cost Per Reach = Spend / Reach; Cost Per 1000 Reach = Spend / Reach × 1000; Clicks = Impressions × CTR; CPC = Spend / Clicks; Conversations = Reach × Conversation Conversion Rate; Cost Per Conversation = Spend / Conversations; Projected Budget = Target Conversations × Cost Per Conversation. Projection cũng hỗ trợ Reach/Clicks theo đơn giá tương ứng để TASK 13 dùng lại sau này.

- Decimal được dùng xuyên suốt, khoảng làm tròn ra ngoài; tiền tệ/tỷ lệ giữ 6 chữ số thập phân, count có cận nguyên. Vượt precision hoặc mẫu số chứa 0 trả null/reason, không bịa chi phí 0. Measurement Days đếm ngày đo bao gồm hai đầu mút, không dùng running days/first seen.
- Ưu tiên số liệu nguồn đã xác minh và tỷ lệ dẫn xuất trực tiếp từ source; chỉ dùng benchmark khi thiếu căn cứ nguồn tương ứng. Source impressions chỉ tồn tại khi nguồn cung cấp; `estimated_impressions` từ reach/frequency được ghi `TOOLNET_ESTIMATED`, không ghi ngược thành source impressions.
- Rate có đơn vị `fraction` hoặc `percent` rõ ràng tại đầu vào; normalize phần trăm đúng một lần. Frequency ≥ 1; không dùng tổ hợp provider/geography/currency/period khác nhau. Low/Base/High là kịch bản mô hình, không phải xác suất chính xác hoặc confidence interval. Khi thiếu Base, midpoint được công bố là giả định.
- Thiếu target thì `projected_budget=null`, reason `missing_budget_target`. Mô phỏng kiểm tra count nguyên dương, currency, đơn vị và expiry; không suy ra ngân sách thực tế đối thủ.

## Benchmark và quyền dữ liệu

Registry hiện có được mở rộng cho CPM, Frequency, CTR, Conversation Conversion Rate, CPC và Cost Per Conversation. Cấu hình có quốc gia/vùng, industry, ad objective, platform, media type, currency, hiệu lực, nguồn, methodology, version và Low/Base/High. Không chọn giá trị tiện lợi khi có nhiều cấu hình cùng hợp lệ; context thiếu phân loại không được dùng benchmark chỉ dành cho một ngành/mục tiêu cụ thể.

Registry production mặc định **rỗng**; không thêm benchmark thị trường, migration seed hoặc dữ liệu quảng cáo production. Các số test đều là fixture tổng hợp local đã ghi nhãn, không được coi là dữ liệu thị trường. Thay benchmark registry/version làm thay fingerprint và cache bị loại khỏi read ngay; có hàm invalidate/refresh batch có giới hạn cho caller, không tự mở daemon hoặc quét toàn kho.

Evidence đổi fingerprint/hết retention hoặc quyền nguồn bị thu hồi khiến cache không được đọc; cleanup hiện có có thêm `analytics_invalidated`. Read guard kiểm tra từng evidence dependency và geography grant hiện tại, kể cả EU metric chỉ được nhúng để hiển thị trong payload VN: thu hẹp quyền xuống VN không được đọc lại EU evidence từ cache cũ. `eu_total_reach` vẫn EU; không ghép CPM VN hoặc suy diễn reach Việt Nam từ EU. Scope keys/fingerprints của evidence TASK 11 không có industry/objective được giữ tương thích.

## Áp dụng và trách nhiệm các TASK sau

Contract nằm ở shared schemas và `SearchAd`/`LocalSearchAd`, nên dùng chung đường trả quảng cáo cho Keyword và SearchQuery phát sinh từ Image/Video/Reels. ADS Library, Fanpage/Domain Analyzer và Related ADS tái sử dụng Local Search hiện có. Gateway extras không được tự khẳng định đã có ToolNet analytics: service thay chúng bằng contract chưa đủ dữ liệu. Không kích hoạt adapter Reels/social đang blocked hoặc tuyên bố luồng UI/live đã nghiệm thu.

- TASK 12: dùng contract chung, tìm/lọc WIN từ metric hợp lệ và có căn cứ; chưa triển khai Winning Product Discovery trong task này.
- TASK 13: UI/workflow mô phỏng Reach/Clicks/Conversations với Low/Base/High; backend pure function đã sẵn sàng, chưa triển khai campaign workflow hoặc chạy ADS.
- TASK 17: Card hiển thị metric chính, Detail đầy đủ khoảng/căn cứ, mở rộng/thu gọn và nhãn source/estimated/simulated.
- TASK 18: Benchmark Database CRUD theo thị trường/ngành/mục tiêu, version/nguồn/hiệu lực và quyền/audit. Task này mở rộng cấu hình injectable; chưa tạo Admin API/UI hoặc benchmark database CRUD trước TASK 18.

Các trách nhiệm trên đã được ghi bắt buộc vào `MASTER_PLAN.md` trước khi sửa source.

## Kiểm chứng và migration

- PostgreSQL **17.12 local**, loopback database riêng, rollback/savepoint, chặn mạng ngoài trong test.
- Migration mới **`3488a1c99641 → d4ca08fcb15b`** đã áp dụng local và Neon tại bước finalize bên dưới: thêm `advertisement_analytics` (14 cột, PK, 2 FK cascade, 1 UNIQUE, 1 CHECK, 3 index khai báo) và mở rộng hai CHECK của metric evidence để nhận các loại metric/tiền tệ mới. Không sửa revision đã nghiệm thu hoặc reset dữ liệu.
- `alembic current`: `d4ca08fcb15b (head)`; `alembic check`: `No new upgrade operations detected.` CHECK expressions được cập nhật rõ trong migration vì Alembic autogenerate không tự so sánh chúng.
- Catalog local xác nhận 14 cột analytics đúng kiểu/nullability, 5 constraint validated, 5 index valid/ready (3 khai báo + PK/UNIQUE), hai CHECK evidence mở rộng đúng. Toàn public: **116 valid indexes, 190 validated constraints**.
- Ruff scoped **pass**; Mypy scoped **pass, 31 files**; reverse-order import/startup **182 module** với socket bị chặn, AST boundary **0 vi phạm**, OpenAPI vẫn không có product route.
- Test mục tiêu mới + TASK 11: **97 passed in 16.86s**; sau đó test bổ sung thu hẹp quyền quốc gia **1 passed in 1.94s**. Kiểm tra phép tính/nguồn/benchmark/scenario, null/zero/currency/EU, batch khác context, cache read-only, phiên bản benchmark, late update/cache replay, scopes và các search surfaces đang dùng chung.
- Full pytest đầu: **918 passed, 2 failed** (`109.42s`); hai assertion Search/Detail cũ chưa nhận field analytics. Đã giữ nguyên kiểm tra toàn bộ dữ liệu quảng cáo gốc qua `exclude` chỉ các field bổ sung, thêm assertion null/reason của analytics; detail không nhận relevance không cần thiết. Không xóa test hoặc bỏ kiểm tra dữ liệu nguồn. Test mục tiêu sau sửa **82 passed in 1.81s**; full pytest cuối **920 passed, 0 skipped, 1 warning in 107.62s**, giữ cảnh báo Starlette deprecation sẵn có. Đây là 2 lần full pytest với nguyên nhân chạy lại rõ, không gộp thành một lần.
- Secret/runtime-artifact scan **0 findings/34 changed files**, gồm đối chiếu secret thực từ `.env` mà không in giá trị; `git diff --check` sạch. Không stage/commit credential, runtime output, dump hoặc media.

## Finalize — Neon migration và acceptance

- Xác minh cấu hình và kết nối thực tế `SEARCH_DATABASE_URL` (pooled) / `SEARCH_DIRECT_DATABASE_URL` (direct) cùng endpoint Neon, role và database **`toolnet-ads-search`**, PostgreSQL **17.12**. Cả hai cùng ở baseline `3488a1c99641` trước migration; không in connection URL hoặc credential.
- Chạy qua **direct URL**: `alembic current` → `3488a1c99641`; `alembic heads` → `d4ca08fcb15b (head)`; `alembic upgrade head` áp dụng đúng **`3488a1c99641 → d4ca08fcb15b`** một lần; `alembic current` sau nâng cấp → `d4ca08fcb15b (head)`; `alembic check` → **`No new upgrade operations detected.`**
- Kiểm tra catalog qua **pooled connection**: `advertisement_analytics` đủ **14 cột**, đúng kiểu/nullability/default, JSONB payload/evidence fingerprints, context/scope/benchmark fingerprint, calculated/expiry/is_valid; **5 constraint validated** (PK, 2 FK cascade, UNIQUE advertisement/provider/context, CHECK fingerprint) và **5 index valid/ready** (3 khai báo + PK/UNIQUE). Giữ đúng evidence **19 cột/9 CHECK/2 FK/5 index** và estimates **26 cột/8 CHECK/3 FK/6 index**. Hai CHECK evidence mở rộng được kiểm tra trực tiếp bằng biểu thức chỉ đọc cho 13 metric hợp lệ, metric không hỗ trợ và currency rỗng/đủ/thiếu độ dài.
- Toàn schema `public`: **116 valid/ready indexes**, **190 validated constraints** (122 CHECK, 27 FK, 19 PK, 22 UNIQUE; gồm `alembic_version`).
- Smoke pooled chỉ đọc: **2 lượt advanced estimation** (`persist=False`), **32 lượt filter/sort spend/reach** (min/max/kết hợp, asc/desc), **8 lượt Library** (`all`/`new_5d`/`active`/`stopped`), trên registry policy mặc định fail-closed và policy tạm trong bộ nhớ chỉ dùng đọc. **24 transaction read-only**, có SQL guard chặn lệnh ghi; không thay cấu hình hoặc quyền ingestion production.
- Contract analytics đủ **15 metric**, serialize/validate giữ nguyên null/status/reason. Evidence đọc từ Neon rỗng, benchmark registry mặc định rỗng; spend/daily spend/reach/cost per reach/clicks/CPC/conversations/cost per conversation và projection đều **null có reason**, không biến thành 0. Cả ba target Reach/Clicks/Conversations giữ projection null khi thiếu đơn giá. Sáu loại benchmark trả `missing_verified_<kind>_benchmark`; cấu trúc scenario yêu cầu đủ **Low/Base/High**.
- **Giới hạn smoke:** database rỗng nên không có kết quả số Low/Base/High hoặc phép tính chi phí thực tế để đối chiếu trên Neon. Bằng chứng số học/scenario vẫn là bộ **920 tests passed, 0 skipped** đã nghiệm thu local; finalize **không chạy lại pytest**, không tạo benchmark/evidence/ADS giả để lấp dữ liệu.
- Trước/sau smoke: **20 bảng ứng dụng đều 0 bản ghi**, registry benchmark **0**, toàn bộ **12 cờ live/source/collector/sync/cleanup/vision/video-url False**. Đối chiếu SHA-256 xác nhận **265 file ngoài tài liệu** (gồm source/tests/migration/config và `.env`) giữ nguyên trong finalize. Secret/runtime-artifact scan cuối **0 findings/34 files**; `git diff --check` sạch. Code TASK 11.1 hiện có được giữ nguyên để commit/push cùng tài liệu nghiệm thu.

## Giới hạn triển khai

**Neon schema đã nghiệm thu ở `d4ca08fcb15b`; dữ liệu/benchmark production vẫn rỗng.** Chưa hiệu chuẩn mô hình bằng dữ liệu live, chưa triển khai giao diện hoặc workflow TASK 12/13/17/18; giữ nguyên toàn bộ yêu cầu mở rộng của các TASK này trong `MASTER_PLAN.md`. Finalize chỉ ghi DDL/Alembic qua direct URL; smoke qua pooled chỉ đọc. Không reset Neon, tạo benchmark giả, gọi AI/ADS API, tiêu tốn credit, bật live requests, sửa ToolNet ADS API, deploy hoặc thực hiện TASK 12.

## Analytics V3 ngày 04/12/2026

Mỗi chỉ số có điều kiện tính, đơn vị và khoảng thấp, cơ sở, cao riêng. Ngân sách ngày đã xác minh hoặc chi tiêu nguồn có thể khởi đầu phép tính khi chưa có lượt hiển thị. Mô phỏng chạy theo ngân sách người dùng, CPM, tần suất, CTR và CVR có mẫu số xác định. Bảng trên trang chi tiết và thẻ quảng cáo đọc cùng hợp đồng. Kết quả nghiệm thu và giới hạn dữ liệu sản xuất được ghi trong mục Analytics V3 của [MASTER_PLAN](../MASTER_PLAN.md).


Nghiệm thu production ngày 04/12 đã đối chiếu từng giá trị trên trang chi tiết VN với kết quả thư viện, chạy hai bộ giả định qua giao diện mobile và kiểm tra Reach EU trên quảng cáo PL. Library ID yêu cầu ban đầu vẫn trả HTTP 404. Không nạp thêm quảng cáo. Trên VPS, 121 test Backend liên quan và 6 test PostgreSQL cho Admin/Campaign đã đạt. Một lần chạy rộng hơn trên kho test local có dữ liệu sẵn đã gặp các assertion yêu cầu kho ban đầu trống. Bộ đầy đủ chạy trên PostgreSQL sạch của CI.

## Hiệu chỉnh benchmark công khai tại d0ff9e5 ngày 04/12/2026

Registry dùng phạm vi Việt Nam, Meta, ngành F&B, mục tiêu tin nhắn. Các giá trị trong bảng là mốc từ từng nghiên cứu tình huống. Cỡ mẫu nhỏ và sự khác biệt giữa nhà hàng, cửa hàng đồ ăn nhẹ và một quảng cáo cụ thể giới hạn khả năng suy rộng. Ngày rà soát là 04/12/2026. Phiên bản `vn-fb-20261204` áp dụng cho kỳ đo từ 30/11/2026, hết hiệu lực ngày 01/03/2027 để Admin rà soát lại. Đây là thời hạn áp dụng nội bộ.

| Mốc | Thấp | Cơ sở | Cao | Dữ liệu và phạm vi |
| --- | ---: | ---: | ---: | --- |
| CPM (VND) | 65.083,59 | 70.534,49 | 86.593,02 | 3 chiến dịch tin nhắn F&B, tổng hợp mọi định dạng. [PQC Digital, trang 28](https://pqcdigital.vn/wp-content/uploads/2025/07/profile-pqc-digital.pdf#page=28) |
| Tần suất | 1,110611 | 1,131581 | 1,186094 | Cùng 3 chiến dịch. [PQC Digital, trang 28](https://pqcdigital.vn/wp-content/uploads/2025/07/profile-pqc-digital.pdf#page=28) |
| CVR hội thoại / tiếp cận | 0,612131% | 0,996419% | 1,199199% | 4 chiến dịch tin nhắn lớn nhất của Gánh Hàng Rong. [NHÀ Agency](https://nhaagency.digital/cases/ghr) |
| CTR | 5,8% | 5,8% | 5,8% | Một giá trị cấp chiến dịch sau khi chuyển sang tin nhắn. Báo cáo không tách loại nhấp hoặc định dạng. [QC MKT](https://huynhquoccuong.com/dich-vu/quang-cao-facebook/da-nang) |
| CTR ảnh | 5,8% | 5,8% | 5,8% | Chiến dịch tin nhắn dùng bộ ảnh mới của nhà hàng Kyoto. [ReboostLab](https://www.reboostlab.com/chien-luoc-quan-tri-tai-san-thi-giac-fb-giai-phap-toi-uu-chi-phi-quang-cao-chuan-hoa-van-hanh-bep-va-dot-pha-doanh-thu-cho-nha-hang-quan-cafe/) |
| Ngân sách để mô phỏng (VND/ngày) | 600.000 | 600.000 | 600.000 | 450 triệu × 20% × 60% / 90 ngày cho nhóm quảng cáo Messenger. Nghiên cứu đồ ăn nhẹ tại TP.HCM, công bố 24/09/2026. [Minh Hiệu MKT](https://minhhieumkt.com/case-study-chay-ads-facebook-nganh-thuc-pham-2026/) |

Ba dòng báo cáo PQC trong giai đoạn 10/04–01/07/2025 lần lượt ghi (chi VND, hiển thị, tiếp cận) bằng (4.317.580, 66.339, 59.732), (1.792.389, 20.699, 17.851), (1.185.484, 16.393, 13.821). Hai cận là min/max của tỷ số từng dòng. Cơ sở CPM là tổng chi chia tổng hiển thị × 1.000. Cơ sở tần suất là tổng hiển thị chia tổng tiếp cận từng chiến dịch. Một người có thể xuất hiện ở nhiều chiến dịch. [Bảng chiến dịch gốc](https://pqcdigital.vn/wp-content/uploads/2025/07/profile-pqc-digital.pdf#page=28)

Bốn cặp (hội thoại, tiếp cận) lần lượt là (595, 58.874), (276, 40.553), (132, 21.564), (1.198, 99.900) trong tháng 4, 6, 7 và 9/2026. Cơ sở là 2.201 / 220.891, với hai cận từ bốn tỷ số riêng. Khoảng quan sát trong registry bao trọn các tháng do báo cáo chỉ công bố tháng. [NHÀ Agency, cập nhật tháng 11/2026](https://nhaagency.digital/cases/ghr)

Với một giá trị công bố, cả ba kịch bản dùng cùng giá trị. Mức tin cậy của sáu bản ghi là thấp. Nếu thiếu số chi theo từng quảng cáo/ngày, thẻ mô phỏng cho biết giả định dành trọn ngân sách chung cho một quảng cáo trong số ngày quan sát. Các chỉ số hiệu suất của đối thủ tiếp tục phụ thuộc vào bằng chứng riêng. Admin có thể sửa hoặc thu hồi từng bản ghi theo quy trình hiện hành.


## Phân tích tự động sau khi tách Campaign Planner

Trang chi tiết và cửa sổ mở từ thẻ quảng cáo dùng cùng giao diện hiệu suất. Tổng chi và tiếp cận được xác định từ số liệu nguồn hoặc lượng phân phối của quảng cáo kết hợp đơn giá, tần suất cùng phạm vi. Ngân sách dự kiến cần mục tiêu có căn cứ. Trường còn thiếu được ghi rõ trong bảng 15 chỉ số. CTR của Gateway có thể được sử dụng trực tiếp khi nguồn xác định thị trường và đơn vị tỷ lệ.

Backend xử lý được snapshot của phiên bản trước bằng bằng chứng nguồn đã lưu. Kết quả phân tích đối thủ bỏ ngân sách mô phỏng khỏi hợp đồng trả về. Campaign Planner tiếp tục sử dụng API lập kế hoạch, Benchmark Registry, dự báo theo ngân sách và dự báo theo mục tiêu.
