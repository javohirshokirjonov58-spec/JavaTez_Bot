"""Telegram bot server entrypoint."""

from __future__ import annotations

import asyncio
import logging

from aiogram.types import BotCommand

from app.bot import AppContext, create_bot, create_dispatcher
from app.config.settings import get_settings
from app.database.session import DatabaseManager
from app.monitoring.metrics import LatencyTracker
from app.platforms.registry import build_default_registry
from app.queue.jobs import RedisJobQueue
from app.queue.redis import RedisManager
from app.security.rate_limiter import RateLimiter
from app.services.platform_service import PlatformService
from app.services.url_service import URLService
from app.utils.logger import configure_logging

logger = logging.getLogger(__name__)


async def set_bot_commands(bot) -> None:  # type: ignore[no-untyped-def]
    commands = [
        BotCommand(command="start", description="Botni ishga tushirish"),
        BotCommand(command="help", description="Foydalanish yo'riqnomasi"),
        BotCommand(command="about", description="Loyiha haqida"),
        BotCommand(command="status", description="Bot va navbat holati"),
        BotCommand(command="cancel", description="Faol jarayonni bekor qilish"),
    ]
    await bot.set_my_commands(commands)


async def main() -> None:
    settings = get_settings()
    settings.ensure_directories()
    configure_logging(
        level=settings.log_level,
        log_dir=settings.log_dir,
        service_name="bot",
        json_output=settings.is_production,
    )

    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN is not configured. Please set it in .env")

    db = DatabaseManager(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_recycle=settings.db_pool_recycle,
    )
    redis_mgr = RedisManager(settings.redis_url, max_connections=settings.redis_max_connections)
    queue = RedisJobQueue(redis_mgr.client, visibility_timeout=settings.job_timeout + 120)
    registry = build_default_registry(settings)

    ctx = AppContext(
        settings=settings,
        db=db,
        redis_manager=redis_mgr,
        queue=queue,
        url_service=URLService(allowed_domains=settings.allowed_domains),
        platform_service=PlatformService(registry),
        rate_limiter=RateLimiter(
            max_requests=settings.rate_limit_requests,
            window_seconds=settings.rate_limit_window_seconds,
            redis_client=redis_mgr.client,
        ),
        latency=LatencyTracker(),
    )

    bot = create_bot(settings)
    dp = create_dispatcher(ctx)

    try:
        # Verify dependencies before accepting traffic
        db_ok = await db.ping()
        redis_ok = await redis_mgr.ping()
        logger.info("Startup dependency check: database=%s redis=%s", db_ok, redis_ok)
        if not settings.is_production and db_ok:
            await db.create_schema()
        await set_bot_commands(bot)
        await bot.delete_webhook(drop_pending_updates=False)
        logger.info("JavaTez_Bot polling started.")
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await ctx.platform_service.cleanup()
        await bot.session.close()
        await redis_mgr.close()
        await db.dispose()
        logger.info("JavaTez_Bot stopped cleanly.")


if __name__ == "__main__":
    asyncio.run(main())
