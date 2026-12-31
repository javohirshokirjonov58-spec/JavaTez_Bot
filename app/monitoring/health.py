"""Aggregated health check helper for bot, worker, scheduler, and container probes."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from app.config.settings import Settings
from app.database.session import DatabaseManager
from app.queue.redis import RedisManager
from app.services.converter_service import ConverterService


@dataclass(slots=True)
class HealthReport:
    """Health snapshot of all core dependencies."""

    healthy: bool
    database: bool
    redis: bool
    ffmpeg: bool
    ffprobe: bool
    storage_writable: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


async def check_health(
    settings: Settings,
    db: DatabaseManager | None = None,
    redis: RedisManager | None = None,
) -> HealthReport:
    """Run non-destructive readiness checks across dependencies."""
    db_ok = await db.ping() if db is not None else True
    redis_ok = await redis.ping() if redis is not None else True

    converter = ConverterService(ffmpeg_path=settings.ffmpeg_path, ffprobe_path=settings.ffprobe_path)
    ffmpeg_ok, ffprobe_ok = converter.is_available()

    storage_ok = False
    try:
        settings.storage_path.mkdir(parents=True, exist_ok=True)
        probe_file = settings.storage_path / ".healthcheck"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink(missing_ok=True)
        storage_ok = True
    except OSError:
        storage_ok = False

    overall = db_ok and redis_ok and storage_ok
    return HealthReport(
        healthy=overall,
        database=db_ok,
        redis=redis_ok,
        ffmpeg=ffmpeg_ok,
        ffprobe=ffprobe_ok,
        storage_writable=storage_ok,
    )
