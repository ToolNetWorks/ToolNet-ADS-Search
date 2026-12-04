from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Single Pydantic Settings source for runtime and compatibility config."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "ToolNet ADS Search"
    app_version: str = "0.1.0"
    app_env: Literal["development", "testing", "production"] = "development"
    debug: bool = False

    api_prefix: str = "/api/v1"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    cors_allowed_origins: str = "http://localhost:3000,http://localhost:3001"

    # Legacy ToolzerHub configuration retained for environment compatibility.
    # Provider traffic must use the ADS Gateway; the direct client is disabled.
    toolzerhub_api_key: SecretStr | None = None
    toolzerhub_base_url: str = "https://api.toolzerhub.com"

    toolzerhub_timeout: int = Field(default=90, ge=5, le=300)
    toolzerhub_page_size: int = Field(default=10, ge=1, le=10)

    # Meta Ad Library (server-side only). Pin the recipient of the bearer token.
    meta_official_enabled: bool = True
    meta_api_version: str = Field(default="v27.0", pattern=r"^v[0-9]{1,2}\.[0-9]{1,2}$")
    meta_api_base_url: Literal["https://graph.facebook.com"] = "https://graph.facebook.com"
    meta_access_token: SecretStr | None = None

    # Independent internal Crawl Ads REST API; credentials never reach clients.
    crawl_ads_enabled: bool = False
    crawl_ads_base_url: str = "http://127.0.0.1:8090"
    crawl_ads_api_key: SecretStr | None = None
    crawl_ads_timeout: float = Field(default=30, gt=0, le=120, allow_inf_nan=False)
    crawl_ads_cache_ttl: int = Field(default=300, ge=1, le=1800)

    # ADS Gateway
    ads_api_base_url: str = "https://toolnet-ads-api.onrender.com"
    ads_api_internal_key: SecretStr | None = None
    ads_api_expected_key_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    ads_api_timeout: int = Field(default=120, ge=1, le=300)
    ads_api_max_attempts: int = Field(default=1, ge=1, le=1)

    # ADS Gateway request guardrails
    ads_live_requests_enabled: bool = False
    ads_max_requests_per_job: int = Field(default=3, ge=1, le=3)
    ads_daily_request_limit: int = Field(default=10, ge=1)

    # Search
    default_country: str = "VN"
    default_language: str = "vi"
    search_max_results: int = Field(default=100, ge=1)
    search_cache_ttl: int = Field(default=21600, ge=60)

    # Local-first Search
    local_search_enabled: bool = True
    local_search_default_mode: Literal["local_only", "auto", "refresh"] = "local_only"
    local_search_min_results: int = Field(default=10, ge=1, le=100)
    local_search_freshness_seconds: int = Field(default=86400, ge=1, le=2_592_000)
    local_search_max_page_size: int = Field(default=100, ge=1, le=100)
    local_search_max_upstream_pages: int = Field(default=1, ge=1, le=3)

    # Database
    # DATABASE_URL is retained for legacy configuration only; ADS Search never
    # uses it as a fallback for its dedicated Search database.
    database_url: SecretStr | None = None
    search_database_url: SecretStr | None = None
    search_direct_database_url: SecretStr | None = None
    search_db_pool_size: int = Field(default=3, ge=1, le=10)
    search_db_max_overflow: int = Field(default=2, ge=0, le=10)
    search_db_pool_timeout: int = Field(default=15, ge=1, le=120)
    search_db_pool_recycle: int = Field(default=300, ge=1, le=3600)
    search_db_query_timeout: int = Field(default=30, ge=1, le=300)
    redis_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")

    # Vector Database
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = "toolnet_ads_vectors"

    # Vision provider compatibility configuration
    toolnet_api_base_url: str = ""
    toolnet_api_key: SecretStr | None = None

    # Vision processing and request budgets
    vision_device: Literal["cpu", "cuda"] = "cpu"
    vision_workers: int = Field(default=1, ge=1)
    vision_batch_size: int = Field(default=4, ge=1)
    vision_api_base_url: str = ""
    vision_api_key: SecretStr | None = None
    vision_model: str = ""
    vision_timeout: int = Field(default=90, ge=1, le=300)
    vision_max_attempts: int = Field(default=1, ge=1, le=1)
    vision_max_image_bytes: int = Field(default=10_485_760, ge=1, le=10_485_760)
    vision_max_image_pixels: int = Field(default=40_000_000, ge=1)
    vision_max_image_dimension: int = Field(default=1600, ge=1, le=1600)
    vision_live_requests_enabled: bool = False

    # Media processing
    media_workers: int = Field(default=1, ge=1)
    max_image_size_mb: int = Field(default=10, ge=1)
    video_max_bytes: int = Field(default=104_857_600, ge=1, le=104_857_600)
    video_max_duration: float = Field(default=180, gt=0, le=180, allow_inf_nan=False)
    video_candidate_frames: int = Field(default=12, ge=1, le=12)
    video_selected_frames: int = Field(default=4, ge=1, le=4)
    video_frame_max_dimension: int = Field(default=1280, ge=16, le=1280)
    video_process_timeout: float = Field(default=60, gt=0, le=300, allow_inf_nan=False)
    video_max_concurrent_jobs: int = Field(default=1, ge=1, le=4)
    video_ffmpeg_threads: int = Field(default=2, ge=1, le=8)
    ffmpeg_path: str = Field(default="ffmpeg", min_length=1, max_length=4096)
    ffprobe_path: str = Field(default="ffprobe", min_length=1, max_length=4096)

    # Video URL ingestion is opt-in; source contracts/permissions are backend-owned.
    video_url_enabled: bool = False
    video_download_timeout: float = Field(default=60, gt=0, le=300, allow_inf_nan=False)
    video_download_max_redirects: int = Field(default=3, ge=0, le=5)
    video_download_max_concurrent_jobs: int = Field(default=1, ge=1, le=4)
    video_source_facebook_enabled: bool = False
    video_source_tiktok_enabled: bool = False
    video_source_instagram_enabled: bool = False
    video_source_direct_enabled: bool = False
    video_source_live_requests_enabled: bool = False

    # External video source backends (opt-in transport; live requests disabled by default)
    facebook_api_base_url: str = ""
    facebook_api_token: SecretStr | None = None
    facebook_api_timeout: float = Field(default=30, gt=0, le=300, allow_inf_nan=False)
    instagram_api_base_url: str = ""
    instagram_api_token: SecretStr | None = None
    instagram_api_timeout: float = Field(default=30, gt=0, le=300, allow_inf_nan=False)
    tiktok_api_base_url: str = ""
    tiktok_api_token: SecretStr | None = None

    # Media object-storage compatibility configuration
    r2_account_id: str = ""
    r2_access_key_id: SecretStr | None = None
    r2_secret_access_key: SecretStr | None = None
    r2_bucket_name: str = "toolnet-ads-media"

    # Collector and background-worker runtime
    collector_enabled: bool = False
    collector_live_requests_enabled: bool = False
    collector_batch_size: int = Field(default=100, ge=1, le=500)
    collector_max_pages_per_job: int = Field(default=1, ge=1, le=3)
    collector_max_concurrent_jobs: int = Field(default=1, ge=1, le=4)
    collector_job_timeout: float = Field(default=180, gt=0, le=300, allow_inf_nan=False)
    worker_concurrency: int = Field(default=1, ge=1)
    worker_max_retries: int = Field(default=2, ge=0)
    job_timeout: int = Field(default=300, ge=1)
    job_retention_hours: int = Field(default=24, ge=1)
    worker_poll_seconds: int = Field(default=30, ge=5, le=300)
    tracking_refresh_interval_seconds: int = Field(default=3600, ge=60, le=2_592_000)
    collector_queue_dir: Path = Path("/var/lib/ads-search/collector")
    collector_source_policies_json: str = "[]"

    # Synchronization & retention (TASK 06.4)
    ads_sync_enabled: bool = False
    ads_sync_auto_enabled: bool = False
    ads_retention_cleanup_enabled: bool = False
    ads_retention_batch_size: int = Field(default=100, ge=1, le=500)

    # Duplicate detection & creative clustering (TASK 07)
    duplicate_dhash_max_distance: int = Field(default=6, ge=0, le=16)
    duplicate_content_similarity_threshold: float = Field(
        default=75.0, ge=0.0, le=100.0, allow_inf_nan=False
    )
    duplicate_candidate_limit: int = Field(default=200, ge=1, le=1000)

    # Authentication
    jwt_secret: SecretStr | None = None
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=30, ge=1)
    token_encryption_key: SecretStr | None = None

    # Payment
    sepay_api_key: SecretStr | None = None
    sepay_webhook_secret: SecretStr | None = None

    @property
    def payment_enabled(self) -> bool:
        return self._has_secret(self.sepay_webhook_secret)

    @field_validator("collector_source_policies_json")
    @classmethod
    def validate_collector_source_policies_json(cls, value: str) -> str:
        import json

        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            raise ValueError(
                "COLLECTOR_SOURCE_POLICIES_JSON must be valid JSON"
            ) from None
        if not isinstance(parsed, list):
            raise TypeError("COLLECTOR_SOURCE_POLICIES_JSON must be a JSON list")
        return value

    # Logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    log_format: Literal["json", "console"] = "console"

    @field_validator("local_search_default_mode", mode="before")
    @classmethod
    def normalize_local_search_mode(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().casefold()
        return value

    @field_validator("ffmpeg_path", "ffprobe_path")
    @classmethod
    def validate_media_executable(cls, value: str) -> str:
        if not value.strip() or any(character in value for character in "\x00\r\n"):
            raise ValueError("Media executable must be a nonempty executable path")
        return value

    @model_validator(mode="after")
    def validate_video_frame_counts(self) -> "Settings":
        if self.video_selected_frames > self.video_candidate_frames:
            raise ValueError(
                "VIDEO_SELECTED_FRAMES must not exceed VIDEO_CANDIDATE_FRAMES"
            )
        return self

    @model_validator(mode="after")
    def validate_search_database_urls(self) -> "Settings":
        pooled_secret = self.search_database_url
        direct_secret = self.search_direct_database_url

        if pooled_secret is None and direct_secret is None:
            return self

        if pooled_secret is None or direct_secret is None:
            raise ValueError("Both Search Database URLs must be configured together.")

        pooled = _parse_search_neon_url(pooled_secret)
        direct = _parse_search_neon_url(direct_secret)

        pooled_host = (pooled.host or "").split(".", 1)[0]
        direct_host = (direct.host or "").split(".", 1)[0]
        if not pooled_host.endswith("-pooler"):
            raise ValueError("SEARCH_DATABASE_URL must use the Neon pooled endpoint.")
        if direct_host.endswith("-pooler"):
            raise ValueError(
                "SEARCH_DIRECT_DATABASE_URL must use the Neon direct endpoint."
            )

        if _neon_project_endpoint(pooled) != _neon_project_endpoint(direct):
            raise ValueError(
                "Pooled and direct Search Database URLs must target the same "
                "Neon project endpoint."
            )

        if (
            pooled.database != direct.database
            or pooled.username != direct.username
            or pooled.password != direct.password
        ):
            raise ValueError(
                "Pooled and direct Search Database URLs must target the "
                "same database and credentials."
            )

        database_name = (pooled.database or "").casefold().replace("_", "-")
        if database_name != "toolnet-ads-search":
            raise ValueError(
                "Search Database URLs must use the dedicated toolnet-ads-search database."
            )

        return self

    @property
    def project_root(self) -> Path:
        return PROJECT_ROOT

    @property
    def data_dir(self) -> Path:
        return PROJECT_ROOT / "data"

    @property
    def raw_data_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_data_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def log_dir(self) -> Path:
        return PROJECT_ROOT / "logs"

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def parsed_cors_origins(self) -> list[str]:
        origins: list[str] = []
        for raw in self.cors_allowed_origins.split(","):
            origin = raw.strip().rstrip("/")
            if not origin or origin == "*":
                continue
            if origin.startswith(("http://", "https://")) and origin not in origins:
                origins.append(origin)
        return origins

    @staticmethod
    def _has_secret(value: SecretStr | None) -> bool:
        return value is not None and bool(value.get_secret_value().strip())

    @property
    def has_toolzerhub_key(self) -> bool:
        return self._has_secret(self.toolzerhub_api_key)

    @property
    def has_ads_api_internal_key(self) -> bool:
        return self._has_secret(self.ads_api_internal_key)

    @property
    def has_vision_api_key(self) -> bool:
        return self._has_secret(self.vision_api_key)

    @property
    def has_facebook_api_token(self) -> bool:
        return self._has_secret(self.facebook_api_token)

    @property
    def has_instagram_api_token(self) -> bool:
        return self._has_secret(self.instagram_api_token)

    @property
    def has_tiktok_api_token(self) -> bool:
        return self._has_secret(self.tiktok_api_token)

    def prepare_directories(self) -> None:
        directories = (
            self.raw_data_dir,
            self.processed_data_dir,
            self.cache_dir,
            self.media_dir,
            self.log_dir,
        )

        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def _parse_search_neon_url(secret: SecretStr) -> URL:
    """Validate a database URL without including credentials in error messages."""

    try:
        url = make_url(secret.get_secret_value())
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Search Database URL is invalid.") from None

    if url.drivername not in {"postgresql", "postgresql+asyncpg"}:
        raise ValueError("Search Database URLs must use PostgreSQL with AsyncPG.")

    host = (url.host or "").casefold().rstrip(".")
    if not host.startswith("ep-") or not host.endswith(".neon.tech"):
        raise ValueError("Search Database URLs must point to Neon PostgreSQL.")

    if not url.username or url.password is None or not url.database:
        raise ValueError("Search Database URLs require a database and credentials.")

    ssl_mode = str(url.query.get("sslmode", url.query.get("ssl", ""))).casefold()
    if ssl_mode not in {"require", "verify-ca", "verify-full"}:
        raise ValueError("Search Database URLs must require encrypted SSL.")

    return url


def _neon_project_endpoint(url: URL) -> tuple[str, int | None]:
    """Treat Neon pooled and direct hostnames for one endpoint as identical."""

    host = (url.host or "").casefold().rstrip(".")
    if not host.endswith(".neon.tech"):
        raise ValueError("Search Database URLs must point to Neon PostgreSQL.")

    endpoint = host.removesuffix(".neon.tech").split(".", 1)
    if len(endpoint) != 2:
        raise ValueError("Search Database URLs must point to a Neon endpoint.")
    project_host, neon_suffix = endpoint
    if project_host.endswith("-pooler"):
        project_host = project_host.removesuffix("-pooler")

    return f"{project_host}.{neon_suffix}.neon.tech", url.port
