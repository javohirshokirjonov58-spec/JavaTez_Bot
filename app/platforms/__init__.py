"""Platform adapter framework for JavaTez_Bot."""

from app.platforms.base import (
    BasePlatformAdapter,
    MediaDownloadResult,
    MediaMetadata,
    PlatformError,
    PlatformUnsupportedError,
)
from app.platforms.registry import PlatformRegistry, build_default_registry

__all__ = [
    "BasePlatformAdapter",
    "MediaDownloadResult",
    "MediaMetadata",
    "PlatformError",
    "PlatformRegistry",
    "PlatformUnsupportedError",
    "build_default_registry",
]
