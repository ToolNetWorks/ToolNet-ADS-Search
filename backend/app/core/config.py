from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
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

    # ToolzerHub
    # Retained for migration compatibility; direct provider calls are disabled.
    toolzerhub_api_key: SecretStr | None = None
    toolzerhub_base_url: str = "https://api.toolzerhub.com"

    toolzerhub_timeout: int = Field(default=90, ge=5, le=300)
    toolzerhub_page_size: int = Field(default=10, ge=1, le=10)

    # ToolNet ADS API Gateway
    ads_api_base_url: str = "https://toolnet-ads-api.onrender.com"
    ads_api_internal_key: SecretStr | None = None
    ads_api_timeout: int = Field(default=120, ge=1, le=300)
    ads_api_max_attempts: int = Field(default=1, ge=1, le=1)

    # Credit protection
    ads_live_requests_enabled: bool = False
    ads_max_requests_per_job: int = Field(default=3, ge=1)
    ads_daily_request_limit: int = Field(default=10, ge=1)

    # Search
    default_country: str = "VN"
    default_language: str = "vi"
    search_max_results: int = Field(default=100, ge=1)
    search_cache_ttl: int = Field(default=21600, ge=60)

    # Database
    database_url: SecretStr | None = None
    redis_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")

    # Vector Database
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = "toolnet_ads_vectors"

    # AI Gateway
    toolnet_api_base_url: str = ""
    toolnet_api_key: SecretStr | None = None

    # AI Vision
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

    # Media Processing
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

    # Cloudflare R2
    r2_account_id: str = ""
    r2_access_key_id: SecretStr | None = None
    r2_secret_access_key: SecretStr | None = None
    r2_bucket_name: str = "toolnet-ads-media"

    # Workers
    worker_concurrency: int = Field(default=1, ge=1)
    worker_max_retries: int = Field(default=2, ge=0)
    job_timeout: int = Field(default=300, ge=1)
    job_retention_hours: int = Field(default=24, ge=1)

    # Security
    jwt_secret: SecretStr | None = None
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=30, ge=1)
    token_encryption_key: SecretStr | None = None

    # Payment
    sepay_api_key: SecretStr | None = None
    sepay_webhook_secret: SecretStr | None = None

    # Logging
    log_level: Literal[
        "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"
    ] = "INFO"

    log_format: Literal["json", "console"] = "console"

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
    def has_toolzerhub_key(self) -> bool:
        if self.toolzerhub_api_key is None:
            return False

        return bool(
            self.toolzerhub_api_key.get_secret_value().strip()
        )

    @property
    def has_ads_api_internal_key(self) -> bool:
        if self.ads_api_internal_key is None:
            return False

        return bool(self.ads_api_internal_key.get_secret_value().strip())

    @property
    def has_vision_api_key(self) -> bool:
        if self.vision_api_key is None:
            return False
        return bool(self.vision_api_key.get_secret_value().strip())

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
