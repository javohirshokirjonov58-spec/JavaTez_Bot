"""Integration tests for JobProcessor lifecycle and Aiogram handlers."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.bot import AppContext
from app.config.settings import Settings
from app.database.models import JobStatus
from app.database.repositories import JobRepository, UserRepository
from app.database.session import DatabaseManager
from app.handlers.admin import handle_admin, handle_maintenance, handle_stats
from app.handlers.help import handle_about, handle_help
from app.handlers.start import handle_start
from app.handlers.status import handle_cancel, handle_status
from app.handlers.video import handle_video_url
from app.monitoring.metrics import LatencyTracker
from app.platforms.base import MediaMetadata, PlatformUnsupportedError
from app.platforms.registry import build_default_registry
from app.queue.jobs import QueuedJob, RedisJobQueue
from app.security.rate_limiter import RateLimiter
from app.services.converter_service import ConverterService
from app.services.media_service import PreparedMedia
from app.services.platform_service import PlatformService
from app.services.url_service import URLService
from app.utils.messages import ADMIN_DENIED_MESSAGE, START_MESSAGE
from app.workers.processor import JobProcessor
from tests.conftest import make_mp4_bytes


def _make_fake_message(text: str, user_id: int = 12345, username: str = "tester", msg_id: int = 1):
    sent_status = SimpleNamespace(message_id=msg_id + 100, edit_text=AsyncMock())
    msg = SimpleNamespace(
        text=text,
        message_id=msg_id,
        chat=SimpleNamespace(id=user_id),
        from_user=SimpleNamespace(id=user_id, username=username, first_name="Test"),
        bot=SimpleNamespace(send_message=AsyncMock()),
        answer=AsyncMock(return_value=sent_status),
    )
    return msg, sent_status


async def test_job_processor_full_lifecycle_and_cleanup(
    test_settings: Settings,
    db_manager: DatabaseManager,
    job_queue: RedisJobQueue,
) -> None:
    async with db_manager.session_factory() as session:
        user = await UserRepository(session).upsert(telegram_id=10, username="alice", first_name="Alice")
        await JobRepository(session).create(
            job_id="proc-job-1",
            user_id=user.id,
            telegram_chat_id=10,
            source_platform="direct_media",
            source_url="https://93.184.216.34/video.mp4",
            status=JobStatus.QUEUED.value,
        )
        await session.commit()
        user_db_id = user.id

    media_service = AsyncMock()

    async def fake_download(url: str, job_dir: Path, progress_callback=None):
        src = job_dir / "video.mp4"
        src.write_bytes(make_mp4_bytes(512))
        if progress_callback:
            await progress_callback(100, "done")
        return (
            None,
            src,
            MediaMetadata(platform="direct_media", url=url, title="Test Clip", filename="video.mp4"),
        )

    async def fake_prepare(source_path: Path, metadata: MediaMetadata, job_dir: Path, progress_callback=None):
        return PreparedMedia(
            file_path=source_path,
            thumbnail_path=None,
            metadata=metadata,
            duration=8.0,
            width=640,
            height=360,
            file_size=source_path.stat().st_size,
            processing_action="passthrough",
        )

    media_service.download = AsyncMock(side_effect=fake_download)
    media_service.prepare_mp4 = AsyncMock(side_effect=fake_prepare)

    delivery = AsyncMock()
    delivery.send_video = AsyncMock(return_value=999)

    job = QueuedJob(
        job_id="proc-job-1",
        user_db_id=user_db_id,
        telegram_user_id=10,
        chat_id=10,
        url="https://93.184.216.34/video.mp4",
        platform="direct_media",
    )
    await job_queue.enqueue(job)
    popped = await job_queue.dequeue("w1")
    assert popped is not None

    processor = JobProcessor(
        settings=test_settings,
        db=db_manager,
        queue=job_queue,
        media_service=media_service,
        delivery_service=delivery,
        bot=None,
    )
    result = await processor.process(popped)
    assert result == JobStatus.COMPLETED.value
    delivery.send_video.assert_awaited_once()

    # Temp directory must be cleaned up automatically
    assert not (test_settings.storage_path / "proc-job-1").exists()
    assert await job_queue.get_user_active_jobs(10) == []

    async with db_manager.session_factory() as session:
        stored = await JobRepository(session).get_by_id("proc-job-1")
        assert stored is not None
        assert stored.status == JobStatus.COMPLETED.value


async def test_job_processor_handles_unsupported_platform(
    test_settings: Settings,
    db_manager: DatabaseManager,
    job_queue: RedisJobQueue,
) -> None:
    media_service = AsyncMock()
    media_service.download = AsyncMock(side_effect=PlatformUnsupportedError("YouTube"))
    processor = JobProcessor(
        settings=test_settings,
        db=db_manager,
        queue=job_queue,
        media_service=media_service,
    )
    job = QueuedJob(
        job_id="unsup-1",
        user_db_id=1,
        telegram_user_id=10,
        chat_id=10,
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        platform="youtube",
        max_retries=2,
    )
    status = await processor.process(job)
    # Must NOT retry unsupported platform errors
    assert status == JobStatus.FAILED.value


async def test_handlers_end_to_end(
    test_settings: Settings,
    db_manager: DatabaseManager,
    job_queue: RedisJobQueue,
    fake_redis,
) -> None:
    ctx = AppContext(
        settings=test_settings,
        db=db_manager,
        redis_manager=SimpleNamespace(ping=AsyncMock(return_value=True)),  # type: ignore[arg-type]
        queue=job_queue,
        url_service=URLService(allowed_domains=test_settings.allowed_domains),
        platform_service=PlatformService(build_default_registry(test_settings)),
        rate_limiter=RateLimiter(max_requests=20, window_seconds=60, redis_client=fake_redis),
        latency=LatencyTracker(),
    )

    # /start, /help, /about
    m_start, _ = _make_fake_message("/start", user_id=500)
    await handle_start(m_start, ctx)
    assert m_start.answer.call_args.args[0] == START_MESSAGE

    m_help, _ = _make_fake_message("/help", user_id=500)
    await handle_help(m_help, ctx)
    assert "yo'riqnomasi" in m_help.answer.call_args.args[0]

    m_about, _ = _make_fake_message("/about", user_id=500)
    await handle_about(m_about, ctx)
    assert "JavaTez_Bot" in m_about.answer.call_args.args[0]

    # Reject unsafe URL
    m_bad, _ = _make_fake_message("http://127.0.0.1/secret.mp4", user_id=500)
    await handle_video_url(m_bad, ctx)
    assert "taqiqlangan" in m_bad.answer.call_args.args[0].lower()

    # Honest response for unsupported platform
    m_yt, _ = _make_fake_message("https://www.youtube.com/watch?v=dQw4w9WgXcQ", user_id=500)
    await handle_video_url(m_yt, ctx)
    assert "youtube" in m_yt.answer.call_args.args[0].lower()

    # Accept valid direct MP4 URL and enqueue
    m_ok, _ = _make_fake_message("https://93.184.216.34/video.mp4", user_id=500)
    await handle_video_url(m_ok, ctx)
    assert (await job_queue.queue_lengths())["pending"] == 1

    # /status shows active job
    m_status, _ = _make_fake_message("/status", user_id=500)
    await handle_status(m_status, ctx)
    assert "Navbatda: 1" in m_status.answer.call_args.args[0]

    # /cancel cancels it
    m_cancel, _ = _make_fake_message("/cancel", user_id=500)
    await handle_cancel(m_cancel, ctx)
    assert (await job_queue.queue_lengths())["pending"] == 0

    # Admin authorization guard
    m_nonadmin, _ = _make_fake_message("/admin", user_id=500)
    await handle_admin(m_nonadmin, ctx)
    assert m_nonadmin.answer.call_args.args[0] == ADMIN_DENIED_MESSAGE

    # Admin commands succeed for authorized admin ID
    m_admin, _ = _make_fake_message("/admin", user_id=999001)
    await handle_admin(m_admin, ctx)
    assert "Administrator menyusi" in m_admin.answer.call_args.args[0]

    m_stats, _ = _make_fake_message("/stats", user_id=999001)
    await handle_stats(m_stats, ctx)
    assert "Jami foydalanuvchilar: 1" in m_stats.answer.call_args.args[0]

    m_maint, _ = _make_fake_message("/maintenance on", user_id=999001)
    await handle_maintenance(m_maint, ctx)
    assert await job_queue.is_maintenance() is True

    # Ensure ConverterService binary check executes safely without crashing
    _ = ConverterService().is_available()
