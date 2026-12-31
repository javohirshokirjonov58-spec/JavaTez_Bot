"""Integration tests for DirectMediaAdapter using mocked httpx transport."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from app.platforms.base import PlatformError
from app.platforms.direct_media import DirectMediaAdapter
from tests.conftest import make_mp4_bytes


async def test_direct_media_downloads_valid_mp4(tmp_path: Path) -> None:
    payload = make_mp4_bytes(512)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(
                200,
                headers={"content-type": "video/mp4", "content-length": str(len(payload))},
            )
        return httpx.Response(
            200,
            headers={"content-type": "video/mp4", "content-length": str(len(payload))},
            content=payload,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = DirectMediaAdapter(http_client=client, resolve_dns=False)
        meta = await adapter.get_metadata("https://93.184.216.34/clip.mp4")
        assert meta.file_size == len(payload)
        assert meta.filename == "clip.mp4"

        result = await adapter.get_media("https://93.184.216.34/clip.mp4", tmp_path, max_file_size=10_000)
        assert result.container == "mp4"
        assert result.bytes_downloaded == len(payload)
        assert result.file_path.exists()


async def test_direct_media_blocks_redirect_to_private_ip(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret.mp4"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = DirectMediaAdapter(http_client=client, resolve_dns=False)
        with pytest.raises(PlatformError) as exc:
            await adapter.get_media("https://93.184.216.34/start.mp4", tmp_path, max_file_size=10_000)
        assert exc.value.error_code == "BLOCKED_URL"


async def test_direct_media_rejects_oversized_stream(tmp_path: Path) -> None:
    payload = make_mp4_bytes(4096)

    def handler(request: httpx.Request) -> httpx.Response:
        # Deliberately omit Content-Length to test streaming cap enforcement
        return httpx.Response(200, headers={"content-type": "video/mp4"}, content=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = DirectMediaAdapter(http_client=client, resolve_dns=False)
        with pytest.raises(PlatformError) as exc:
            await adapter.get_media("https://93.184.216.34/big.mp4", tmp_path, max_file_size=500)
        assert exc.value.error_code == "FILE_TOO_LARGE"
    assert not list(tmp_path.glob("*.part"))


async def test_direct_media_rejects_spoofed_html(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "video/mp4"}, content=b"<html>fake</html>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = DirectMediaAdapter(http_client=client, resolve_dns=False)
        with pytest.raises(PlatformError) as exc:
            await adapter.get_media("https://93.184.216.34/fake.mp4", tmp_path, max_file_size=10_000)
        assert exc.value.error_code == "INVALID_MEDIA"


async def test_direct_media_respects_forbidden_403(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, content=b"Forbidden")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = DirectMediaAdapter(http_client=client, resolve_dns=False)
        with pytest.raises(PlatformError) as exc:
            await adapter.get_media("https://93.184.216.34/private.mp4", tmp_path, max_file_size=10_000)
        assert exc.value.error_code == "DOWNLOAD_FAILED"
