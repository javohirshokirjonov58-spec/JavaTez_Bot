"""Facebook platform detector adapter."""

from __future__ import annotations

from typing import ClassVar

from app.platforms._detector_only import _DetectorOnlyAdapter


class FacebookAdapter(_DetectorOnlyAdapter):
    name: ClassVar[str] = "facebook"
    display_name: ClassVar[str] = "Facebook"
    domains: ClassVar[tuple[str, ...]] = ("facebook.com", "fb.watch", "fb.com")
