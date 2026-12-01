# TASK 02 — ADS Search Engine

Đã triển khai Search Engine dùng Gateway Client hiện tại. Không thêm HTTP client,
provider adapter, frontend, database hay lời gọi AI. Không triển khai dịch vụ.

## Chức năng và cách dùng

Các thao tác đều nhận schema Pydantic; dữ liệu không hợp lệ bị từ chối trước request.
Inject `GatewayClient` hiện có vào `SearchService`. Mỗi thao tác hợp lệ gọi Gateway
đúng một lần; lỗi validation không gọi Gateway.

```python
from backend.app.services.search import (
    AdDetailsQuery,
    PageAdsQuery,
    SearchQuery,
    SearchService,
)


async def search_example(gateway):
    service = SearchService(gateway)
    query = SearchQuery(
        keyword="máy sấy Electrolux",
        mode="product",  # keyword / product / exact
        country="VN",
        active_status="active",  # active / inactive / all
        media_type="video",  # image / video / all
        provider="toolzerhub",
        page_size=10,
    )
    first = await service.search(query)

    # Chỉ thực hiện khi bên gọi yêu cầu trang tiếp theo.
    if first.data.has_next_page:
        second = await service.next_page(query, first.data.pagination)

    # Detail chỉ chạy khi được yêu cầu. Page ID có thể truyền từ kết quả tìm kiếm.
    if first.data.items:
        ad = first.data.items[0]
        detail = await service.get_ad_details(
            AdDetailsQuery(library_id=ad.library_id, page_id=ad.page_id)
        )

    page = await service.get_page_ads(PageAdsQuery(page_id="390628114481848"))
    return first, page
```

Ví dụ trên là cách tích hợp, không được chạy bằng credential thật trong TASK 02.
Không thay đổi `.env` hay bật `ADS_LIVE_REQUESTS_ENABLED`.

## Contract và bộ lọc

Đã đối chiếu **chỉ đọc, offline** với các định nghĩa cục bộ:

- `/root/ToolNet-ADS-API/app/schemas/ads.py`.
- `/root/ToolNet-ADS-API/app/schemas/requests.py`.
- Phần ánh xạ filter của ToolzerHub và giới hạn page size trong service ADS API.

Schema response tại Gateway Client khớp tập field của `NormalizedAd`, `AdMedia`,
`MetricRange`, `NormalizedSearchResult` của ADS API. Source của Search Engine và
bộ kiểm thử không phụ thuộc project ADS API khi chạy.

| Dữ liệu | Field chuẩn ADS API được giữ lại |
| --- | --- |
| Library ID, Page ID, Fanpage | `library_id`, `page_id`, `page_name`, `page_url` |
| Tiêu đề, nội dung | `title`, `body`, `description` |
| Ngày và trạng thái | `start_date`, `end_date`, `is_active` |
| Ảnh, video | `media[].type`, `media[].url` |
| Thumbnail | `media[].thumbnail_url` |
| CTA, landing URL | `cta_text`, `landing_url` |
| Impressions | `impressions.lower`, `impressions.upper`, hoặc `null` |
| Nguồn và nền tảng | `provider`, `platforms` |

Mặc định dùng ToolzerHub, quốc gia VN. Profile ToolzerHub cho phép country,
active status, media image/video/all, exact phrase, page size **1–10**, cursor.
Giới hạn trên đã được xác nhận trong contract provider cục bộ; không tự giảm
page size hay bỏ filter. Media `meme` không được cung cấp trong Search Engine.

`FilterValidator.capabilities(provider)` cung cấp profile hiện dùng.
Provider chưa có profile bị từ chối. Provider khác chỉ được dùng khi inject
`ProviderCapabilities` đã xác nhận; có thể cấu hình filter riêng theo operation,
danh sách country/status/media và giới hạn page size. Không gọi `/providers`
trước mỗi search, không tự suy diễn filter từ tên capability của provider.

## Relevance và phân trang

- Chuẩn hóa NFKD, chữ thường, dấu tiếng Việt, `đ → d`, khoảng trắng và dấu câu.
- Keyword/exact: title tối đa 45 điểm, body 35, exact phrase 20.
- Product: khớp tên sản phẩm trong title/body tối đa 35 điểm, title 25,
  body 20, exact phrase 20; cụm sản phẩm đầy đủ trong title được ưu tiên.
- Exact phrase giữ thứ tự từ và ranh giới token, không nối title với body.
  Ngoài gửi `exact_match=true`, service kiểm tra lại cụm từ trên trang nhận được.
- Tổng relevance 0–100; tie giữ thứ tự Gateway. Fanpage/detail không có truy vấn
  văn bản nên không tự gán relevance.
- Relevance chỉ thể hiện mức liên quan văn bản, không đánh giá hiệu quả quảng cáo.
  Không tạo lượt xem, doanh thu, chi phí hoặc số impressions còn thiếu.

Cursor là opaque string. Service giữ nguyên cursor Gateway trả về và không
tự tạo cursor. `has_more=false` chặn lấy trang tiếp dù Gateway còn cursor cuối;
`has_more=true` thiếu cursor bị coi là response lỗi. Nếu `has_more=null`, sự tồn
tại của cursor xác định khả năng lấy tiếp.

`PaginationState` chứa dấu vân tay truy vấn/filter và Library ID đã gặp; có thể
serialize bằng `model_dump_json()` rồi phục hồi bằng `model_validate_json()`.
`next_page()` kiểm tra truy vấn/filter và loại trùng cả giữa các trang. Khi dùng
cursor thủ công mà không truyền state, chỉ bảo đảm loại trùng trong trang đó.
State thuộc bên gọi, không lưu database. Số Library ID trong state tăng theo
số kết quả đã duyệt.

Giữ nguyên cache `hit/miss/stale/bypass`, request ID và metadata Gateway.
`count` là số item sau lọc/xếp hạng; `duplicate_count` cộng số trùng loại cục bộ,
`skipped_count` giữ số Gateway cung cấp. Không lấy thêm trang để bù item đã loại.

## Exception và bảo vệ request

- Bộ lọc/provider không hỗ trợ: lỗi validation 422 trước HTTP.
- Cache busy: giữ `CACHE_BUSY`/409.
- Quota: `QUOTA_EXCEEDED`/429; provider lỗi: `PROVIDER_UNAVAILABLE`/503.
- Response sai schema, sai provider, sai ad/page hoặc cursor lặp: lỗi Gateway 502.
- Thiếu Page ID để lấy detail: `PAGE_CONTEXT_REQUIRED`/422; không tự lookup.
- Detail rỗng: `AD_NOT_FOUND`/404.

Tái sử dụng hệ thống `ToolNetError` và error handler hiện có; thông báo không
chứa credential hoặc body lỗi provider. Không retry POST, không fallback provider,
không gọi detail hàng loạt. Gateway từ chối transport thật khi live requests tắt;
HTTP Mock vẫn hoạt động với flag tắt.

## Kiểm thử đã chạy

```bash
.venv/bin/python -m pytest -q \
  --cov=backend.app.services.search --cov-branch --cov-report=term-missing
.venv/bin/mypy backend/app/services/search --follow-imports=silent
.venv/bin/ruff check backend/app/services/search backend/app/providers/gateway \
  tests/conftest.py tests/fixtures/gateway.py tests/unit/test_search_*.py \
  tests/unit/test_gateway_client.py
```

Kết quả: **123 passed**, độ bao phủ Search Engine tính cả branch **98%**.
Mypy và Ruff lint pass. Có một `StarletteDeprecationWarning` từ TestClient của
bộ test error handler hiện có; không ảnh hưởng kết quả.

Bao gồm keyword/product/exact, Unicode có/không dấu, filter hợp lệ/không hỗ trợ,
provider được chọn, relevance, media và impressions chuẩn, loại trùng trong/giữa
trang, cursor và đổi filter, trang rỗng, detail, cache, quota, timeout và provider lỗi.
HTTP dùng `httpx.MockTransport`; fixture gốc là `data/raw/test_ads.json`.
Test chặn socket và DNS thật, đồng thời giữ live requests tắt.

Đã chạy thêm kiểm tra tương thích offline: chuẩn hóa chính fixture gốc bằng
normalizer ADS API cục bộ, xác nhận **toàn bộ 10 item khớp fixture mock**, và đưa
response chuẩn này qua SearchService bằng đúng một request HTTP mock.
Không gọi endpoint thật hay tải URL ảnh/video.

## File được tạo hoặc sửa trong TASK 02

Tạo:

- `backend/app/services/search/service.py`
- `backend/app/services/search/schemas.py`
- `backend/app/services/search/filters.py`
- `backend/app/services/search/relevance.py`
- `backend/app/services/search/pagination.py`
- `backend/app/services/search/exceptions.py`
- `tests/conftest.py`
- `tests/__init__.py`
- `tests/fixtures/__init__.py`
- `tests/fixtures/gateway.py`
- `tests/unit/test_search_service.py`
- `tests/unit/test_search_relevance.py`
- `tests/unit/test_search_contract.py`
- `pytest.ini`
- `docs/TASK_02_ADS_SEARCH_ENGINE.md`

Sửa:

- `backend/app/services/search/__init__.py`: export giao diện service/schema.
- `backend/app/providers/gateway/schemas.py`: contract response chuẩn và opaque cursor.
- `backend/app/providers/gateway/client.py`: phân biệt quota/provider lỗi, chặn live khi tắt.
- `backend/app/providers/gateway/exceptions.py`: lỗi quota/provider.
- `backend/app/providers/gateway/__init__.py`: export lỗi mới.
- `tests/unit/test_gateway_client.py`: kiểm thử chặn live transport.
- `.gitignore`: chỉ cho phép version fixture `data/raw/test_ads.json`; không sửa fixture gốc.

Các file Gateway/backend có sẵn đang ở trạng thái untracked từ trước task;
danh sách trên chỉ phản ánh phần task này thực sự tạo hoặc sửa.

## Giới hạn còn lại

1. Chưa kiểm thử production theo ràng buộc không gọi API thật; contract đã đối
   chiếu offline. Không xác nhận tình trạng provider/quota/cache production.
2. Gateway bắt buộc Page ID khi lấy detail. Service nhớ tối đa 1.000 cặp
   provider/Library ID → Page ID trong bộ nhớ của instance từ kết quả trước đó.
   Khi chưa biết Page ID, context bị loại hoặc instance đổi, bên gọi phải cung cấp
   Page ID; không phát sinh lookup trả phí.
3. Xếp hạng chỉ trong trang đã nhận. Chuẩn hóa có/không dấu và exact matching
   áp dụng offline trên kết quả provider trả; khả năng tìm được toàn bộ quảng cáo
   có liên quan phụ thuộc truy vấn/provider upstream. Không quét toàn bộ kho.
4. Mặc định chỉ có profile ToolzerHub đã xác nhận, tối đa 10 kết quả/trang.
   Provider khác cần capability profile đúng contract trước khi sử dụng.
