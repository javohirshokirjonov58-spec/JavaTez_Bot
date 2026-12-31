"""Base interface, typed models, and exceptions for platform adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlsplit

ProgressCallback = Callable[[int, str], Awaitable[None]]


class PlatformError(Exception):
    """Base error raised by platform adapters."""

    def __init__(self, message: str, error_code: str = "DOWNLOAD_FAILED") -> None:
        super().__init__(message)
        self.error_code = error_code


class PlatformUnsupportedError(PlatformError):
    """Raised when a platform is recognized but direct extraction is not permitted/available."""

    def __init__(self, platform_name: str, reason: str | None = None) -> None:
        msg = reason or (
            f"{platform_name} direct media extraction is not enabled without an official API "
            "or permitted media URL."
        )
        super().__init__(msg, error_code="PLATFORM_UNSUPPORTED")
        self.platform_name = platform_name


@dataclass(slots=True)
class MediaMetadata:
    """Lightweight metadata describing a remote video resource."""

    platform: str
    url: str
    title: str = "JavaTez Video"
    duration: float | None = None
    file_size: int | None = None
    content_type: str | None = None
    width: int | None = None
    height: int | None = None
    filename: str | None = None
    extra: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class MediaDownloadResult:
    """Result returned after downloading a permitted media file to disk."""

    file_path: Path
    metadata: MediaMetadata
    bytes_downloaded: int
    container: str


class BasePlatformAdapter(ABC):
    """Unified asynchronous interface implemented by all platform adapters.

    Adding a new platform only requires subclassing BasePlatformAdapter and
    registering it in PlatformRegistry — bot handler logic does not change.
    """

    name: ClassVar[str] = "unknown"
    display_name: ClassVar[str] = "Unknown"
    domains: ClassVar[tuple[str, ...]] = ()
    is_download_supported: ClassVar[bool] = False

    def matches_url(self, url: str) -> bool:
        """Return True if this adapter handles the domain of the given URL."""
        if not self.domains:
            return False
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        return any(host == d or host.endswith(f".{d}") for d in self.domains)

    @abstractmethod
    async def validate_url(self, url: str) -> bool:
        """Validate URL syntax, permissions, and safety rules for this platform."""

    @abstractmethod
    async def get_metadata(self, url: str) -> MediaMetadata:
        """Fetch permitted metadata for the target media URL."""

    @abstractmethod
    async def get_media(
        self,
        url: str,
        destination_dir: Path,
        max_file_size: int,
        progress_callback: ProgressCallback | None = None,
    ) -> MediaDownloadResult:
        """Download permitted media into destination_dir without loading it fully into RAM."""

    async def cleanup(self) -> None:
        """Release any resources (HTTP sessions, temporary buffers) owned by the adapter."""
        return None
