"""Platform detection and adapter resolution service."""

from __future__ import annotations

from app.platforms.base import BasePlatformAdapter
from app.platforms.registry import PlatformRegistry


class PlatformService:
    """Detects source platforms and returns matching adapters."""

    def __init__(self, registry: PlatformRegistry) -> None:
        self.registry = registry

    def detect_adapter(self, url: str) -> BasePlatformAdapter:
        return self.registry.detect(url)

    def detect_platform_name(self, url: str) -> str:
        return self.registry.detect(url).name

    def is_download_supported(self, url: str) -> bool:
        return self.registry.detect(url).is_download_supported

    def list_platforms(self) -> list[dict[str, object]]:
        return self.registry.list_platforms()

    async def cleanup(self) -> None:
        await self.registry.cleanup_all()
