"""Standalone maintenance scheduler for stale job recovery and temp file cleanup."""

from __future__ import annotations

import asyncio
import logging
import signal

from app.config.settings import Settings, get_settings
from app.database.repositories import JobRepository, SystemLogRepository
from app.database.session import DatabaseManager
from app.queue.jobs import RedisJobQueue
from app.queue.redis import RedisManager
from app.utils.cleanup import cleanup_expired_files
from app.utils.logger import configure_logging

logger = logging.getLogger(__name__)


async def run_maintenance_cycle(
    settings: Settings,
    db: DatabaseManager,
    queue: RedisJobQueue,
) -> dict[str, int]:
    """Execute one maintenance cycle: recover stale Redis/DB jobs and purge expired temp files."""
    redis_recovered = await queue.recover_stale_jobs()
    files_removed = await asyncio.to_thread(
        cleanup_expired_files, settings.storage_path, settings.temp_file_ttl
    )

    db_stale = 0
    try:
        async with db.session_factory() as session:
            db_stale = await JobRepository(session).mark_stale_failed(settings.stale_job_seconds)
            if redis_recovered or files_removed or db_stale:
                await SystemLogRepository(session).add(
                    "MAINTENANCE",
                    "INFO",
                    f"redis_recovered={redis_recovered} db_stale={db_stale} files_removed={files_removed}",
                )
            await session.commit()
    except Exception as exc:
        logger.warning("Scheduler DB maintenance cycle warning: %s", exc)

    return {
        "redis_recovered": redis_recovered,
        "db_stale": db_stale,
        "files_removed": files_removed,
    }


async def run_scheduler(settings: Settings) -> None:
    settings.ensure_directories()
    db = DatabaseManager(settings.database_url, pool_size=4, max_overflow=4)
    redis_mgr = RedisManager(settings.redis_url, max_connections=10)
    queue = RedisJobQueue(redis_mgr.client, visibility_timeout=settings.job_timeout + 120)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: stop_event.set())

    logger.info(
        "Scheduler started (interval=%ds, temp_ttl=%ds)",
        settings.cleanup_interval_seconds,
        settings.temp_file_ttl,
    )
    try:
        while not stop_event.is_set():
            try:
                stats = await run_maintenance_cycle(settings, db, queue)
                if any(stats.values()):
                    logger.info("Maintenance cycle completed: %s", stats)
            except Exception as exc:
                logger.exception("Scheduler cycle error: %s", exc)

            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=float(settings.cleanup_interval_seconds),
                )
            except TimeoutError:
                continue
    finally:
        await redis_mgr.close()
        await db.dispose()
        logger.info("Scheduler stopped cleanly.")


async def main() -> None:
    settings = get_settings()
    configure_logging(
        level=settings.log_level,
        log_dir=settings.log_dir,
        service_name="scheduler",
        json_output=settings.is_production,
    )
    await run_scheduler(settings)


if __name__ == "__main__":
    asyncio.run(main())
