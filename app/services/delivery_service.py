"""Telegram MP4 delivery service with retries, rate-limit backoff, and validation."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import FSInputFile

from app.security.file_validator import FileValidationError, sanitize_filename, validate_video_file
from app.services.media_service import PreparedMedia
from app.utils.messages import format_bytes, format_duration

logger = logging.getLogger(__name__)


class DeliveryError(Exception):
    """Raised when Telegram delivery fails after retries or due to a permanent error."""

    def __init__(self, message: str, error_code: str = "DELIVERY_FAILED") -> None:
        super().__init__(message)
        self.error_code = error_code


class DeliveryService:
    """Delivers validated MP4 files to Telegram users safely."""

    def __init__(
        self,
        bot: Bot,
        max_file_size: int = 50 * 1024 * 1024,
        max_retries: int = 3,
    ) -> None:
        self.bot = bot
        self.max_file_size = max_file_size
        self.max_retries = max_retries

    def _validate_before_send(self, media: PreparedMedia) -> None:
        if not media.file_path.exists() or not media.file_path.is_file():
            raise DeliveryError("Prepared video file missing", "DELIVERY_FAILED")
        try:
            container = validate_video_file(
                media.file_path,
                max_file_size=self.max_file_size,
                allowed_containers=frozenset({"mp4", "mov"}),
            )
        except FileValidationError as exc:
            raise DeliveryError(str(exc), exc.error_code) from exc
        if container not in ("mp4", "mov"):
            raise DeliveryError(f"Expected MP4 container, got {container}", "CONVERSION_FAILED")

    async def send_video(
        self,
        chat_id: int,
        media: PreparedMedia,
        reply_to_message_id: int | None = None,
    ) -> int:
        """Upload MP4 video to Telegram and return sent message ID."""
        self._validate_before_send(media)

        filename = sanitize_filename(
            media.metadata.filename or media.metadata.title or "javatez_video",
            default_ext=".mp4",
        )
        caption = (
            f"🎬 <b>{media.metadata.title[:200]}</b>\n"
            f"📦 {format_bytes(media.file_size)} • ⏱ {format_duration(media.duration)}\n"
            "@JavaTez_Bot"
        )
        video_input = FSInputFile(path=Path(media.file_path), filename=filename)
        thumb_input = (
            FSInputFile(path=Path(media.thumbnail_path), filename="thumb.jpg")
            if media.thumbnail_path and media.thumbnail_path.exists()
            else None
        )
        duration_int = int(round(media.duration)) if media.duration is not None else None

        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                sent = await self.bot.send_video(
                    chat_id=chat_id,
                    video=video_input,
                    thumbnail=thumb_input,
                    duration=duration_int,
                    width=media.width,
                    height=media.height,
                    caption=caption,
                    parse_mode="HTML",
                    supports_streaming=True,
                    reply_to_message_id=reply_to_message_id,
                )
                return sent.message_id
            except TelegramRetryAfter as exc:
                wait_for = min(float(exc.retry_after) + 0.5, 60.0)
                logger.warning("Telegram flood control: waiting %.1fs (attempt %d)", wait_for, attempt)
                await asyncio.sleep(wait_for)
                last_exc = exc
            except (TelegramNetworkError, TelegramServerError) as exc:
                backoff = min(2.0**attempt, 15.0)
                logger.warning("Transient Telegram error on attempt %d: %s", attempt, exc)
                await asyncio.sleep(backoff)
                last_exc = exc
            except TelegramForbiddenError as exc:
                raise DeliveryError(
                    "Bot was blocked by user or cannot message chat", "DELIVERY_FAILED"
                ) from exc
            except TelegramBadRequest as exc:
                raise DeliveryError(f"Telegram rejected video: {exc}", "DELIVERY_FAILED") from exc

        raise DeliveryError(
            f"Failed to send video after {self.max_retries} attempts: {last_exc}",
            "DELIVERY_FAILED",
        )
