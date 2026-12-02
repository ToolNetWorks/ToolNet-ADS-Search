# TASK 06.A — Architecture Standardization

Updated: 2026-12-02 (UTC+7)
Scope: repository architecture standardization, FastAPI application factory, HTTP error handler & URL sanitizer placement, shared provider-neutral schemas, Vision HTTP provider boundary extraction, empty placeholder cleanup, integration test reorganization, import order/lint cleanup, compatibility verification, and long-term structural governance (`ARCHITECTURE.md`, `AGENTS.md`).
Status: **DONE** (within TASK 06.A scope). TASK 06 overall stays **IN PROGRESS**; TASK 06.1 is **DONE**; TASK 06.2 is **NEXT**; TASK 04 stays **IN PROGRESS**.

## 1. Cây thư mục thực tế sau khi chuẩn hóa

Cây thư mục mã nguồn và tài liệu thực tế được quản lý bởi Git sau khi hoàn thành TASK 06.A:

```text
.
├── AGENTS.md
├── ARCHITECTURE.md
├── MASTER_PLAN.md
├── alembic.ini
├── pytest.ini
├── .env.example
├── .gitignore
├── backend/
│   ├── __init__.py
│   ├── requirements-dev.txt
│   ├── requirements.lock.txt
│   ├── requirements.txt
│   └── app/
│       ├── __init__.py
│       ├── main.py
│       ├── api/
│       │   ├── __init__.py
│       │   └── error_handlers.py
│       ├── core/
│       │   ├── __init__.py
│       │   ├── config.py
│       │   ├── error_handlers.py           # compatibility re-export -> api.error_handlers
│       │   ├── exceptions.py
│       │   └── logging.py
│       ├── db/
│       │   ├── __init__.py
│       │   ├── base.py
│       │   ├── health.py
│       │   ├── session.py
│       │   └── url_safety.py               # compatibility re-export -> utils.url_safety
│       ├── models/
│       │   ├── __init__.py
│       │   ├── _types.py
│       │   ├── advertisement.py
│       │   ├── advertisement_source.py
│       │   ├── creative.py
│       │   ├── domain.py
│       │   ├── fanpage.py
│       │   ├── ingestion.py
│       │   └── observation.py
│       ├── providers/
│       │   ├── __init__.py
│       │   ├── gateway/
│       │   │   ├── __init__.py
│       │   │   ├── client.py
│       │   │   ├── exceptions.py
│       │   │   └── schemas.py              # re-exports shared ADS/Cursor schemas
│       │   ├── toolzerhub/
│       │   │   ├── __init__.py
│       │   │   ├── budget.py
│       │   │   └── client.py               # legacy fail-closed compatibility shim
│       │   └── vision/
│       │       ├── __init__.py
│       │       └── client.py               # OpenAICompatibleVisionProvider
│       ├── repositories/
│       │   ├── __init__.py
│       │   ├── advertisements.py
│       │   ├── base.py
│       │   ├── creatives.py
│       │   ├── domains.py
│       │   ├── fanpages.py
│       │   ├── ingestion.py
│       │   ├── observations.py
│       │   └── sources.py
│       ├── schemas/
│       │   ├── __init__.py
│       │   ├── ads.py                      # AdMedia, MetricRange, NormalizedAd
│       │   └── search.py                   # Cursor, SearchMode, SearchQuery
│       ├── services/
│       │   ├── __init__.py
│       │   ├── matching/
│       │   │   ├── __init__.py
│       │   │   ├── exceptions.py
│       │   │   ├── normalization.py
│       │   │   ├── schemas.py
│       │   │   ├── scoring.py
│       │   │   ├── service.py
│       │   │   ├── text.py
│       │   │   └── visual.py
│       │   ├── media/
│       │   │   ├── __init__.py
│       │   │   ├── _runtime.py
│       │   │   ├── exceptions.py
│       │   │   ├── extractor.py
│       │   │   ├── fingerprint.py
│       │   │   ├── probe.py
│       │   │   ├── recognition.py
│       │   │   ├── recognition_schemas.py
│       │   │   ├── schemas.py
│       │   │   ├── selector.py
│       │   │   ├── video.py
│       │   │   └── sources/
│       │   │       ├── __init__.py
│       │   │       ├── base.py
│       │   │       ├── downloader.py
│       │   │       ├── exceptions.py
│       │   │       ├── registry.py
│       │   │       ├── resolver.py
│       │   │       ├── schemas.py
│       │   │       ├── security.py
│       │   │       ├── service.py
│       │   │       └── adapters/
│       │   │           ├── __init__.py
│       │   │           ├── direct.py
│       │   │           ├── facebook.py
│       │   │           ├── instagram.py
│       │   │           └── tiktok.py
│       │   ├── search/
│       │   │   ├── __init__.py
│       │   │   ├── exceptions.py
│       │   │   ├── filters.py
│       │   │   ├── pagination.py
│       │   │   ├── relevance.py
│       │   │   ├── schemas.py              # re-exports SearchMode, SearchQuery
│       │   │   └── service.py
│       │   └── vision/
│       │       ├── __init__.py
│       │       ├── client.py
│       │       ├── exceptions.py
│       │       ├── keywords.py
│       │       ├── preprocessor.py
│       │       ├── prompts.py
│       │       ├── schemas.py
│       │       └── service.py
│       └── utils/
│           ├── __init__.py
│           └── url_safety.py
├── data/
│   └── raw/
│       └── test_ads.json
├── docs/
│   ├── TASK_02_ADS_SEARCH_ENGINE.md
│   ├── TASK_03_AI_PRODUCT_RECOGNITION.md
│   ├── TASK_04_1_VIDEO_PROCESSING.md
│   ├── TASK_04_2_VIDEO_PRODUCT_RECOGNITION.md
│   ├── TASK_04_3_VIDEO_URL_ADAPTER.md
│   ├── TASK_05_PRODUCT_MATCHING.md
│   ├── TASK_06_1_DATABASE_FOUNDATION.md
│   └── TASK_06_A_ARCHITECTURE_STANDARDIZATION.md
├── migrations/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
│       └── 188e470f575e_initial_ads_search_schema.py
└── tests/
    ├── __init__.py
    ├── conftest.py
    ├── fixtures/
    │   ├── __init__.py
    │   ├── gateway.py
    │   ├── matching.py
    │   ├── video.py
    │   ├── video_recognition.py
    │   ├── video_sources.py
    │   └── vision.py
    ├── integration/
    │   ├── test_database_foundation_postgres.py
    │   ├── test_matching_integration.py
    │   └── test_video_source_integration.py
    └── unit/
        ├── test_application_startup.py
        ├── test_database_foundation.py
        ├── test_error_handlers.py
        ├── test_gateway_client.py
        ├── test_matching_profiles.py
        ├── test_matching_scoring.py
        ├── test_media_extractor.py
        ├── test_media_probe.py
        ├── test_media_recognition.py
        ├── test_media_runtime.py
        ├── test_media_selection.py
        ├── test_media_settings.py
        ├── test_media_video.py
        ├── test_search_contract.py
        ├── test_search_relevance.py
        ├── test_search_service.py
        ├── test_toolzerhub.py
        ├── test_video_source_download.py
        ├── test_video_source_resolver.py
        ├── test_video_source_security.py
        ├── test_vision_client.py
        ├── test_vision_preprocessor.py
        ├── test_vision_service.py
        └── test_vision_video_client.py
```

Ghi chú workspace cục bộ: các thư mục trống không chứa mã nguồn được commit (`admin/`, `frontend/`, `infra/docker/`, `logs/`, `scripts/`, `backend/migrations/`, `data/cache/`, `data/media/`, `data/processed/`) cùng `.env`, `.venv/` và cache tooling bị Git bỏ qua/không theo dõi và không đại diện cho hạ tầng hoặc UI đã triển khai.

## 2. Các file đã tạo, di chuyển, cập nhật hoặc loại bỏ

### Tạo mới

- `ARCHITECTURE.md`: đặc tả kiến trúc modular monolith, cây thư mục thực tế vs kế hoạch, ranh giới layer, quy tắc phụ thuộc, DB/provider/API/worker/config/test/deployment strategy và quy định mở rộng dài hạn.
- `AGENTS.md`: quy tắc scope, safety, kiến trúc, code quality (Guard Clauses / Early Return bắt buộc) và tiêu chuẩn kiểm thử/nghiệm thu cho AI coding agents.
- `backend/app/main.py`: FastAPI Application Factory (`create_app()`, `app`) khởi động offline không kết nối DB/AI/external API và đăng ký HTTP error handlers.
- `backend/app/providers/vision/__init__.py`, `backend/app/providers/vision/client.py`: lớp transport HTTP OpenAI-compatible (`OpenAICompatibleVisionProvider`) tách khỏi domain use case.
- `backend/app/schemas/__init__.py`, `backend/app/schemas/ads.py`, `backend/app/schemas/search.py`: hợp nhất shared domain contracts trung lập provider (`AdMedia`, `MetricRange`, `NormalizedAd`, `Cursor`, `SearchMode`, `SearchQuery`).
- `tests/unit/test_application_startup.py`: kiểm thử `create_app()` khởi động + phục vụ `/openapi.json` và error envelope `HTTP_404` khi socket/DNS bị chặn, cùng kiểm thử identity cho các compatibility re-exports.
- `docs/TASK_06_A_ARCHITECTURE_STANDARDIZATION.md`: báo cáo nghiệm thu TASK 06.A.

### Di chuyển (kèm compatibility shim nơi cần thiết)

- `backend/app/core/error_handlers.py` → `backend/app/api/error_handlers.py`: giữ shim compatibility tại `backend/app/core/error_handlers.py` re-export 6 symbols (`error_response`, `http_error_handler`, `register_error_handlers`, `toolnet_error_handler`, `unexpected_error_handler`, `validation_error_handler`).
- `backend/app/db/url_safety.py` → `backend/app/utils/url_safety.py`: giữ shim compatibility tại `backend/app/db/url_safety.py` re-export `public_url_for_storage`.
- `tests/unit/test_matching_integration.py` → `tests/integration/test_matching_integration.py`.
- `tests/unit/test_video_source_integration.py` → `tests/integration/test_video_source_integration.py`.

### Loại bỏ placeholder rỗng

- `backend/app/api/v1/__init__.py`
- `backend/app/schemas/__init__.py` (placeholder rỗng cũ; thay thế bằng package `schemas` thực tế gồm `__init__.py`, `ads.py`, `search.py`)
- `backend/app/services/billing/__init__.py`
- `backend/app/services/campaign/__init__.py`
- `backend/app/services/collector/__init__.py`
- `backend/app/services/tracker/__init__.py`
- `backend/app/workers/__init__.py`

### Cập nhật

- Package docstrings: `backend/__init__.py`, `backend/app/__init__.py`, `backend/app/api/__init__.py`, `backend/app/core/__init__.py`, `backend/app/providers/__init__.py`, `backend/app/services/__init__.py`, `backend/app/utils/__init__.py`.
- `backend/app/core/config.py`: bổ sung docstring cho `Settings` và chuẩn hóa comment nhóm cấu hình; giữ nguyên toàn bộ ENV names và defaults.
- `backend/app/api/error_handlers.py`: chuẩn hóa type annotations (`Mapping[str, str]`, `cast(ExceptionHandler, ...)`).
- `backend/app/models/{advertisement,advertisement_source,creative,fanpage}.py`: import `public_url_for_storage` từ `backend.app.utils.url_safety`.
- `backend/app/providers/gateway/schemas.py`, `backend/app/providers/gateway/client.py`: re-export shared ADS/Cursor contracts từ `backend.app.schemas`; bổ sung type annotation `type[BaseModel]` và guard cho `api_key`.
- `backend/app/services/vision/client.py`, `keywords.py`, `schemas.py`: `OpenAICompatibleVisionClient` ủy quyền transport cho `OpenAICompatibleVisionProvider` và map exception về `Vision*Error`; import `SearchQuery` từ `backend.app.schemas.search`.
- `backend/app/services/search/{filters,pagination,relevance,schemas,service}.py`, `backend/app/services/matching/{normalization,service}.py`, `backend/app/services/media/{recognition_schemas,sources/schemas,sources/service}.py`: chuyển sang dùng `backend.app.schemas.{ads,search}` (giữ compatibility re-exports trong `services/search/schemas.py`).
- `backend/app/providers/toolzerhub/{__init__,budget}.py` và `tests/unit/test_error_handlers.py`: sửa lỗi import order (`I001`) và Ruff lint tồn đọng (`UP017`, `SIM117` trong `budget.py`), chuyển primary import trong `tests/unit/test_error_handlers.py` sang `backend.app.api.error_handlers`.
- `MASTER_PLAN.md`: cập nhật trạng thái TASK 06.A DONE, TASK 06.1 DONE, TASK 06.2 NEXT, giữ nguyên 19 TASK chính, yêu cầu v0.3 và tiến độ 4/19.

## 3. Lý do thay đổi

1. **Tách HTTP adapter khỏi core**: Error handlers thuộc tầng giao thức HTTP (`api/`), không thuộc `core/`. Tạo `backend/app/main.py` với `create_app()` giúp ứng dụng FastAPI có composition root sạch, khởi động offline an toàn trước khi bổ sung router ở các task sau.
2. **Đặt helper dùng chung đúng tầng**: `url_safety.py` phục vụ sanitization URL công khai cho nhiều domain/model nên thuộc `utils/` thay vì `db/`.
3. **Loại bỏ phụ thuộc ngược vào provider/service cụ thể**: Trước refactor, `matching`, `media`, `vision` và `search` phụ thuộc trực tiếp vào `providers.gateway.schemas` hoặc `services.search.schemas` cho các contract trung lập (`NormalizedAd`, `AdMedia`, `MetricRange`, `Cursor`, `SearchQuery`). Việc tách sang `backend/app/schemas/` làm rõ ranh giới domain dùng chung và wire schema của từng provider.
4. **Tách ranh giới HTTP transport của Vision**: `providers/vision/client.py` sở hữu cấu hình endpoint, bearer auth, live-request guardrail và streaming HTTP; `services/vision/client.py` chỉ xây payload use-case, validate schema JSON sản phẩm và ánh xạ domain exception.
5. **Dọn placeholder và tổ chức test đúng vai trò**: Loại bỏ các `__init__.py` rỗng của các domain chưa triển khai để repository phản ánh đúng code đã có; chuyển 2 file integration test khỏi `tests/unit/` về `tests/integration/`.
6. **Bảo toàn compatibility và chuẩn hóa lint**: Giữ re-export có tài liệu hóa ở `core.error_handlers`, `db.url_safety`, `providers.gateway.schemas` và `services.search.schemas` để không làm gãy caller/test hiện tại; dọn dứt điểm các lỗi import order (`I001`) và style Ruff còn sót lại mà không làm thay đổi hành vi nghiệp vụ.

## 4. Module boundaries

| Layer / Package | Trách nhiệm | Ranh giới phụ thuộc |
|---|---|---|
| `backend/app/main.py` | Composition root ASGI (`create_app()`) | Chỉ gọi `core.config`, `core.logging`, `api.error_handlers` (và routers tương lai); không kết nối DB/AI/Gateway khi import hoặc startup. |
| `backend/app/api/` | Routing HTTP, dependency wiring, auth, error mapping | Có thể phụ thuộc `core`, `schemas`, `services`; không chứa business rule domain hoặc SQL trực tiếp. |
| `backend/app/services/<domain>/` | Use cases, validation, scoring, domain rules (`search`, `vision`, `media`, `matching`) | Không import `api/`; không tự khởi tạo SQLAlchemy engine/session hay raw HTTP client; nhận repository/provider qua injection. `media/sources` giữ source adapter security boundary khép kín. |
| `backend/app/repositories/` | Truy vấn và lưu trữ theo scope `AsyncSession` | Chỉ dùng `models`, `db.base` và session được inject; flush nhưng không tự commit, không import `api/` hay `services/`. |
| `backend/app/models/` | SQLAlchemy schema mappings & storage invariants | Chỉ dùng `db.base`, `models._types`, `utils.url_safety`; không import `api/`, `services/`, `repositories/`, `providers/`. |
| `backend/app/providers/` | Giao tiếp external HTTP, wire schema, auth header, fail-closed policy (`gateway`, `vision`, `toolzerhub` shim) | Dùng `core` và `schemas`; không chứa chính sách khách hàng, entitlement hay ranking. |
| `backend/app/schemas/` | Shared provider-neutral contracts (`ads`, `search`) | Không phụ thuộc `api/`, `services/`, `repositories/`, `models/`, `providers/`, `db/`. |
| `backend/app/core/` & `backend/app/db/` & `backend/app/utils/` | Settings/exceptions/logging (`core`), engine/session/health (`db`), helper thuần dùng chung (`utils`) | `core.error_handlers` và `db.url_safety` chỉ là compatibility shim một chiều; code mới import trực tiếp từ `api` và `utils`. |
| `backend/app/workers/` (planned) | Job entrypoint tương lai (TASK 06.2+) | Chỉ nhận payload, kiểm soát idempotency và gọi `services/`; không nhân bản logic. |
| `frontend/`, `admin/` (planned) | Giao diện khách hàng và quản trị độc lập | Chỉ giao tiếp qua versioned backend API `/api/v1`; không truy cập DB trực tiếp hay giữ logic nghiệp vụ backend. |

## 5. Kết quả kiểm thử

Thực hiện toàn bộ kiểm tra sau lần chỉnh sửa code/test cuối cùng:

- **Offline module import check (chặn `socket.connect`, `connect_ex`, `create_connection`, `getaddrinfo`)**:
  - `95` submodules dưới `backend.app.*` import thành công không cần mạng (`96` modules dưới `backend.*` khi chạy trong fresh interpreter riêng lẻ từng module: `96/96 passed, 0 failed`; thứ tự xuôi và ngược đều pass).
- **Circular import check**:
  - Kiểm tra đồ thị import runtime (loại trừ nhánh `if TYPE_CHECKING:` trong `models/`): **0 runtime circular imports**.
- **Application Factory startup & compatibility imports (`tests/unit/test_application_startup.py`, `tests/unit/test_error_handlers.py`, `tests/unit/test_toolzerhub.py`)**:
  - `create_app()` phục vụ `/openapi.json` (`200`) và error handler `HTTP_404` kèm `X-Request-ID` khi mạng bị chặn.
  - Toàn bộ compatibility re-exports (`core.error_handlers`, `db.url_safety`, `providers.gateway.schemas`, `services.search.schemas`, `OpenAICompatibleVisionClient` → `OpenAICompatibleVisionProvider`) khớp identity và hoạt động đúng.
- **Ruff**:
  - `ruff check backend tests migrations`: **All checks passed!** (0 lỗi trên toàn repo).
  - `ruff check --select I backend tests migrations`: **All checks passed!** (0 lỗi import order).
- **Mypy**:
  - `mypy backend`: **Success: no issues found in 97 source files**.
  - `mypy tests/unit/test_application_startup.py tests/unit/test_error_handlers.py tests/unit/test_toolzerhub.py --follow-imports=silent`: **Success: no issues found in 3 source files**.
- **Git diff hygiene**:
  - `git diff --check` và `git diff --cached --check`: sạch, 0 lỗi whitespace/conflict marker.
- **Full pytest (chạy đúng một lần cuối, gắn với container PostgreSQL 17 test cục bộ `toolnet_ads_search_test` ở loopback `127.0.0.1:32768`, không chạm Neon)**:
  - **`660 passed, 0 skipped`** trong **39.39s** (`658` test baseline + `2` test mới ở `tests/unit/test_application_startup.py`), giữ nguyên 1 `StarletteDeprecationWarning` hiện có từ `fastapi.testclient`.

## 6. Technical debt còn tồn tại

1. **Compatibility shims còn giữ tạm**: `backend/app/core/error_handlers.py`, `backend/app/db/url_safety.py`, cùng các re-export trong `providers/gateway/schemas.py` và `services/search/schemas.py` vẫn còn và một số test cũ vẫn import qua đường dẫn cũ; sẽ dọn trong một task tương thích riêng khi cần.
2. **Legacy ToolzerHub shim**: `backend/app/providers/toolzerhub/` vẫn tồn tại như compatibility shim fail-closed (`GatewayRequiredError`).
3. **Ngữ cảnh `GatewayRequest` trong Media**: `services/media/recognition.py` và `services/media/sources/service.py` vẫn dùng `GatewayRequest` từ `providers.gateway.schemas` để validate cặp `(provider, country)`.
4. **Placeholder runtime/OpenAPI**: `backend/app/main.py` mới là composition root rỗng product routes; chưa có endpoints `/api/v1/*`, local-first search orchestration, collector worker (TASK 06.2), auth/tenant isolation (TASK 15–16) hoặc UI (TASK 17–18).
5. **Style cũ ngoài rule mặc định**: một số test và model giữ inline import hoặc dòng dài `E501` trong chuỗi SQL constraint; không nằm trong tập rule mặc định của Ruff và không sửa ngoài phạm vi để tránh biến động không cần thiết.

## 7. Quy tắc mở rộng project

Mọi task từ **TASK 06.2** trở đi bắt buộc tuân thủ quy chuẩn trong `AGENTS.md` và `ARCHITECTURE.md`:

1. Đặt module mới đúng thư mục và domain nghiệp vụ sở hữu (`services/<domain>/`, `providers/<provider>/`, `repositories/`, `models/`, `api/v1/routers/`, `workers/`).
2. Không tạo cấu trúc song song, không nhân bản master plan, config hoặc domain layer trùng lặp.
3. Không dồn toàn bộ logic vào một file lớn; tách rõ schema, validation, nghiệp vụ và adapter.
4. Không tạo file thừa, thư mục trống hoặc package `__init__.py` placeholder cho các tính năng chưa triển khai.
5. Giữ ranh giới rõ ràng giữa Backend (`backend/`), Customer Frontend (`frontend/`) và Admin (`admin/`): frontend/admin chỉ gọi API backend đã versioning, không truy cập DB trực tiếp hay chứa business rule backend.
6. Tách trách nhiệm nghiêm ngặt giữa **API**, **Services**, **Repositories**, **Models**, **Providers** và **Workers** theo chiều phụ thuộc một chiều.
7. Bắt buộc áp dụng **Guard Clauses / Early Return** cho validation và xử lý lỗi để giữ luồng điều khiển nông, dễ kiểm chứng.
8. Giữ test offline làm mặc định, chạy Ruff/Mypy/kiểm tra rò rỉ secret trước khi nghiệm thu và cập nhật `MASTER_PLAN.md` trung thực theo kết quả thực đo.
