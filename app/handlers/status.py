"""/status and /cancel command handlers."""

from __future__ import annotations

import logging
import time

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app.bot import AppContext
from app.database.models import JobStatus
from app.database.repositories import JobRepository
from app.monitoring.health import check_health
from app.utils.messages import (
    CANCELLED_MESSAGE,
    NO_ACTIVE_JOB_MESSAGE,
    STATUS_LABELS,
)

logger = logging.getLogger(__name__)
router = Router(name="status")


@router.message(Command("status"))
async def handle_status(message: Message, ctx: AppContext) -> None:
    started = time.perf_counter()
    health = await check_health(ctx.settings, db=ctx.db, redis=ctx.redis_manager)
    qlen = {"pending": 0, "processing": 0}
    workers = []
    maintenance = False
    user_jobs: list[str] = []

    if health.redis:
        try:
            qlen = await ctx.queue.queue_lengths()
            workers = await ctx.queue.active_workers()
            maintenance = await ctx.queue.is_maintenance()
            if message.from_user is not None:
                user_jobs = await ctx.queue.get_user_active_jobs(message.from_user.id)
        except Exception as exc:
            logger.warning("Status Redis query failed: %s", exc)

    state_text = (
        "🛠 Texnik xizmat" if maintenance else ("✅ Ishlamoqda" if health.healthy else "⚠️ Qisman cheklangan")
    )
    ffmpeg_status = "✅" if health.ffmpeg and health.ffprobe else ("✅ (ffmpeg)" if health.ffmpeg else "⚠️")
    lines = [
        "<b>JavaTez_Bot holati</b>",
        "",
        f"• Tizim: {state_text}",
        f"• Ma'lumotlar bazasi: {'✅' if health.database else '❌'}",
        f"• Navbat (Redis): {'✅' if health.redis else '❌'}",
        f"• FFmpeg: {ffmpeg_status}",
        f"• Faol workerlar: {len(workers)}",
        f"• Navbatda: {qlen['pending']} | Jarayonda: {qlen['processing']}",
    ]

    if user_jobs:
        latest_id = user_jobs[-1]
        state = await ctx.queue.get_state(latest_id)
        status_label = STATUS_LABELS.get(state.get("status", "QUEUED"), state.get("status", ""))
        lines.append("")
        lines.append(f"<b>Sizning faol vazifangiz:</b> <code>{latest_id[:8]}</code> — {status_label}")

    await message.answer("\n".join(lines))
    ctx.latency.record("cmd_status", (time.perf_counter() - started) * 1000.0)


@router.message(Command("cancel"))
async def handle_cancel(message: Message, ctx: AppContext) -> None:
    started = time.perf_counter()
    user = message.from_user
    if user is None:
        return

    try:
        active_ids = await ctx.queue.get_user_active_jobs(user.id)
    except Exception as exc:
        logger.warning("Failed to list active jobs for cancel: %s", exc)
        active_ids = []

    if not active_ids:
        await message.answer(NO_ACTIVE_JOB_MESSAGE)
        return

    cancelled_count = 0
    for job_id in active_ids:
        ok = await ctx.queue.request_cancel(job_id, user.id)
        if ok:
            cancelled_count += 1
            try:
                async with ctx.db.session_factory() as session:
                    await JobRepository(session).update_status(
                        job_id,
                        JobStatus.CANCELLED.value,
                        error_code="CANCELLED",
                        mark_completed=True,
                    )
                    await session.commit()
            except Exception as exc:
                logger.debug("Cancel DB update warning for %s: %s", job_id, exc)

    if cancelled_count:
        await message.answer(f"{CANCELLED_MESSAGE} ({cancelled_count} ta vazifa)")
    else:
        await message.answer(NO_ACTIVE_JOB_MESSAGE)

    ctx.latency.record("cmd_cancel", (time.perf_counter() - started) * 1000.0)
