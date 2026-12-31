"""YouTube platform adapter (official Data API v3 metadata only; no DRM/protection bypass)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import ClassVar
from urllib.parse import parse_qs, urlsplit

import httpx

from app.platforms.base import (
    BasePlatformAdapter,
    MediaDownloadResult,
    MediaMetadata,
    PlatformError,
    PlatformUnsupportedError,
    ProgressCallback,
)
from app.security.url_validator import URLValidationError, validate_url_syntax

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def extract_youtube_video_id(url: str) -> str | None:
    """Extract canonical 11-character YouTube video ID from standard URLs."""
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "youtu.be":
        candidate = parsed.path.strip("/").split("/")[0]
        return candidate if _VIDEO_ID_RE.match(candidate) else None
    if host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
        if parsed.path == "/watch":
            qs = parse_qs(parsed.query)
            candidate = qs.get("v", [""])[0]
            return candidate if _VIDEO_ID_RE.match(candidate) else None
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in ("shorts", "embed", "live", "v"):
            candidate = parts[1]
            return candidate if _VIDEO_ID_RE.match(candidate) else None
    return None


class YouTubeAdapter(BasePlatformAdapter):
    """Detects YouTube links and optionally fetches metadata via official YouTube Data API v3.

    Direct video stream extraction is intentionally not enabled because YouTube's
    standard web pages require bypassing platform protections/terms without an
    authorized media URL or partner API.
    """

    name: ClassVar[str] = "youtube"
    display_name: ClassVar[str] = "YouTube"
    domains: ClassVar[tuple[str, ...]] = (
        "youtube.com",
        "youtu.be",
        "youtube-nocookie.com",
    )
    is_download_supported: ClassVar[bool] = False

    def __init__(self, api_key: str = "", http_timeout: float = 15.0) -> None:
        self._api_key = api_key
        self._http_timeout = http_timeout

    async def validate_url(self, url: str) -> bool:
        try:
            validate_url_syntax(url)
        except URLValidationError as exc:
            raise PlatformError(str(exc), error_code=exc.error_code) from exc
        if not self.matches_url(url):
            raise PlatformError("Not a YouTube URL", error_code="INVALID_URL")
        return True

    async def get_metadata(self, url: str) -> MediaMetadata:
        await self.validate_url(url)
        video_id = extract_youtube_video_id(url)
        if not self._api_key or not video_id:
            return MediaMetadata(
                platform=self.name,
                url=url,
                title="YouTube video",
                extra={"video_id": video_id or ""},
            )

        async with httpx.AsyncClient(timeout=self._http_timeout) as client:
            resp = await client.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "snippet", "id": video_id, "key": self._api_key},
            )
            if resp.status_code != 200:
                raise PlatformError(
                    f"YouTube Data API error: HTTP {resp.status_code}",
                    error_code="DOWNLOAD_FAILED",
                )
            data = resp.json()
            items = data.get("items") or []
            if not items:
                raise PlatformError("YouTube video not found or private", error_code="INVALID_MEDIA")
            snippet = items[0].get("snippet", {})
            return MediaMetadata(
                platform=self.name,
                url=url,
                title=snippet.get("title", "YouTube video"),
                extra={"video_id": video_id, "channel": snippet.get("channelTitle", "")},
            )

    async def get_media(
        self,
        url: str,
        destination_dir: Path,
        max_file_size: int,
        progress_callback: ProgressCallback | None = None,
    ) -> MediaDownloadResult:
        raise PlatformUnsupportedError(
            self.display_name,
            "YouTube direct downloading is not enabled; only official API metadata is permitted.",
        )
