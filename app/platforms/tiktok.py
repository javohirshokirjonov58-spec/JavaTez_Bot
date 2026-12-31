"""TikTok platform detector adapter."""

from __future__ import annotations

from typing import ClassVar

from app.platforms._detector_only import _DetectorOnlyAdapter


class TikTokAdapter(_DetectorOnlyAdapter):
    name: ClassVar[str] = "tiktok"
    display_name: ClassVar[str] = "TikTok"
    domains: ClassVar[tuple[str, ...]] = ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com")
