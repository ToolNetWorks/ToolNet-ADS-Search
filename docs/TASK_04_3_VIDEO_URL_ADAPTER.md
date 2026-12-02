# TASK 04.3 — Video URL & Reels Adapter

Ngày kiểm chứng: **2026-12-02**. Trạng thái framework/protocol/schema:
**DONE OFFLINE**; các nguồn thực tế còn **BLOCKED** như bảng bên dưới.
Commit triển khai: **`6e209665d6076436cbc3eca1ac9821c7afedceee`**.
Commit sửa lifecycle/IPv6 sau kiểm chứng bổ sung: **`d124a54`**.
Báo cáo và MASTER_PLAN được commit riêng sau nghiệm thu.
TASK 04 tổng thể giữ **IN PROGRESS** vì thiếu contract/quyền nguồn mạng xã hội.
Chưa có nền tảng nào **LIVE VERIFIED**.

## Kiểm tra hạ tầng và contract hiện có

Đã kiểm tra chỉ đọc, có giới hạn, trước khi xây module:

- Trong môi trường VPS đang truy cập thấy `/root/ToolNet-ADS-API` và
  `/root/ToolNet-ADS-Search`; không thấy backend Facebook/Instagram/TikTok trong
  các thư mục project tiêu chuẩn được kiểm tra. Docker không liệt kê container.
  Không suy rộng kết quả này thành kiểm chứng các máy chủ/dịch vụ ToolNet khác.
- `/root/ToolNet-ADS-API/app/api/v1/routes.py` khai báo providers và ADS
  search/details/page; không có endpoint tải/phân giải video được xác minh.
- `/root/ToolNet-ADS-API/app/schemas/ads.py` có contract
  `AdMedia(type: image|video, url, thumbnail_url)`; phía Search đã có schema
  tương thích. Đây là bằng chứng field URL media, không phải giấy phép tải video,
  danh sách CDN được phép, contract downloader hoặc thời hạn signed URL.
- TASK 04.1/04.2 đã có xử lý file local, chọn frame, Vision client và tạo query.
  Tái sử dụng nguyên các engine này; không tạo scraper/downloader mạng xã hội
  trùng lặp, không sửa project nguồn và không gọi endpoint video thật.

| Nguồn | Contract xác minh được | Trạng thái |
|---|---|---|
| Facebook Reels / Video | Chỉ nhận diện hostname/path permalink; chưa có contract API video/quyền backend ToolNet. | **BLOCKED**; interface adapter disabled mặc định, bật flag cũng không tự có endpoint. |
| Instagram Reels | Chỉ nhận diện permalink; chưa có contract API/quyền nguồn. | **BLOCKED**; adapter interface, không scraper. |
| TikTok Video | Chỉ nhận diện permalink có video ID; chưa có contract API/quyền nguồn. | **BLOCKED**; adapter interface, không browser/JS/downloader dự phòng. |
| Direct HTTPS video | Protocol GET streaming, status/header/container được kiểm thử bằng source fixture có contract/quyền riêng. Chưa đăng ký hostname/quyền nguồn production. | Protocol **DONE OFFLINE**; nguồn thực tế **BLOCKED** đến khi backend đăng ký grant đã được review. |
| ADS API media URL | Schema `AdMedia` đã đối chiếu source; luồng nhận record có sẵn → generic media GET được mock. Schema không cấp quyền tải từ CDN. | Tích hợp schema **DONE OFFLINE**; hostname/quyền tải nguồn thực tế **BLOCKED**. |

Không có endpoint/credential source mới trong cấu hình. Không coi một flag bật,
một URL công khai hoặc contract-shaped object do khách gửi là quyền truy cập.

## Module và pipeline

Toàn bộ nằm trong `backend/app/services/media/sources/`:

| File | Vai trò |
|---|---|
| `base.py` | Interface source adapter, mặc định báo thiếu contract. |
| `registry.py` | Gate theo feature flag và contract; social adapter chưa có implementation không thể được kích hoạt chỉ bằng một object contract. |
| `resolver.py` | Nhận diện permalink Facebook/TikTok/Instagram, ID và URL chuẩn; Direct theo exact hostname đã đăng ký. |
| `security.py` | HTTPS/exact hosts, public DNS pinning, network backend, kiểm tra peer trước HTTP/sau TLS. |
| `downloader.py` | Bounded streaming, redirect policy, deadline/concurrency, file tạm và cleanup. |
| `schemas.py` | Contract/grant nội bộ, metadata source và output công khai. |
| `exceptions.py` | Error code/message không chứa URL, credential, raw response hoặc path. |
| `adapters/facebook.py`, `instagram.py`, `tiktok.py` | Interface BLOCKED; không có endpoint bịa hoặc downloader xã hội. |
| `adapters/direct.py` | Generic HTTPS media GET chỉ khi có grant backend và exact allowlist. |
| `service.py` | `VideoURLRecognitionService`, nối vào service nhận diện hiện có. |

```text
Video URL
→ VideoURLResolver
→ Registry + Source Adapter (enabled + verified contract + permission)
→ Authorized Media Download
→ VideoProductRecognitionService (TASK 04.1 + 04.2)
→ Keywords
→ SearchQuery (chỉ chuẩn bị, không gọi ADS Search)
```

`recognize_ad_media(AdMedia)` nhận record video đã có từ Gateway, không tự gọi
ADS API để lấy record, detail hoặc trang mới. Một lần nhận diện vẫn chỉ tối đa
một Vision POST với 1–4 frame; không retry POST, không tự chạy SearchQuery.

`SourceContract` là cấu hình do backend tin cậy đăng ký sau review, gồm exact
media hosts (kể cả CDN redirect), bằng chứng contract và tham chiếu quyền truy
cập. Không có route nhận grant từ khách hàng; không có host/grant production
mặc định. Header credential nếu được contract cho phép chỉ dùng trên
`credential_host` cụ thể; không hỗ trợ Cookie cá nhân hoặc Host/Proxy headers.
Tham chiếu quyền là bằng chứng cần chủ nguồn review, không tự xác minh quyền
pháp lý bằng phần mềm hoặc tự biến nguồn thành LIVE VERIFIED.

## URL, SSRF và credential

- Chỉ HTTPS, port mặc định/443, DNS hostname ASCII đúng cấu trúc; exact set
  membership thay cho startswith/contains. Từ chối userinfo, whitespace/control,
  backslash, host giả mạo, trailing dot, URL sai hoặc IP literal. Không xử lý
  shortener/share URL chưa có contract, không mở browser/chạy JavaScript.
- Social permalink chuẩn hóa về ID/path đã biết, bỏ tracking/fragment và query
  không cần thiết; Facebook watch giữ `v`. URL media giữ nguyên path/query dùng
  để fetch, kể cả percent encoding, key trùng và chữ ký; không tự bỏ tham số vì
  chưa biết chúng có thuộc chữ ký hay không.
- Output Direct/ADS media chỉ có `https://host/[media]`, bỏ toàn bộ query/path
  có thể chứa token. Đây là nhãn nguồn đã redacted, không phải link fetch mới.
  Fetch URL chỉ dùng nội bộ và không có trong repr/output của pipeline.
- Mỗi hop kiểm tra exact media allowlist và toàn bộ DNS answer; từ chối mixed
  public/private, loopback, link-local, metadata, multicast, reserved, IPv6
  site-local, IPv4-mapped IPv6 và các prefix chuyển tiếp IPv6 có thể che địa chỉ
  IPv4. Không có DNS answer hợp lệ thì fail closed.
- Chọn một IP public đã kiểm tra, kết nối bằng **numeric IP** để không resolve
  hostname lần hai ở bước connect; không retry qua IP khác. Kiểm tra địa chỉ peer
  thực từ socket trước khi gửi HTTP và sau TLS, phải đúng IP đã pin. Thiếu peer
  metadata cũng bị chặn. SNI/Host vẫn là hostname nguồn, chứng chỉ CA và hostname
  được xác minh bình thường; không disable TLS verification.
- Mỗi redirect được kiểm tra lại URL/allowlist/DNS và pin connection mới; mặc
  định tối đa 3 redirect. Redirect không hợp lệ/downgrade/userinfo/internal hoặc
  vượt giới hạn bị chặn; không theo Location ngầm bằng HTTP client.
- Credential chỉ gửi khi host ban đầu khớp `credential_host`; khi chuyển host,
  xóa credential và không phục hồi nếu quay lại host đầu. Không gửi Referer,
  không có cookie jar hoặc forwarding credential sang hostname khác.
- Dùng public interface `httpcore` 1.0 (đã có 1.0.9 trong lockfile, thêm khai báo
  trực tiếp vì module sử dụng), không thêm dependency nặng. Không proxy/UDS,
  không đọc credential từ môi trường; SSL context có `trust_env=False`. Gọi
  transport trực tiếp để không ghi signed URL qua request log của AsyncClient.
- Test MockTransport chỉ giả lập HTTP; kiểm tra pin/actual peer/TLS/SNI riêng
  bằng network backend giả và HTTP/1.1 response, không mở socket thật. Đây chưa
  phải nghiệm thu TLS/CDN/provider trên mạng production.

## Download budget và lifecycle

- Chỉ một GET cho mỗi hop, không HEAD thăm dò hoặc retry/fallback tự động.
  HTTP lỗi, authentication/quota, timeout hoặc response sai kết thúc tác vụ.
- Body streaming chunk tối đa 64 KiB và prefix kiểm tra container tối đa 4 KiB;
  ghi file theo chunk bằng helper `run_sync` hiện có, không giữ cả video trong RAM.
- Kiểm tra Content-Length nếu có, từ chối malformed/duplicate/mismatch và dừng
  trước đọc khi biết vượt cap; đếm bytes thực tế cho cả stream không có length.
  Không ghi chunk vượt `VIDEO_MAX_BYTES` (mặc định 100 MiB).
- Chỉ nhận `video/mp4`, `video/quicktime`, `video/webm`, encoding identity;
  đối chiếu container thật bằng `sniff_container` hiện có. Không tự chấp nhận
  HTML, playlist, DRM, gzip hoặc octet-stream khi chưa có contract tương ứng.
- Video hỏng/duration quá `VIDEO_MAX_DURATION` (mặc định 180 giây) bị engine
  TASK 04.1 từ chối trước Vision. Không viết lại probe/decoder hoặc vượt xác thực,
  DRM/paywall/giới hạn nguồn để cố lấy video.
- Deadline download gồm chờ concurrency, DNS, connect, stream và ghi file;
  timeout kết nối/đọc mỗi pha là min(10 giây, download deadline). Adapter resolve
  và download có deadline riêng; xử lý local/Vision giữ timeout TASK 04.1/04.2,
  không tuyên bố 60 giây là deadline chung toàn pipeline.
- Gate dùng chung giữa instance trên cùng event loop; giữ permit đến khi caller
  nhận diện xong để giới hạn file tải còn sống. Đổi limit mâu thuẫn trên cùng
  loop bị từ chối. Chưa có distributed limiter; worker/process nhân concurrency.
- Thư mục tạm riêng mode 0700; xóa khi thành công, lỗi hoặc cancellation, gồm
  cancellation trong Vision. Không trả local path hoặc lưu media vĩnh viễn.
  TASK 04.1 tạo bản copy tạm của chính nó, nên default một job có thể tạm giữ
  hai bản video bị giới hạn bytes, không phải chỉ một bản trên disk.
- Downloader sở hữu việc đóng raw stream, response và transport. Cleanup chạy
  trong task được shield/join; sau khi dọn xong vẫn truyền cancellation/timeout
  cho caller, không đi tiếp redirect hoặc nhận diện. Transport luôn được đóng
  kể cả khi response close lỗi; không dùng cơ chế auto-close lúc EOF của
  `Response.aiter_raw()` vì cancellation có thể ngắt close giữa chừng.

## Configuration và output

`.env.example`/Settings bổ sung, mặc định toàn bộ nguồn tắt:

```dotenv
VIDEO_URL_ENABLED=false
VIDEO_DOWNLOAD_TIMEOUT=60
VIDEO_DOWNLOAD_MAX_REDIRECTS=3
VIDEO_DOWNLOAD_MAX_CONCURRENT_JOBS=1
VIDEO_SOURCE_FACEBOOK_ENABLED=false
VIDEO_SOURCE_TIKTOK_ENABLED=false
VIDEO_SOURCE_INSTAGRAM_ENABLED=false
VIDEO_SOURCE_DIRECT_ENABLED=false
```

Download timeout > 0 và tối đa 300 giây; redirects 0–5; concurrency 1–4.
Tận dụng toàn bộ byte/duration/frame/Vision limits hiện có. ADS media dùng flag
Direct và cần grant `ads_api` riêng, không được tự kế thừa grant `direct`.

Output gồm đúng: `source_platform`, `source_video_id` (null nếu contract không
cung cấp), `normalized_source_url` đã redacted, `video_sha256`,
`duration_seconds`, `recognition`, `keywords`, `search_queries`,
`processing_time_ms` (gồm pipeline và cleanup). Không có temporary path,
media bytes, API key, Cookie hoặc signed URL nhạy cảm.

## Kiểm thử và nghiệm thu

Test dùng DNS mock, MockTransport, network backend giả, fixture video FFmpeg và
Vision Mock hiện có; test suite còn chặn socket/DNS và đặt flag URL/AI/ADS về false.
Đã kiểm tra permalink của từng nền tảng, URL/host giả, public/private IPv4/IPv6,
DNS rebinding/mixed answers, connected peer, TLS/SNI, redirect nội bộ/vượt giới
hạn, credential scope, length/bytes/content/container, video hỏng/quá duration,
timeout/cancel/concurrency/cleanup và URL → local video → Vision Mock → SearchQuery.
Spy cấm ADS Gateway và kiểm tra một GET mỗi hop/một Vision POST, không retry.

```bash
.venv/bin/python -m pytest -q tests/unit/test_video_source_*.py \
  tests/unit/test_media_*.py tests/unit/test_vision_*.py --tb=short
.venv/bin/python -m pytest -q \
  --cov=backend.app.services.media --cov=backend.app.services.vision \
  --cov-branch --cov-report=term-missing --tb=short
.venv/bin/ruff check backend/app/services/media/sources backend/app/core/config.py \
  tests/conftest.py tests/fixtures/video_sources.py tests/unit/test_video_source_*.py
.venv/bin/mypy backend/app/services/media backend/app/core/config.py \
  tests/conftest.py tests/fixtures/video_sources.py tests/unit/test_video_source_*.py \
  --follow-imports=silent
git diff --check
```

Kết quả nghiệm thu ban đầu (trước kiểm chứng bổ sung bên dưới):

- Bộ test mới và regression Media/Vision: **393 passed**.
- Full pytest nghiệm thu chạy **đúng một lần**: **516 passed, 0 skipped**, gồm
  **165 test mới** so với baseline 351; thời gian **45.79 giây** trên Python
  3.12.3, FFmpeg/FFprobe 6.1.1-3ubuntu5. Một StarletteDeprecationWarning cũ từ
  TestClient, không sửa các lỗi style cũ ngoài phạm vi.
- Coverage tổng Media/Vision gồm branch: **96%**, giữ baseline 96%; resolver
  **99%**, security **94%**, downloader **95%**, URL service **95%**. Engine
  xử lý video và Vision hiện có không bị viết lại hoặc sửa source.
- Scoped **Ruff pass**, **Mypy pass trên 32 file Python** (26 backend, 6 test/
  fixture), `git diff --check` pass. Không gọi AI/API quảng cáo/video nguồn thật.
- Đã kiểm tra allowlist và quét **23 file implementation/config/test staged +
  2 file tài liệu, 0 secret findings**. Pattern gồm private key, API/GitHub/AWS
  token, JWT, credential trong URL và literal credential; userinfo cố ý sai
  trong rejection fixture được review là dữ liệu giả. Không stage `.env`,
  credential, video/frame hoặc artifact runtime. Đây là scan thay đổi của task,
  không phải audit toàn bộ lịch sử repository.

## Kiểm chứng bổ sung lifecycle và IPv6

Đối chiếu lại TASK 04.3 trên cùng VPS ngày **2026-12-02**, tái sử dụng triển khai
đã có; không viết lại engine 04.1/04.2. Kiểm tra chỉ đọc project/thư mục chuẩn,
Docker và source ADS API không phát hiện contract video nguồn mới. Bảng contract
và blocker ở trên vẫn giữ nguyên; không gọi endpoint video hoặc AI/ADS thật.

- Chặn thêm toàn bộ IPv6 site-local `fec0::/10`: `ipaddress.is_global` có thể trả
  true cho dải này, vì vậy phải kiểm tra `is_site_local` riêng. Kiểm tra cả IP
  đơn và DNS answer trộn public/site-local, trước HTTP request.
- Sửa cleanup khi timeout/cancellation trùng lúc đóng response ở EOF hoặc
  redirect: chờ close xong, truyền lỗi hủy/deadline và không fetch hop tiếp hay
  yield file cho nhận diện. Transport được đóng trong `finally` kể cả response
  close lỗi; file tạm và concurrency permit vẫn được giải phóng.
- Bổ sung **8 ca kiểm thử** cho các tình huống trên; 7 ca tái hiện lỗi trước
  sửa. Bộ test nguồn URL riêng đạt **173 passed**. Scoped Ruff pass, Mypy pass
  trên **32 file Python**. Không thay engine Video Processing/Vision hoặc cấu
  hình live mặc định.
- Nghiệm thu bản sửa `d124a54`: test mới và regression Media/Vision **401
  passed** (34.82 giây). Full pytest trong lần kiểm chứng này chạy **một lần**:
  **524 passed, 0 skipped** (46.24 giây), tăng 8 so với lần nghiệm thu ban đầu
  516 và tăng 173 so với baseline TASK 04.2 là 351. Coverage Media/Vision gồm
  branch **96%**; downloader **94%**, security **94%**. Giữ một
  StarletteDeprecationWarning hiện hữu, không có lỗi test.
- `git diff --check` pass. Quét secret trên **4 file source/test + 2 tài liệu
  staged: 0 findings**, chỉ miễn dữ liệu giả đã review trong rejection/redirect
  test; không commit credential, video hay artifact runtime. Quét lại toàn bộ
  6 file thay đổi đã commit trước push; đây là scan pattern trong phạm vi task.

## Blocker và điểm tiếp tục

Cần cung cấp source/tài liệu contract chính thức và quyền sử dụng backend video
ToolNet cho Facebook, Instagram, TikTok; với Direct/ADS CDN cần grant hostname,
quyền media, MIME/redirect/auth và giới hạn nguồn đã được xác minh. Chỉ sau đó
mới triển khai adapter cụ thể hoặc đăng ký nguồn thực, chưa tự thực hiện live.
TASK 04 vẫn IN PROGRESS và tiến độ **3/19**; giữ nguyên Keyword/Local-first/ADS
Discovery v0.3. Không triển khai TASK 05, DB, frontend hoặc deploy trong 04.3.

---

## Tích hợp Facebook & Instagram Source Backends (2026-12-02)

Đã kiểm tra trực tiếp `/openapi.json`, `/docs`, `/health` và `/ready` trên hai
backend nguồn được cung cấp (chỉ đọc đặc tả, không gọi AI/ADS API hoặc tải
video thật), sau đó tích hợp tầng `providers/media/` và nối luồng xử lý hoàn
chỉnh ở chế độ offline HTTP Mock. **TASK 04 tổng thể vẫn giữ `IN PROGRESS`**
(tiến độ tổng roadmap hiện giữ **12/19**, **TASK 14 NEXT**).

### 1. Endpoint thực tế, Authentication Contract & Chức năng còn thiếu

#### A. Facebook Data API (`https://facebook-data-api.onrender.com`, OpenAPI `4.0.0`)

- **Authentication contract**: Security scheme `APIKeyHeader` — HTTP header
  `X-API-Key` (cấp qua biến môi trường `FACEBOOK_API_TOKEN` trong `.env`,
  không commit secret vào Git). `/health` và `/ready` không yêu cầu header này.
- **Endpoints thực tế đã xác minh**:
  - `GET /health` → `{"status":"ok","service":"facebook-data-api"}`
  - `GET /ready` → `{"status":"ready","engine":"http-only"}`
  - `GET /v1/facebook/uid` và `POST /v1/facebook/uid` (`url`) → `IdentityOutput`
    (`source`, `uid`, `kind`, `method`, `resolved_url`)
  - `GET /v1/facebook/reels` và `POST /v1/facebook/reels` (`url`, `limit`
    1..20000 default 1000, `cursor`) → `ReelsOutput` (`source`, `uid`,
    `uid_method`, `total`, `reels: list[str]`, `scan: ScanDetails`, `warnings`,
    `next_cursor`, `has_more`, `upstream_status`, `retry_after`)
  - `GET /page/details` (`url`) → `PageDetails` (`uid`, `reels_page_id`, `name`,
    `username`, `profile_url`, `profile_picture`, `followers`, `description`,
    `category`, `resolved`, `status`)
  - `GET /page/reels` (`reels_page_id`, `limit` default 50, `cursor`) →
    `PageReels` (`items: list[ReelItem]` với `id`, `url`, `caption`, `owner_uid`,
    `created_at`, `thumbnail`; `pagination`, `upstream_status`, `retry_after`,
    `warnings`)
- **Chức năng còn thiếu (BLOCKED cho single-video download)**:
  1. **Không có endpoint phân giải một URL Facebook Video (`/watch/?v=...`,
     `/{page}/videos/{id}`) hoặc Reel (`/reel/{id}`) sang direct downloadable
     `.mp4`/WebM/MOV media URL**: `/v1/facebook/reels` và `/page/reels` chỉ là
     API thu thập danh sách Reels của một Page (`reels: list[str]`, `ReelItem`
     chỉ có `url` permalink và `thumbnail`, không có `video_url` hay
     `download_url`).
  2. Không khai báo error response schema chuẩn cho `401`/`403`/`404`/`429`/`5xx`
     trong OpenAPI (chỉ có `422 HTTPValidationError`).
  3. Không khai báo danh sách CDN `allowed_media_hosts` cho SSRF allowlist của
     `VideoDownloadService`.
  → `FacebookVideoAdapter` giữ fail-closed (`VideoSourceContractError`), không
  tự đoán endpoint ngoài OpenAPI.

#### B. Instagram Data API (`https://instagram-api-27y8.onrender.com`, OpenAPI `2.1.0`)

- **Authentication contract**: Parameter header `x-api-key` khai báo trên các
  route nghiệp vụ (cấp qua biến môi trường `INSTAGRAM_API_TOKEN` trong `.env`).
  OpenAPI không khai báo `components.securitySchemes`.
- **Endpoints thực tế đã xác minh**:
  - `GET /health` → `{"status":"ok"}`
  - `GET /ready` → `{"status":"ready","provider_mode":"session","providers":{"instagram_session":true,"instagram_graph_business_discovery":false,"instagram_graph_own_account":false,"instagram_login_own_account":false}}`
  - `GET /v1/instagram/session/status` (`probe: bool = false`)
  - `GET /v1/instagram/uid` và `POST /v1/instagram/uid` (`provider`, `username`, `url`)
  - `GET /user/details`, `GET /v1/instagram/me/details`
  - `GET /user/reels`, `GET /v1/instagram/reels`, `POST /v1/instagram/reels`,
    `GET /v1/instagram/me/reels` (`limit` 1..100, `cursor`, `provider`,
    `username`, `url`)
  - `GET /reel/details` (tag `media`; query: `url`, `username`, `media_id`,
    `provider` trong `graph|session|auto`)
  - `GET /v1/instagram/media/{media_id}` (tag `media`; path `media_id`)
- **Chức năng còn thiếu / chưa xác minh**:
  1. Response `200` của `GET /reel/details` và `GET /v1/instagram/media/{media_id}`
     trong `/openapi.json` là **rỗng (`"schema": {}`)** — chưa đặc tả tên
     trường trả về direct video URL, duration, MIME hay CDN host allowlist.
  2. Không khai báo error response schema chuẩn cho `401`/`403`/`404`/`429`/`5xx`.
  3. `/ready` báo `provider_mode="session"` (`instagram_graph_business_discovery=false`),
     nên cần quyền và schema phản hồi xác minh trước khi bật live.
  → `InstagramVideoAdapter` giữ fail-closed mặc định nếu thiếu đồng thời
  `SourceContract` (`allowed_media_hosts`), `InstagramMediaProvider`, và
  `media_url_path` đã xác minh rõ ràng.

#### C. TikTok

- `.env` giữ `TIKTOK_API_BASE_URL=` và `TIKTOK_API_TOKEN=` rỗng; chưa có API nguồn
  được xác minh → `TikTokVideoAdapter` tiếp tục ở trạng thái **PENDING / BLOCKED**.

### 2. Kiến trúc & Module bổ sung

- `backend/app/core/config.py` & `.env.example`: bổ sung cấu hình
  `VIDEO_SOURCE_LIVE_REQUESTS_ENABLED=false`, `FACEBOOK_API_*`,
  `INSTAGRAM_API_*`, `TIKTOK_API_*`, đồng thời ghi rõ cấu hình Vision
  (`VISION_API_BASE_URL=https://api.toolnet.tech/v1`,
  `VISION_MODEL=toolnet-ads-search`) và `VIDEO_SELECTED_FRAMES=3` trong
  `.env.example` (giữ default `Settings(_env_file=None)` an toàn của TASK
  04.1/04.2 để không làm vỡ regression hiện hữu; không chứa token thật).
- `backend/app/providers/media/`:
  - `_client.py`: shared HTTPS JSON transport (`trust_env=False`,
    `follow_redirects=False`, streaming cap 2 MiB, kill-switch
    `video_source_live_requests_enabled` chỉ mở cho `httpx.MockTransport` ở
    DEV), phân loại lỗi chuẩn (`401`/`403` token vs private, `404` không tồn tại,
    `429` rate limit, `408`/`504` timeout, `5xx`/network không khả dụng).
  - `facebook.py` (`FacebookMediaProvider`): client cho `/health`, `/ready`,
    `/v1/facebook/uid`, `/v1/facebook/reels`, `/page/details`, `/page/reels`
    với header `X-API-Key`.
  - `instagram.py` (`InstagramMediaProvider`): client cho `/health`, `/ready`,
    `/v1/instagram/session/status`, `/v1/instagram/uid`, `/user/details`,
    `/v1/instagram/reels`, `/reel/details`, `/v1/instagram/media/{media_id}`
    với header `x-api-key`.
  - `exceptions.py` & `schemas.py` & `__init__.py` (23 exports).
- `backend/app/services/media/sources/`:
  - `exceptions.py`: bổ sung `VideoSourceLiveRequestsDisabledError`,
    `VideoSourceAuthenticationError`, `VideoSourcePrivateError`,
    `VideoSourceNotFoundError`, `VideoSourceRateLimitError`,
    `VideoSourceUnavailableError`, `VideoSourceResponseError` (đã sanitize, không
    lộ token/URL/body).
  - `resolver.py`: hỗ trợ thêm `/reels/{shortcode}/` chuẩn hóa về
    `https://www.instagram.com/reel/{shortcode}/`, tiếp tục chặn `/p/...` và SSRF.
  - `adapters/_social.py`, `adapters/facebook.py`, `adapters/instagram.py`,
    `registry.py`: tích hợp `FacebookVideoAdapter` và `InstagramVideoAdapter` vào
    `VideoSourceRegistry` với guard fail-closed (object `SourceContract` trần vẫn bị
    từ chối).
  - `pipeline.py` (`VideoSearchPipelineService`, `VideoSearchPipelineResult`):
    nối luồng `URL → VideoURLResolver → VideoSourceRegistry → VideoDownloadService
    → VideoProcessingService (tối đa 3 frame) → OpenAICompatibleVisionClient
    (model toolnet-ads-search) → ProductProfile → ADS Search (SearchService /
    LocalSearchService / LocalFirstSearchOrchestrator) → ProductMatchingService`.

### 3. Kết quả kiểm thử offline

- Tests mới thêm: `tests/unit/test_social_media_providers.py`,
  `tests/unit/test_social_source_adapters.py`,
  `tests/integration/test_social_video_search_pipeline.py` (tất cả dùng HTTP Mock
  & `tests/conftest.py` chặn socket thật).
- **Ruff** (`.venv/bin/ruff check backend tests migrations`): `All checks passed!`
- **Mypy** (`.venv/bin/mypy --follow-imports=silent` trên 27 file liên quan):
  `Success: no issues found in 27 source files`
- **Offline import / `create_app()` / Static DAG**:
  `STATIC_ALL_OK modules=203 cycles=0 api_routes=0 provider_exports=23 source_exports=9`
- **Full Pytest Suite** (PostgreSQL 17 local cô lập, offline):
  **`982 passed, 1 warning in 120.73s`** (`0 skipped`; từ baseline 945 tăng thêm
  37 ca kiểm thử mới).
- Các file lõi TASK 04.1/04.2 (`video.py`, `probe.py`, `extractor.py`, `selector.py`,
  `recognition.py`, `vision/client.py`), ToolNet ADS API và Neon database không bị
  chỉnh sửa; không có live requests.
