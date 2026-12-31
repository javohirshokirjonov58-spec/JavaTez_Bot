"""Unit tests for platform detection and adapter registry."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.config.settings import Settings
from app.platforms.base import PlatformUnsupportedError
from app.platforms.registry import build_default_registry
from app.platforms.youtube import extract_youtube_video_id


@pytest.mark.parametrize(
    "url,expected_name,expected_supported",
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube", False),
        ("https://youtu.be/dQw4w9WgXcQ", "youtube", False),
        ("https://www.instagram.com/reel/ABC123/", "instagram", False),
        ("https://vm.tiktok.com/ZM123456/", "tiktok", False),
        ("https://fb.watch/abc123/", "facebook", False),
        ("https://x.com/user/status/12345", "x_twitter", False),
        ("https://vimeo.com/123456789", "vimeo", False),
        ("https://www.reddit.com/r/videos/comments/abc/test/", "reddit", False),
        ("https://www.dailymotion.com/video/x8abcde", "dailymotion", False),
        ("https://clips.twitch.tv/TestClip", "twitch", False),
        ("https://cdn.example.com/media/sample.mp4", "direct_media", True),
        ("https://cdn.example.com/media/sample.webm", "direct_media", True),
        ("https://cdn.example.com/stream/video", "generic", True),
    ],
)
def test_registry_platform_detection(
    test_settings: Settings,
    url: str,
    expected_name: str,
    expected_supported: bool,
) -> None:
    registry = build_default_registry(test_settings)
    adapter = registry.detect(url)
    assert adapter.name == expected_name
    assert adapter.is_download_supported is expected_supported


def test_youtube_video_id_extraction() -> None:
    assert extract_youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_youtube_video_id("https://youtu.be/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_youtube_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_youtube_video_id("https://www.youtube.com/invalid") is None


async def test_unsupported_adapter_raises_honestly(test_settings: Settings, tmp_path: Path) -> None:
    registry = build_default_registry(test_settings)
    for platform in ("youtube", "instagram", "tiktok", "facebook", "x_twitter"):
        adapter = registry.get_by_name(platform)
        assert adapter is not None
        with pytest.raises(PlatformUnsupportedError):
            await adapter.get_media("https://example.com/x", tmp_path, 1024 * 1024)
