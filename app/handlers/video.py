"""Fast non-blocking video URL handler — validates, persists, enqueues (<0.5s target)."""

from __future__ import annotations

import logging
import time
import uuid

from aiogram import F, Router
from aiogram.types import Message

from app.bot import AppContext
from app.database.models import JobStatus
from app.database.repositories import JobRepository, UserRepository
from app.queue.jobs import QueuedJob, build_idempotency_key
from app.security.url_validator import URLValidationError
from app.utils.messages import (
    MAINTENANCE_MESSAGE,
    NO_URL_MESSAGE,
    format_job_progress,
    get_error_message,
)

logger = logging.getLogger(__name__)
router = Router(name="video")


@router.message(F.text & ~F.text.startswith("/"))
async def handle_video_url(message: Message, ctx: AppContext) -> None:
    """Accept a user URL, validate fast, persist job, enqueue to Redis, and respond immediately."""
    started = time.perf_counter()
    user = message.from_user
    if user is None or not message.text:
        return

    # 1. Maintenance check (admins bypass maintenance mode)
    is_admin = user.id in ctx.settings.admin_ids
    try:
        if not is_admin and await ctx.queue.is_maintenance():
            await message.answer(MAINTENANCE_MESSAGE)
            return
    except Exception as exc:
        logger.warning("Maintenance check failed: %s", exc)

    # 2. Extract URL candidate
    raw_url = ctx.url_service.extract(message.text)
    if not raw_url:
        await message.answer(NO_URL_MESSAGE)
        return

    # 3. Rate limit check
    allowed, retry_after = await ctx.rate_limiter.is_allowed(user.id)
    if not allowed:
        await message.answer(
            f"{get_error_message('RATE_LIMITED')}\nQayta urinish: {int(retry_after)} soniya."
        )
        return

    # 4. Fast synchronous URL syntax & SSRF literal validation (sub-millisecond)
    val_started = time.perf_counter()
    try:
        validated = ctx.url_service.validate_fast(raw_url)
    except URLValidationError as exc:
        await message.answer(get_error_message(exc.error_code))
        return
    ctx.latency.record("url_validate", (time.perf_counter() - val_started) * 1000.0)

    # 5. Platform detection (never lie about unsupported platforms)
    adapter = ctx.platform_service.detect_adapter(validated.normalized_url)
    if not adapter.is_download_supported:
        await message.answer(
            f"<b>Aniqlangan platforma:</b> {adapter.display_name}\n\n"
            f"{get_error_message('PLATFORM_UNSUPPORTED')}"
        )
        return

    # 6. Enforce per-user active job limit
    try:
        active_jobs = await ctx.queue.get_user_active_jobs(user.id)
    except Exception as exc:
        logger.error("Redis unavailable while checking user active jobs: %s", exc)
        await message.answer(get_error_message("QUEUE_FULL"))
        return

    if len(active_jobs) >= ctx.settings.max_user_jobs:
        await message.answer(get_error_message("USER_JOB_LIMIT"))
        return

    # 7. Send immediate acknowledgement status message before DB I/O (<0.5s target)
    job_id = str(uuid.uuid4())
    idem_key = build_idempotency_key(user.id, validated.normalized_url)
    ack_text = format_job_progress(
        job_id=job_id,
        platform=adapter.display_name,
        status=JobStatus.QUEUED.value,
        progress_percent=0,
        detail="Vazifa navbatga joylanmoqda...",
    )
    status_msg = await message.answer(ack_text, reply_to_message_id=message.message_id)
    ctx.latency.record("video_ack", (time.perf_counter() - started) * 1000.0)

    # 8. Enqueue to Redis with idempotency protection
    q_started = time.perf_counter()
    queued_job = QueuedJob(
        job_id=job_id,
        user_db_id=0,
        telegram_user_id=user.id,
        chat_id=message.chat.id,
        url=validated.normalized_url,
        platform=adapter.name,
        status_message_id=status_msg.message_id,
        reply_to_message_id=message.message_id,
        priority=5,
        retries=0,
        max_retries=ctx.settings.max_job_retries,
        idempotency_key=idem_key,
    )

    try:
        enqueued, existing_id = await ctx.queue.enqueue(queued_job)
    except Exception as exc:
        logger.error("Failed to enqueue job %s: %s", job_id, exc)
        await status_msg.edit_text(get_error_message("QUEUE_FULL"))
        return
    ctx.latency.record("queue_enqueue", (time.perf_counter() - q_started) * 1000.0)

    if not enqueued:
        short_existing = (existing_id or job_id)[:8]
        await status_msg.edit_text(
            f"Bu havola bo'yicha vazifa allaqachon navbatda yoki qayta ishlanmoqda "
            f"(<code>{short_existing}</code>)."
        )
        return

    # 9. Persist user upsert + job metadata in a SINGLE DB transaction
    db_idem_key = f"{idem_key}:{job_id[:8]}"
    try:
        async with ctx.db.session_factory() as session:
            db_user = await UserRepository(session).upsert(
                telegram_id=user.id,
                username=user.username,
                first_name=user.first_name,
            )
            await JobRepository(session).create(
                job_id=job_id,
                user_id=db_user.id,
                telegram_chat_id=message.chat.id,
                source_platform=adapter.name,
                source_url=validated.normalized_url,
                status=JobStatus.QUEUED.value,
                idempotency_key=db_idem_key,
                status_message_id=status_msg.message_id,
            )
            await session.commit()
    except Exception as exc:
        logger.warning("Failed to record job %s in PostgreSQL: %s", job_id, exc)

    ctx.latency.record("video_handler_total", (time.perf_counter() - started) * 1000.0)
