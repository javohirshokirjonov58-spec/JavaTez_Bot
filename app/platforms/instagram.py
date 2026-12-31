"""Instagram platform detector adapter."""

from __future__ import annotations

from typing import ClassVar

from app.platforms._detector_only import _DetectorOnlyAdapter


class InstagramAdapter(_DetectorOnlyAdapter):
    name: ClassVar[str] = "instagram"
    display_name: ClassVar[str] = "Instagram"
    domains: ClassVar[tuple[str, ...]] = ("instagram.com", "instagr.am")
