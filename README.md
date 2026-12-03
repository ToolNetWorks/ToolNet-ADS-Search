# ToolNet ADS Search

Nền tảng phân tích quảng cáo Meta theo hướng **local-first** (Python FastAPI + PostgreSQL 17/Neon + Next.js), kết hợp tìm kiếm từ khóa, nhận diện sản phẩm bằng AI Vision, phát hiện creative trùng lặp, phân tích domain/fanpage, lịch sử tăng trưởng và ước tính chi tiêu/tiếp cận.

## Kiến trúc tổng quan

- **`backend/`**: Modular monolith FastAPI (`backend/app/main.py`) phân tách theo lớp `API → Services → Repositories → DB` và `Services → Providers`; kèm runner worker (`backend/app/worker_main.py`) cho collector và maintenance.
- **`frontend/`**: Customer Dashboard (Next.js 16 App Router, TypeScript, Tailwind CSS) giao tiếp hoàn toàn qua HTTP `/api/v1`.
- **`admin/`**: Admin Console độc lập (Next.js 16 App Router) quản trị người dùng, gói thuê bao, benchmark, policy và audit log.
- **`migrations/`**: Lịch sử schema Alembic cho cơ sở dữ liệu PostgreSQL 17 chuyên biệt (`toolnet-ads-search`).
- **`infra/docker/`**: Multi-stage Dockerfiles (`requirements.lock.txt` cho backend), Nginx reverse proxy và `docker-compose.yml`.

## Thiết lập phát triển & kiểm thử offline

Yêu cầu: Python 3.12, Node.js 22, FFmpeg, và (tùy chọn) PostgreSQL 17 cục bộ cho test tích hợp.

```bash
# 1. Backend virtualenv & dev dependencies
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements-dev.txt

# 2. Biến môi trường mẫu (tắt mặc định toàn bộ live flags)
cp .env.example .env

# 3. Kiểm thử offline (không gọi AI, ADS Gateway hay mạng ngoài)
pytest -q
ruff check backend tests migrations
bash scripts/dev/verify_offline.sh
```

Kiểm thử tích hợp PostgreSQL cục bộ dùng biến `TASK_06_1_TEST_DATABASE_URL` trỏ tới DB test loopback riêng (không bao giờ trỏ tới Neon production):

```bash
TASK_06_1_TEST_DATABASE_URL="postgresql+asyncpg://toolnet_search_test@127.0.0.1:5432/toolnet_ads_search_test" alembic upgrade head
TASK_06_1_TEST_DATABASE_URL="postgresql+asyncpg://toolnet_search_test@127.0.0.1:5432/toolnet_ads_search_test" pytest -q
```

Kiểm tra từng frontend:

```bash
(cd frontend && npm ci && npm run typecheck && npm run lint && npm run test && npm run build)
(cd admin && npm ci && npm run typecheck && npm run lint && npm run test && npm run build)
```

## Triển khai Docker Compose

```bash
docker compose --env-file .env -p ads-search -f infra/docker/docker-compose.yml up -d --build
```

- Các cổng ứng dụng nội bộ chỉ lắng nghe qua `nginx` trên loopback (`127.0.0.1:8080` và `127.0.0.1:8081`).
- Backend chỉ tin forwarded headers từ nginx trên mạng proxy cô lập (`FORWARDED_ALLOW_IPS` trỏ tới IP nginx cố định); rate limit dùng IP client đã được proxy xác thực.
- Auth dùng cookie Secure/HttpOnly riêng cho Customer/Admin và CSRF token cho request ghi dữ liệu; không lưu JWT trong browser storage.
- Tài liệu kiến trúc chi tiết: [ARCHITECTURE.md](./ARCHITECTURE.md) và lộ trình dự án: [MASTER_PLAN.md](./MASTER_PLAN.md).

## Trạng thái sản phẩm hiện tại

- **TASK 04 (Video & Reels URL)**: đang hoàn thiện; adapter video mạng xã hội mặc định tắt cho đến khi contract nguồn live được xác minh đầy đủ.
- **Thanh toán (SePay)**: đang ở chế độ `DEFERRED` (tắt checkout/webhook khi chưa cấu hình secret).
- **License**: xem [LICENSE](./LICENSE).
