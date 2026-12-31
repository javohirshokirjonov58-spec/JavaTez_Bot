"""/start command handler."""

from __future__ import annotations

import logging
import time

from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from app.bot import AppContext
from app.database.repositories import UserRepository
from app.utils.messages import START_MESSAGE

logger = logging.getLogger(__name__)
router = Router(name="start")


@router.message(CommandStart())
async def handle_start(message: Message, ctx: AppContext) -> None:
    started = time.perf_counter()
    user = message.from_user
    if user is not None:
        try:
            async with ctx.db.session_factory() as session:
                await UserRepository(session).upsert(
                    telegram_id=user.id,
                    username=user.username,
                    first_name=user.first_name,
                )
                await session.commit()
        except Exception as exc:
            logger.warning("Failed to upsert user %s on /start: %s", user.id, exc)

    await message.answer(START_MESSAGE)
    ctx.latency.record("cmd_start", (time.perf_counter() - started) * 1000.0)
