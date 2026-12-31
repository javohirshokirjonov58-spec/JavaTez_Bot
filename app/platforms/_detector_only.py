"""Read-only detector adapters for third-party social platforms.

These adapters accurately detect supported domains and refuse unauthorized
extraction so the bot never bypasses DRM, login walls, or platform restrictions.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from app.platforms.base import (
    BasePlatformAdapter,
    MediaDownloadResult,
    MediaMetadata,
    PlatformError,
    PlatformUnsupportedError,
    ProgressCallback,
)
from app.security.url_validator import URLValidationError, validate_url_syntax


class _DetectorOnlyAdapter(BasePlatformAdapter):
    """Shared base for platforms awaiting official API/partner media credentials."""

    is_download_supported: ClassVar[bool] = False

    async def validate_url(self, url: str) -> bool:
        try:
            validate_url_syntax(url)
        except URLValidationError as exc:
            raise PlatformError(str(exc), error_code=exc.error_code) from exc
        if not self.matches_url(url):
            raise PlatformError(f"Not a {self.display_name} URL", error_code="INVALID_URL")
        return True

    async def get_metadata(self, url: str) -> MediaMetadata:
        await self.validate_url(url)
        return MediaMetadata(
            platform=self.name,
            url=url,
            title=f"{self.display_name} video",
            extra={"status": "requires_official_api"},
        )

    async def get_media(
        self,
        url: str,
        destination_dir: Path,
        max_file_size: int,
        progress_callback: ProgressCallback | None = None,
    ) -> MediaDownloadResult:
        raise PlatformUnsupportedError(self.display_name)
