"""Additional social platform detector adapters (X/Twitter, Vimeo, Reddit, Dailymotion, Twitch)."""

from __future__ import annotations

from typing import ClassVar

from app.platforms._detector_only import _DetectorOnlyAdapter


class XTwitterAdapter(_DetectorOnlyAdapter):
    name: ClassVar[str] = "x_twitter"
    display_name: ClassVar[str] = "X / Twitter"
    domains: ClassVar[tuple[str, ...]] = ("x.com", "twitter.com", "t.co")


class VimeoAdapter(_DetectorOnlyAdapter):
    name: ClassVar[str] = "vimeo"
    display_name: ClassVar[str] = "Vimeo"
    domains: ClassVar[tuple[str, ...]] = ("vimeo.com", "player.vimeo.com")


class RedditAdapter(_DetectorOnlyAdapter):
    name: ClassVar[str] = "reddit"
    display_name: ClassVar[str] = "Reddit"
    domains: ClassVar[tuple[str, ...]] = ("reddit.com", "redd.it", "v.redd.it")


class DailymotionAdapter(_DetectorOnlyAdapter):
    name: ClassVar[str] = "dailymotion"
    display_name: ClassVar[str] = "Dailymotion"
    domains: ClassVar[tuple[str, ...]] = ("dailymotion.com", "dai.ly")


class TwitchAdapter(_DetectorOnlyAdapter):
    name: ClassVar[str] = "twitch"
    display_name: ClassVar[str] = "Twitch"
    domains: ClassVar[tuple[str, ...]] = ("twitch.tv", "clips.twitch.tv")
