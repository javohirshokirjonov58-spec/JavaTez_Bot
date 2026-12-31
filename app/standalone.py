"""Standalone local runner for JavaTez_Bot (no Docker/PostgreSQL/Redis required).

Runs the real Aiogram 3 bot, background worker loop, and maintenance scheduler
in one async process using:
- SQLite (aiosqlite) for persistent user/job/log metadata
- In-process Redis protocol (fakeredis) for priority queue, idempotency, locks, and rate limiting
- Local FFmpeg (auto-detected if not on PATH)

For production Linux VPS deployments, use `docker compose up --build -d` so
bot, worker, scheduler, PostgreSQL, and Redis run as separate services.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import signal
from pathlib import Path

from app.bot import AppContext, create_bot, create_dispatcher
from app.config.settings import Settings, get_settings
from app.database.session import DatabaseManager
from app.main import set_bot_commands
from app.monitoring.metrics import LatencyTracker
from app.platforms.registry import build_default_registry
from app.queue.jobs import RedisJobQueue
from app.security.rate_limiter import RateLimiter
from app.services.converter_service import ConverterService
from app.services.delivery_service import DeliveryService
from app.services.media_service import MediaService
from app.services.platform_service import PlatformService
from app.utils.logger import configure_logging
from app.workers.processor import JobProcessor
from app.workers.scheduler import run_maintenance_cycle

logger = logging.getLogger(__name__)


class _InProcessRedisManager:
    """Drop-in RedisManager wrapper around fakeredis for standalone local execution."""

    def __init__(self, client) -> None:  # type: ignore[no-untyped-def]
        self.client = client

    async def ping(self) -> bool:
        try:
            return bool(await self.client.ping())
        except Exception:
            return False

    async def close(self) -> None:
        await self.client.aclose()


def _detect_ffmpeg_binary(configured: str) -> str:
    if shutil.which(configured) or Path(configured).is_file():
        return configured
    # Common Windows local locations
    candidates = (
        Path.home() / "MediaGet2" / "ffmpeg.exe",
        Path("C:/ffmpeg/bin/ffmpeg.exe"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return configured


async def _worker_loop(
    settings: Settings,
    processor: JobProcessor,
    queue: RedisJobQueue,
    stop_event: asyncio.Event,
    worker_id: str = "standalone-worker",
) -> None:
    sem = asyncio.Semaphore(settings.worker_concurrency)
    active: set[asyncio.Task[str]] = set()

    async def _run_one(job) -> str:  # type: ignore[no-untyped-def]
        try:
            return await processor.process(job)
        finally:
            sem.release()

    async def _hb() -> None:
        while not stop_event.is_set():
            await queue.send_heartbeat(worker_id, ttl=35, active_tasks=len(active))
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=10.0)
            except TimeoutError:
                continue

    hb_task = asyncio.create_task(_hb())
    try:
        while not stop_event.is_set():
            if len(active) >= settings.worker_concurrency:
                await asyncio.sleep(0.1)
                continue
            job = await queue.dequeue(worker_id)
            if job is None:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=0.25)
                except TimeoutError:
                    continue
                continue
            await sem.acquire()
            task = asyncio.create_task(_run_one(job))
            active.add(task)
            task.add_done_callback(active.discard)

        if active:
            await asyncio.gather(*active, return_exceptions=True)
    finally:
        hb_task.cancel()
        await asyncio.gather(hb_task, return_exceptions=True)


async def _scheduler_loop(
    settings: Settings,
    db: DatabaseManager,
    queue: RedisJobQueue,
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        try:
            await run_maintenance_cycle(settings, db, queue)
        except Exception as exc:
            logger.warning("Standalone maintenance warning: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=float(settings.cleanup_interval_seconds))
        except TimeoutError:
            continue


async def run_standalone() -> None:
    base = get_settings()
    if not base.bot_token:
        raise RuntimeError("BOT_TOKEN is not configured in .env")

    ffmpeg_path = _detect_ffmpeg_binary(base.ffmpeg_path)
    sqlite_path = (base.storage_path / "javatez_local.db").resolve()
    settings = base.model_copy(
        update={
            "database_url": f"sqlite+aiosqlite:///{sqlite_path.as_posix()}",
            "ffmpeg_path": ffmpeg_path,
            "environment": "development",
        }
    )
    settings.ensure_directories()

    configure_logging(
        level=settings.log_level,
        log_dir=settings.log_dir,
        service_name="standalone",
        json_output=False,
    )

    try:
        import fakeredis.aioredis
    except ImportError as exc:
        raise RuntimeError(
            "fakeredis is required for standalone mode. Install dev deps: pip install -r requirements-dev.txt"
        ) from exc

    db = DatabaseManager(settings.database_url)
    await db.create_schema()

    fake_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    redis_mgr = _InProcessRedisManager(fake_client)
    queue = RedisJobQueue(redis_mgr.client, visibility_timeout=settings.job_timeout + 120)

    registry = build_default_registry(settings)
    platform_service = PlatformService(registry)
    converter = ConverterService(
        ffmpeg_path=settings.ffmpeg_path,
        ffprobe_path=settings.ffprobe_path,
        preset=settings.ffmpeg_preset,
        crf=settings.ffmpeg_crf,
        max_duration=settings.max_video_duration,
        max_file_size=settings.max_file_size,
        allow_auto_compression=settings.allow_auto_compression,
        command_timeout=float(settings.job_timeout),
    )
    media_service = MediaService(platform_service, converter, max_file_size=settings.max_file_size)

    bot = create_bot(settings)
    delivery = DeliveryService(bot=bot, max_file_size=settings.max_file_size)
    processor = JobProcessor(
        settings=settings,
        db=db,
        queue=queue,
        media_service=media_service,
        delivery_service=delivery,
        bot=bot,
    )

    ctx = AppContext(
        settings=settings,
        db=db,
        redis_manager=redis_mgr,  # type: ignore[arg-type]
        queue=queue,
        url_service=URLServiceFactory(settings),
        platform_service=platform_service,
        rate_limiter=RateLimiter(
            max_requests=settings.rate_limit_requests,
            window_seconds=settings.rate_limit_window_seconds,
            redis_client=redis_mgr.client,
        ),
        latency=LatencyTracker(),
    )
    dp = create_dispatcher(ctx)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: stop_event.set())

    me = await bot.get_me()
    await set_bot_commands(bot)
    await bot.delete_webhook(drop_pending_updates=False)

    logger.info(
        "JavaTez_Bot standalone mode started! bot=@%s db=SQLite queue=in-process-Redis ffmpeg=%s",
        me.username,
        converter.is_available(),
    )

    worker_task = asyncio.create_task(_worker_loop(settings, processor, queue, stop_event))
    sched_task = asyncio.create_task(_scheduler_loop(settings, db, queue, stop_event))

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        stop_event.set()
        await asyncio.gather(worker_task, sched_task, return_exceptions=True)
        await platform_service.cleanup()
        await bot.session.close()
        await redis_mgr.close()
        await db.dispose()
        logger.info("JavaTez_Bot standalone mode stopped cleanly.")


def URLServiceFactory(settings: Settings):  # noqa: N802
    from app.services.url_service import URLService

    return URLService(allowed_domains=settings.allowed_domains)


if __name__ == "__main__":
    asyncio.run(run_standalone())
