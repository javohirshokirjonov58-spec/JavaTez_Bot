"""/help and /about command handlers."""

from __future__ import annotations

import time

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app.bot import AppContext
from app.utils.messages import ABOUT_MESSAGE, HELP_MESSAGE

router = Router(name="help")


@router.message(Command("help"))
async def handle_help(message: Message, ctx: AppContext) -> None:
    started = time.perf_counter()
    await message.answer(HELP_MESSAGE)
    ctx.latency.record("cmd_help", (time.perf_counter() - started) * 1000.0)


@router.message(Command("about"))
async def handle_about(message: Message, ctx: AppContext) -> None:
    started = time.perf_counter()
    await message.answer(ABOUT_MESSAGE)
    ctx.latency.record("cmd_about", (time.perf_counter() - started) * 1000.0)
