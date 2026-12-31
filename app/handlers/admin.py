"""Protected administrator commands: /admin, /stats, /users, /jobs, /errors, /broadcast, /maintenance."""

from __future__ import annotations

import asyncio
import html
import logging

from aiogram import Router
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import Message

from app.bot import AppContext
from app.database.repositories import JobRepository, UserRepository
from app.monitoring.metrics import collect_system_metrics
from app.utils.messages import ADMIN_DENIED_MESSAGE, format_bytes

logger = logging.getLogger(__name__)
router = Router(name="admin")


def _is_admin(message: Message, ctx: AppContext) -> bool:
    user = message.from_user
    return user is not None and user.id in ctx.settings.admin_ids


@router.message(Command("admin"))
async def handle_admin(message: Message, ctx: AppContext) -> None:
    if not _is_admin(message, ctx):
        await message.answer(ADMIN_DENIED_MESSAGE)
        return
    await message.answer(
        "<b>Administrator menyusi</b>\n\n"
        "/stats — Tizim va vazifa statistikasi\n"
        "/users — Oxirgi foydalanuvchilar\n"
        "/jobs — Oxirgi vazifalar\n"
        "/errors — Oxirgi xatoliklar\n"
        "/broadcast &lt;matn&gt; — Barcha foydalanuvchilarga xabar yuborish\n"
        "/maintenance on|off — Texnik xizmat rejimi"
    )


@router.message(Command("stats"))
async def handle_stats(message: Message, ctx: AppContext) -> None:
    if not _is_admin(message, ctx):
        await message.answer(ADMIN_DENIED_MESSAGE)
        return

    async with ctx.db.session_factory() as session:
        user_repo = UserRepository(session)
        job_repo = JobRepository(session)
        total_users = await user_repo.count_total()
        today_users = await user_repo.count_today()
        job_stats = await job_repo.get_statistics()

    qlen = await ctx.queue.queue_lengths()
    workers = await ctx.queue.active_workers()
    metrics = collect_system_metrics(ctx.settings.storage_path)
    maintenance = await ctx.queue.is_maintenance()

    text = (
        "<b>JavaTez_Bot statistikasi</b>\n\n"
        f"• Jami foydalanuvchilar: {total_users}\n"
        f"• Bugungi foydalanuvchilar: {today_users}\n"
        f"• Jami vazifalar: {job_stats['total']}\n"
        f"• Muvaffaqiyatli: {job_stats['completed']}\n"
        f"• Xatoliklar: {job_stats['failed']}\n"
        f"• Bekor qilingan: {job_stats['cancelled']}\n"
        f"• O'rtacha qayta ishlash vaqti: {job_stats['avg_processing_seconds']} s\n"
        f"• Navbat uzunligi: {qlen['pending']} kutmoqda / {qlen['processing']} jarayonda\n"
        f"• Faol workerlar: {len(workers)}\n"
        f"• CPU: {metrics.cpu_percent}%\n"
        f"• RAM: {metrics.ram_percent}% ({metrics.ram_used_mb:.0f}/{metrics.ram_total_mb:.0f} MB)\n"
        f"• Disk bo'sh joyi: {format_bytes(metrics.disk_free_bytes)} ({metrics.disk_used_percent}% band)\n"
        f"• Texnik xizmat rejimi: {'Yoqilgan' if maintenance else 'O‘chirilgan'}"
    )
    await message.answer(text)


@router.message(Command("users"))
async def handle_users(message: Message, ctx: AppContext) -> None:
    if not _is_admin(message, ctx):
        await message.answer(ADMIN_DENIED_MESSAGE)
        return

    async with ctx.db.session_factory() as session:
        users = await UserRepository(session).list_recent(limit=20)

    if not users:
        await message.answer("Hozircha foydalanuvchilar yo'q.")
        return

    lines = ["<b>Oxirgi 20 foydalanuvchi:</b>\n"]
    for u in users:
        name = html.escape(u.first_name or "—")
        uname = f"@{html.escape(u.username)}" if u.username else "yo'q"
        lines.append(f"• <code>{u.telegram_id}</code> | {name} ({uname})")
    await message.answer("\n".join(lines))


@router.message(Command("jobs"))
async def handle_jobs(message: Message, ctx: AppContext) -> None:
    if not _is_admin(message, ctx):
        await message.answer(ADMIN_DENIED_MESSAGE)
        return

    async with ctx.db.session_factory() as session:
        jobs = await JobRepository(session).list_recent(limit=15)

    if not jobs:
        await message.answer("Hozircha vazifalar yo'q.")
        return

    lines = ["<b>Oxirgi 15 vazifa:</b>\n"]
    for j in jobs:
        lines.append(
            f"• <code>{j.id[:8]}</code> | {html.escape(j.source_platform)} | "
            f"<b>{j.status}</b> | {format_bytes(j.file_size)}"
        )
    await message.answer("\n".join(lines))


@router.message(Command("errors"))
async def handle_errors(message: Message, ctx: AppContext) -> None:
    if not _is_admin(message, ctx):
        await message.answer(ADMIN_DENIED_MESSAGE)
        return

    async with ctx.db.session_factory() as session:
        errors = await JobRepository(session).list_errors(limit=15)

    if not errors:
        await message.answer("Xatolik bilan yakunlangan vazifalar yo'q.")
        return

    lines = ["<b>Oxirgi xatoliklar:</b>\n"]
    for e in errors:
        code = html.escape(e.error_code or "UNKNOWN")
        msg = html.escape((e.error_message or "")[:120])
        lines.append(f"• <code>{e.id[:8]}</code> [{code}] {msg}")
    await message.answer("\n".join(lines))


@router.message(Command("maintenance"))
async def handle_maintenance(message: Message, ctx: AppContext) -> None:
    if not _is_admin(message, ctx):
        await message.answer(ADMIN_DENIED_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or parts[1].strip().lower() not in ("on", "off"):
        current = await ctx.queue.is_maintenance()
        await message.answer(
            f"Texnik xizmat rejimi: <b>{'ON' if current else 'OFF'}</b>\n"
            "O'zgartirish: <code>/maintenance on</code> yoki <code>/maintenance off</code>"
        )
        return

    enable = parts[1].strip().lower() == "on"
    await ctx.queue.set_maintenance(enable)
    await message.answer(f"Texnik xizmat rejimi {'yoqildi' if enable else 'o‘chirildi'}.")


@router.message(Command("broadcast"))
async def handle_broadcast(message: Message, ctx: AppContext) -> None:
    if not _is_admin(message, ctx):
        await message.answer(ADMIN_DENIED_MESSAGE)
        return

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Foydalanish: <code>/broadcast Xabar matni</code>")
        return

    text = parts[1].strip()
    async with ctx.db.session_factory() as session:
        user_ids = await UserRepository(session).list_all_telegram_ids()

    sent = 0
    failed = 0
    for uid in user_ids:
        try:
            await message.bot.send_message(chat_id=uid, text=text, parse_mode=None)  # type: ignore[union-attr]
            sent += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(min(float(exc.retry_after), 30.0))
            try:
                await message.bot.send_message(chat_id=uid, text=text, parse_mode=None)  # type: ignore[union-attr]
                sent += 1
            except TelegramAPIError:
                failed += 1
        except TelegramAPIError:
            failed += 1
        await asyncio.sleep(0.05)

    await message.answer(f"E'lon yakunlandi.\nYuborildi: {sent}\nXatolik: {failed}")
