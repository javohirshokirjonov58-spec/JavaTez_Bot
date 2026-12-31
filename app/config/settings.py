"""Application settings loaded from environment variables and .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Strongly-typed runtime configuration for JavaTez_Bot."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Telegram
    bot_token: str = Field(default="", description="Telegram Bot API token")
    admin_ids: Annotated[list[int], NoDecode] = Field(
        default_factory=list, description="Authorized admin Telegram IDs"
    )
    telegram_api_base_url: str = Field(
        default="",
        description="Optional Local Telegram Bot API server base URL",
    )
    telegram_local_api: bool = Field(
        default=False,
        description="Enable Local Telegram Bot API mode (allows larger uploads up to 2 GB)",
    )

    # Infrastructure
    database_url: str = Field(
        default="postgresql+asyncpg://javatez:javatez_password@localhost:5432/javatez_bot",
        description="Async SQLAlchemy database URL",
    )
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=200)
    db_pool_recycle: int = Field(default=1800, ge=60)

    redis_url: str = Field(
        default="redis://localhost:6379/0",
        description="Async Redis connection URL",
    )
    redis_max_connections: int = Field(default=50, ge=5, le=500)

    # Limits & Concurrency
    max_file_size: int = Field(
        default=50 * 1024 * 1024,
        ge=1024,
        description="Maximum allowed video file size in bytes (50 MB default)",
    )
    max_video_duration: int = Field(
        default=1800,
        ge=1,
        description="Maximum allowed video duration in seconds (30 min default)",
    )
    max_concurrent_jobs: int = Field(default=4, ge=1, le=64)
    max_user_jobs: int = Field(default=2, ge=1, le=20)
    worker_concurrency: int = Field(default=2, ge=1, le=32)
    job_timeout: int = Field(default=600, ge=10, le=7200)
    max_job_retries: int = Field(default=2, ge=0, le=5)
    allow_auto_compression: bool = Field(
        default=False,
        description="Allow automatic bitrate/quality reduction if file exceeds max_file_size",
    )

    # Rate Limiting
    rate_limit_requests: int = Field(default=10, ge=1, le=1000)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)

    # Security & HTTP
    allowed_domains: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Optional domain allowlist; empty allows any public non-private host",
    )
    http_timeout: float = Field(default=30.0, gt=0.5, le=300.0)
    http_max_redirects: int = Field(default=5, ge=0, le=15)

    # Optional official platform API credentials
    youtube_api_key: str = Field(default="")
    vimeo_access_token: str = Field(default="")

    # FFmpeg
    ffmpeg_path: str = Field(default="ffmpeg")
    ffprobe_path: str = Field(default="ffprobe")
    ffmpeg_preset: str = Field(default="veryfast")
    ffmpeg_crf: int = Field(default=23, ge=0, le=51)

    # Storage & Cleanup
    storage_path: Path = Field(default=Path("./storage"))
    temp_file_ttl: int = Field(default=3600, ge=60)
    cleanup_interval_seconds: int = Field(default=300, ge=10)
    stale_job_seconds: int = Field(default=900, ge=30)
    min_free_disk_bytes: int = Field(
        default=512 * 1024 * 1024,
        ge=0,
        description="Minimum free disk space required before accepting new worker jobs",
    )
    max_cpu_percent: float = Field(default=95.0, gt=10.0, le=100.0)
    max_ram_percent: float = Field(default=92.0, gt=10.0, le=100.0)

    # Logging & Runtime
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(default="INFO")
    log_dir: Path = Field(default=Path("./logs"))
    environment: Literal["development", "staging", "production", "test"] = Field(default="production")
    status_update_min_interval: float = Field(default=1.5, ge=0.2, le=15.0)
    worker_heartbeat_interval: float = Field(default=10.0, ge=1.0, le=60.0)
    worker_heartbeat_ttl: int = Field(default=35, ge=5, le=300)

    @field_validator("admin_ids", mode="before")
    @classmethod
    def _parse_admin_ids(cls, value: object) -> list[int]:
        if value is None or value == "":
            return []
        if isinstance(value, int):
            return [value]
        if isinstance(value, list):
            return [int(v) for v in value]
        if isinstance(value, str):
            parts = [p.strip() for p in value.replace(";", ",").split(",") if p.strip()]
            return [int(p) for p in parts]
        raise ValueError("ADMIN_IDS must be a comma-separated list of integer Telegram IDs")

    @field_validator("allowed_domains", mode="before")
    @classmethod
    def _parse_allowed_domains(cls, value: object) -> list[str]:
        if value is None or value == "":
            return []
        if isinstance(value, list):
            return [str(v).strip().lower().lstrip(".") for v in value if str(v).strip()]
        if isinstance(value, str):
            parts = [p.strip().lower().lstrip(".") for p in value.split(",") if p.strip()]
            return parts
        raise ValueError("ALLOWED_DOMAINS must be a comma-separated list of domains")

    def ensure_directories(self) -> None:
        """Create required runtime directories if they do not exist."""
        self.storage_path.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
