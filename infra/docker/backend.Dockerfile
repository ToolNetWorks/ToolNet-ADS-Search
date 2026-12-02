# Multi-stage Dockerfile for ToolNet ADS Search Backend (FastAPI + Alembic + FFmpeg)
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build
COPY backend/requirements.lock.txt ./requirements.lock.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install --no-deps -r requirements.lock.txt \
    && /opt/venv/bin/pip check

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}" \
    FORWARDED_ALLOW_IPS="127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16" \
    ADS_LIVE_REQUESTS_ENABLED=false \
    VISION_LIVE_REQUESTS_ENABLED=false \
    COLLECTOR_ENABLED=false \
    COLLECTOR_LIVE_REQUESTS_ENABLED=false \
    VIDEO_SOURCE_LIVE_REQUESTS_ENABLED=false \
    ADS_RETENTION_CLEANUP_ENABLED=false

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /bin/sh appuser

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY alembic.ini ./alembic.ini
COPY backend ./backend
COPY migrations ./migrations

RUN chown -R appuser:appuser /app
RUN mkdir -p /var/lib/ads-search/collector \
    && chown -R appuser:appuser /var/lib/ads-search
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)"

CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
