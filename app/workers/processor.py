"""Job processor executing download -> smart FFmpeg -> validate -> Telegram deliver -> cleanup."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from app.config.settings import Settings
from app.database.models import JobStatus
from app.database.repositories import JobRepository, SystemLogRepository
from app.database.session import DatabaseManager
from app.platforms.base import PlatformError, PlatformUnsupportedError
from app.queue.jobs import QueuedJob, RedisJobQueue
from app.services.converter_service import ConverterError
from app.services.delivery_service import DeliveryError, DeliveryService
from app.services.media_service import MediaService
from app.utils.cleanup import create_job_dir, remove_path_safely
from app.utils.messages import format_job_progress, get_error_message

logger = logging.getLogger(__name__)


class ThrottledStatusUpdater:
    """Edits the user's Telegram status message without exceeding rate limits or spamming."""

    def __init__(
        self,
        bot: Bot | None,
        chat_id: int,
        message_id: int | None,
        job_id: str,
        platform: str,
        min_interval: float = 1.5,
    ) -> None:
        self.bot = bot
        self.chat_id = chat_id
        self.message_id = message_id
        self.job_id = job_id
        self.platform = platform
        self.min_interval = min_interval
        self._last_sent = 0.0
        self._last_text = ""

    async def update(
        self,
        status: str,
        progress: int | None = None,
        detail: str | None = None,
        *,
        force: bool = False,
    ) -> None:
        if self.bot is None or self.message_id is None:
            return
        now = time.monotonic()
        if not force and (now - self._last_sent) < self.min_interval:
            return
        text = format_job_progress(
            job_id=self.job_id,
            platform=self.platform,
            status=status,
            progress_percent=progress,
            detail=detail,
        )
        if text == self._last_text:
            return
        try:
            await self.bot.edit_message_text(
                chat_id=self.chat_id,
                message_id=self.message_id,
                text=text,
                parse_mode="HTML",
            )
            self._last_sent = now
            self._last_text = text
        except TelegramAPIError as exc:
            # Message might be unchanged or deleted by user — safe to ignore
            logger.debug("Status edit skipped for job %s: %s", self.job_id, exc)


class JobProcessor:
    """Executes one QueuedJob end-to-end with cancellation, retries, and guaranteed cleanup."""

    def __init__(
        self,
        settings: Settings,
        db: DatabaseManager,
        queue: RedisJobQueue,
        media_service: MediaService,
        delivery_service: DeliveryService | None = None,
        bot: Bot | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.queue = queue
        self.media_service = media_service
        self.delivery_service = delivery_service
        self.bot = bot

    async def _db_update(self, job_id: str, status: str, **kwargs: Any) -> None:
        try:
            async with self.db.session_factory() as session:
                repo = JobRepository(session)
                await repo.update_status(job_id, status, **kwargs)
                await session.commit()
        except Exception as exc:
            logger.warning("Failed to persist job %s status=%s: %s", job_id, status, exc)

    async def _log_system_event(self, event_type: str, severity: str, message: str) -> None:
        try:
            async with self.db.session_factory() as session:
                await SystemLogRepository(session).add(event_type, severity, message)
                await session.commit()
        except Exception as exc:
            logger.debug("System log insert skipped: %s", exc)

    async def _ensure_not_cancelled(self, job: QueuedJob) -> None:
        if await self.queue.is_cancelled(job.job_id):
            raise asyncio.CancelledError(f"Job {job.job_id} was cancelled by user")

    async def _lease_refresher(self, job_id: str) -> None:
        interval = max(15.0, self.settings.job_timeout / 6.0)
        while True:
            await asyncio.sleep(interval)
            try:
                await self.queue.extend_lease(job_id)
            except Exception as exc:
                logger.debug("Lease extend skipped for %s: %s", job_id, exc)

    async def process(self, job: QueuedJob) -> str:
        """Process a single job and return its final status."""
        job_dir = create_job_dir(self.settings.storage_path, job.job_id)
        updater = ThrottledStatusUpdater(
            bot=self.bot,
            chat_id=job.chat_id,
            message_id=job.status_message_id,
            job_id=job.job_id,
            platform=job.platform,
            min_interval=self.settings.status_update_min_interval,
        )
        refresher_task = asyncio.create_task(self._lease_refresher(job.job_id))

        try:
            await self._ensure_not_cancelled(job)
            await self._db_update(
                job.job_id,
                JobStatus.PROCESSING.value,
                progress_percent=5,
                mark_started=True,
                retry_count=job.retries,
            )
            await self.queue.update_state(job.job_id, JobStatus.PROCESSING.value, 5, "Yuklab olinmoqda...")
            await updater.update(JobStatus.PROCESSING.value, 5, "Manbadan olinmoqda...", force=True)

            async def _dl_progress(pct: int, detail: str) -> None:
                scaled = max(5, min(50, 5 + int(pct * 0.45)))
                await self.queue.update_state(job.job_id, JobStatus.PROCESSING.value, scaled, detail)
                await updater.update(JobStatus.PROCESSING.value, scaled, detail)

            # Wrap entire execution with configured job timeout
            async with asyncio.timeout(self.settings.job_timeout):
                _, source_path, metadata = await self.media_service.download(
                    url=job.url,
                    job_dir=job_dir,
                    progress_callback=_dl_progress,
                )
                await self._ensure_not_cancelled(job)

                # Smart FFmpeg processing
                await self._db_update(job.job_id, JobStatus.CONVERTING.value, progress_percent=55)
                await self.queue.update_state(
                    job.job_id, JobStatus.CONVERTING.value, 55, "MP4 formati tekshirilmoqda..."
                )
                await updater.update(
                    JobStatus.CONVERTING.value, 55, "MP4 formati tekshirilmoqda...", force=True
                )

                async def _conv_progress(pct: int, detail: str) -> None:
                    scaled = max(55, min(88, 55 + int(pct * 0.33)))
                    await self.queue.update_state(job.job_id, JobStatus.CONVERTING.value, scaled, detail)
                    await updater.update(JobStatus.CONVERTING.value, scaled, detail)

                prepared = await self.media_service.prepare_mp4(
                    source_path=source_path,
                    metadata=metadata,
                    job_dir=job_dir,
                    progress_callback=_conv_progress,
                )
                await self._ensure_not_cancelled(job)

                # Telegram delivery with duplicate-delivery lock
                if self.delivery_service is not None:
                    acquired = await self.queue.acquire_delivery_lock(job.job_id)
                    if not acquired:
                        logger.info("Skipping duplicate delivery for job %s", job.job_id)
                    else:
                        await self._db_update(
                            job.job_id,
                            JobStatus.UPLOADING.value,
                            progress_percent=92,
                            file_size=prepared.file_size,
                            duration=prepared.duration,
                        )
                        await self.queue.update_state(
                            job.job_id, JobStatus.UPLOADING.value, 92, "Telegramga yuborilmoqda..."
                        )
                        await updater.update(
                            JobStatus.UPLOADING.value, 92, "Telegramga yuborilmoqda...", force=True
                        )
                        await self.delivery_service.send_video(
                            chat_id=job.chat_id,
                            media=prepared,
                            reply_to_message_id=job.reply_to_message_id,
                        )

            await self._db_update(
                job.job_id,
                JobStatus.COMPLETED.value,
                progress_percent=100,
                file_size=prepared.file_size,
                duration=prepared.duration,
                mark_completed=True,
            )
            await self.queue.mark_terminal(
                job.job_id,
                JobStatus.COMPLETED.value,
                telegram_user_id=job.telegram_user_id,
                detail=f"Yakunlandi ({prepared.processing_action})",
            )
            await updater.update(
                JobStatus.COMPLETED.value, 100, "Video muvaffaqiyatli yuborildi!", force=True
            )
            logger.info(
                "Job %s completed (platform=%s action=%s size=%d)",
                job.job_id,
                job.platform,
                prepared.processing_action,
                prepared.file_size,
                extra={"job_id": job.job_id, "platform": job.platform},
            )
            return JobStatus.COMPLETED.value

        except asyncio.CancelledError:
            await self._db_update(
                job.job_id,
                JobStatus.CANCELLED.value,
                error_code="CANCELLED",
                mark_completed=True,
            )
            await self.queue.mark_terminal(
                job.job_id,
                JobStatus.CANCELLED.value,
                telegram_user_id=job.telegram_user_id,
                detail="Bekor qilindi",
            )
            await updater.update(JobStatus.CANCELLED.value, None, "Jarayon bekor qilindi.", force=True)
            return JobStatus.CANCELLED.value

        except (PlatformUnsupportedError, PlatformError, ConverterError, DeliveryError) as exc:
            return await self._handle_failure(
                job=job,
                error_code=exc.error_code,
                error_message=str(exc),
                updater=updater,
                retryable=exc.error_code in ("TIMEOUT", "DOWNLOAD_FAILED", "DELIVERY_FAILED"),
            )

        except TimeoutError:
            return await self._handle_failure(
                job=job,
                error_code="TIMEOUT",
                error_message=f"Job exceeded timeout of {self.settings.job_timeout}s",
                updater=updater,
                retryable=True,
            )

        except Exception as exc:
            logger.exception("Unexpected error processing job %s: %s", job.job_id, exc)
            return await self._handle_failure(
                job=job,
                error_code="INTERNAL_ERROR",
                error_message=str(exc),
                updater=updater,
                retryable=False,
            )

        finally:
            refresher_task.cancel()
            await asyncio.gather(refresher_task, return_exceptions=True)
            # Always clean up temporary files for this job
            remove_path_safely(self.settings.storage_path, job_dir)

    async def _handle_failure(
        self,
        job: QueuedJob,
        error_code: str,
        error_message: str,
        updater: ThrottledStatusUpdater,
        *,
        retryable: bool,
    ) -> str:
        # Attempt bounded retry for transient failures
        if retryable and await self.queue.requeue_for_retry(job):
            logger.warning(
                "Requeued job %s after %s (retry %d/%d)",
                job.job_id,
                error_code,
                job.retries,
                job.max_retries,
            )
            await self._db_update(
                job.job_id,
                JobStatus.QUEUED.value,
                retry_count=job.retries,
                error_code=error_code,
                error_message=error_message,
            )
            await updater.update(
                JobStatus.QUEUED.value,
                None,
                f"Vaqtinchalik xatolik, qayta urinish ({job.retries}/{job.max_retries})...",
                force=True,
            )
            return JobStatus.QUEUED.value

        await self._db_update(
            job.job_id,
            JobStatus.FAILED.value,
            error_code=error_code,
            error_message=error_message,
            mark_completed=True,
        )
        await self.queue.mark_terminal(
            job.job_id,
            JobStatus.FAILED.value,
            telegram_user_id=job.telegram_user_id,
            detail=error_code,
        )
        await self._log_system_event(
            event_type="JOB_FAILED",
            severity="WARNING" if error_code == "PLATFORM_UNSUPPORTED" else "ERROR",
            message=f"job={job.job_id} platform={job.platform} code={error_code} msg={error_message}",
        )
        await updater.update(
            JobStatus.FAILED.value,
            None,
            get_error_message(error_code),
            force=True,
        )
        return JobStatus.FAILED.value
