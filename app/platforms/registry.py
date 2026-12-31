"""Extensible registry mapping URLs to platform adapters."""

from __future__ import annotations

from app.config.settings import Settings
from app.platforms.base import BasePlatformAdapter
from app.platforms.direct_media import DirectMediaAdapter
from app.platforms.facebook import FacebookAdapter
from app.platforms.generic import GenericMediaAdapter
from app.platforms.instagram import InstagramAdapter
from app.platforms.social_detectors import (
    DailymotionAdapter,
    RedditAdapter,
    TwitchAdapter,
    VimeoAdapter,
    XTwitterAdapter,
)
from app.platforms.tiktok import TikTokAdapter
from app.platforms.youtube import YouTubeAdapter


class PlatformRegistry:
    """Maintains an ordered collection of platform adapters."""

    def __init__(self, fallback: BasePlatformAdapter | None = None) -> None:
        self._adapters: list[BasePlatformAdapter] = []
        self._by_name: dict[str, BasePlatformAdapter] = {}
        self._fallback = fallback
        if fallback is not None:
            self._by_name[fallback.name] = fallback

    def register(self, adapter: BasePlatformAdapter) -> None:
        """Register a platform adapter."""
        self._adapters.append(adapter)
        self._by_name[adapter.name] = adapter

    def detect(self, url: str) -> BasePlatformAdapter:
        """Return the first matching adapter for the given URL."""
        for adapter in self._adapters:
            if adapter.matches_url(url):
                return adapter
        if self._fallback is not None:
            return self._fallback
        raise LookupError(f"No platform adapter registered for URL: {url}")

    def get_by_name(self, name: str) -> BasePlatformAdapter | None:
        """Look up an adapter by its canonical platform name."""
        return self._by_name.get(name)

    def list_platforms(self) -> list[dict[str, object]]:
        """Return summary metadata for all registered adapters."""
        items = self._adapters + ([self._fallback] if self._fallback else [])
        return [
            {
                "name": a.name,
                "display_name": a.display_name,
                "domains": list(a.domains),
                "download_supported": a.is_download_supported,
            }
            for a in items
        ]

    async def cleanup_all(self) -> None:
        """Release resources held by all registered adapters."""
        seen: set[int] = set()
        for adapter in [*self._adapters, *([self._fallback] if self._fallback else [])]:
            if id(adapter) in seen:
                continue
            seen.add(id(adapter))
            await adapter.cleanup()


def build_default_registry(settings: Settings) -> PlatformRegistry:
    """Create the default registry configured from application settings."""
    fallback = GenericMediaAdapter(
        allowed_domains=settings.allowed_domains,
        http_timeout=settings.http_timeout,
        max_redirects=settings.http_max_redirects,
    )
    registry = PlatformRegistry(fallback=fallback)

    # Known social platforms first (domain-specific matching)
    registry.register(YouTubeAdapter(api_key=settings.youtube_api_key, http_timeout=settings.http_timeout))
    registry.register(InstagramAdapter())
    registry.register(TikTokAdapter())
    registry.register(FacebookAdapter())
    registry.register(XTwitterAdapter())
    registry.register(VimeoAdapter())
    registry.register(RedditAdapter())
    registry.register(DailymotionAdapter())
    registry.register(TwitchAdapter())

    # Direct video URLs (.mp4, .mov, .mkv, .webm, .avi)
    registry.register(
        DirectMediaAdapter(
            allowed_domains=settings.allowed_domains,
            http_timeout=settings.http_timeout,
            max_redirects=settings.http_max_redirects,
        )
    )
    return registry
