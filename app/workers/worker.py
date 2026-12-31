"""Standalone asynchronous background worker server process."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import uuid

from app.bot import create_bot
from app.config.settings import Settings, get_settings
from app.database.session import DatabaseManager
from app.monitoring.metrics import has_sufficient_resources
from app.platforms.registry import build_default_registry
from app.queue.jobs import RedisJobQueue
from app.queue.redis import RedisManager
from app.services.converter_service import ConverterService
from app.services.delivery_service import DeliveryService
from app.services.media_service import MediaService
from app.services.platform_service import PlatformService
from app.utils.logger import configure_logging
from app.workers.processor import JobProcessor

logger = logging.getLogger(__name__)


class WorkerRunner:
    """Consumes jobs from Redis with controlled concurrency, resource gating, and heartbeat."""

    def __init__(self, settings: Settings, worker_id: str | None = None) -> None:
        self.settings = settings
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self._stop_event = asyncio.Event()
        self._active_tasks: set[asyncio.Task[str]] = set()
        self._semaphore = asyncio.Semaphore(settings.worker_concurrency)

    def stop(self) -> None:
        logger.info("Shutdown signal received for worker %s", self.worker_id)
        self._stop_event.set()

    async def _heartbeat_loop(self, queue: RedisJobQueue) -> None:
        while not self._stop_event.is_set():
            try:
                await queue.send_heartbeat(
                    worker_id=self.worker_id,
                    ttl=self.settings.worker_heartbeat_ttl,
                    active_tasks=len(self._active_tasks),
                )
            except Exception as exc:
                logger.warning("Heartbeat failed for %s: %s", self.worker_id, exc)
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.settings.worker_heartbeat_interval,
                )
            except TimeoutError:
                continue

    async def run(self) -> None:
        self.settings.ensure_directories()
        db = DatabaseManager(
            self.settings.database_url,
            pool_size=self.settings.db_pool_size,
            max_overflow=self.settings.db_max_overflow,
            pool_recycle=self.settings.db_pool_recycle,
        )
        redis_mgr = RedisManager(self.settings.redis_url, max_connections=self.settings.redis_max_connections)
        queue = RedisJobQueue(redis_mgr.client, visibility_timeout=self.settings.job_timeout + 120)

        registry = build_default_registry(self.settings)
        platform_service = PlatformService(registry)
        converter = ConverterService(
            ffmpeg_path=self.settings.ffmpeg_path,
            ffprobe_path=self.settings.ffprobe_path,
            preset=self.settings.ffmpeg_preset,
            crf=self.settings.ffmpeg_crf,
            max_duration=self.settings.max_video_duration,
            max_file_size=self.settings.max_file_size,
            allow_auto_compression=self.settings.allow_auto_compression,
            command_timeout=float(self.settings.job_timeout),
        )
        media_service = MediaService(platform_service, converter, max_file_size=self.settings.max_file_size)

        bot = create_bot(self.settings) if self.settings.bot_token else None
        delivery = (
            DeliveryService(bot=bot, max_file_size=self.settings.max_file_size) if bot is not None else None
        )
        processor = JobProcessor(
            settings=self.settings,
            db=db,
            queue=queue,
            media_service=media_service,
            delivery_service=delivery,
            bot=bot,
        )

        hb_task = asyncio.create_task(self._heartbeat_loop(queue))
        logger.info(
            "Worker %s started (concurrency=%d, ffmpeg=%s)",
            self.worker_id,
            self.settings.worker_concurrency,
            converter.is_available(),
        )

        try:
            while not self._stop_event.is_set():
                # Gate new jobs if host resources are critically low
                ok, reason = has_sufficient_resources(
                    self.settings.storage_path,
                    min_free_disk_bytes=self.settings.min_free_disk_bytes,
                    max_cpu_percent=self.settings.max_cpu_percent,
                    max_ram_percent=self.settings.max_ram_percent,
                )
                if not ok:
                    logger.warning("Throttling worker %s: %s", self.worker_id, reason)
                    await asyncio.sleep(2.0)
                    continue

                if len(self._active_tasks) >= self.settings.worker_concurrency:
                    await asyncio.sleep(0.1)
                    continue

                try:
                    job = await queue.dequeue(self.worker_id)
                except Exception as exc:
                    logger.error("Redis dequeue error: %s", exc)
                    await asyncio.sleep(2.0)
                    continue

                if job is None:
                    await asyncio.sleep(0.2)
                    continue

                await self._semaphore.acquire()
                task = asyncio.create_task(self._run_job(processor, job))
                self._active_tasks.add(task)
                task.add_done_callback(self._on_task_done)

            # Drain in-flight tasks on graceful shutdown
            if self._active_tasks:
                logger.info("Draining %d active task(s)...", len(self._active_tasks))
                await asyncio.gather(*self._active_tasks, return_exceptions=True)
        finally:
            hb_task.cancel()
            await asyncio.gather(hb_task, return_exceptions=True)
            await platform_service.cleanup()
            if bot is not None:
                await bot.session.close()
            await redis_mgr.close()
            await db.dispose()
            logger.info("Worker %s stopped cleanly.", self.worker_id)

    async def _run_job(self, processor: JobProcessor, job) -> str:  # type: ignore[no-untyped-def]
        try:
            return await processor.process(job)
        finally:
            self._semaphore.release()

    def _on_task_done(self, task: asyncio.Task[str]) -> None:
        self._active_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.error("Unhandled worker task exception: %s", exc)


async def main() -> None:
    settings = get_settings()
    configure_logging(
        level=settings.log_level,
        log_dir=settings.log_dir,
        service_name="worker",
        json_output=settings.is_production,
    )
    runner = WorkerRunner(settings)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, runner.stop)
        except NotImplementedError:
            # Windows event loop fallback
            signal.signal(sig, lambda *_: runner.stop())
    await runner.run()


if __name__ == "__main__":
    asyncio.run(main())
