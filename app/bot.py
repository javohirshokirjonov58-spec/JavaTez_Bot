"""Telegram bot factory, dependency wiring, and handlers."""

from __future__ import annotations

from dataclasses import dataclass

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode

from app.config.settings import Settings
from app.database.session import DatabaseManager
from app.monitoring.metrics import LatencyTracker
from app.queue.jobs import RedisJobQueue
from app.queue.redis import RedisManager
from app.security.rate_limiter import RateLimiter
from app.services.platform_service import PlatformService
from app.services.url_service import URLService


@dataclass(slots=True)
class AppContext:
    """Shared lightweight async dependencies injected into Telegram handlers."""

    settings: Settings
    db: DatabaseManager
    redis_manager: RedisManager
    queue: RedisJobQueue
    url_service: URLService
    platform_service: PlatformService
    rate_limiter: RateLimiter
    latency: LatencyTracker


def create_bot(settings: Settings) -> Bot:
    """Create configured Aiogram 3 Bot instance (supports official or Local Bot API)."""
    session: AiohttpSession | None = None
    if settings.telegram_api_base_url:
        api = TelegramAPIServer.from_base(
            settings.telegram_api_base_url.rstrip("/"),
            is_local=settings.telegram_local_api,
        )
        session = AiohttpSession(api=api)

    return Bot(
        token=settings.bot_token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def create_dispatcher(ctx: AppContext) -> Dispatcher:
    """Create Dispatcher, attach shared context, and register all routers."""
    from app.handlers import admin, help, start, status, video

    dp = Dispatcher()
    dp["ctx"] = ctx

    # Order matters: command handlers before generic URL/text video handler
    dp.include_router(start.router)
    dp.include_router(help.router)
    dp.include_router(status.router)
    dp.include_router(admin.router)
    dp.include_router(video.router)
    return dp
