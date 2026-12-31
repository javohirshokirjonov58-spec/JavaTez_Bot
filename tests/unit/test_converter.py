"""Unit tests for ConverterService smart processing decisions and ffprobe parsing."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from app.services.converter_service import (
    ConverterError,
    ConverterService,
    VideoProbeInfo,
    parse_ffprobe_output,
)


def test_parse_ffprobe_output_compatible_mp4() -> None:
    raw = {
        "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "12.5", "size": "1048576"},
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p", "width": 1280, "height": 720},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
    }
    info = parse_ffprobe_output(raw)
    assert info.is_mp4_container is True
    assert info.is_stream_compatible is True
    assert info.needs_transcoding is False
    assert info.width == 1280
    assert info.height == 720
    assert info.duration == 12.5


def test_parse_ffprobe_output_webm_needs_transcode() -> None:
    raw = {
        "format": {"format_name": "matroska,webm", "duration": "5.0", "size": "500000"},
        "streams": [
            {"codec_type": "video", "codec_name": "vp9", "pix_fmt": "yuv420p", "width": 640, "height": 480},
            {"codec_type": "audio", "codec_name": "opus"},
        ],
    }
    info = parse_ffprobe_output(raw)
    assert info.is_mp4_container is False
    assert info.needs_transcoding is True


async def test_smart_process_passthrough_skips_ffmpeg(tmp_path: Path) -> None:
    src = tmp_path / "ready.mp4"
    src.write_bytes(b"\x00" * 1024)
    svc = ConverterService(max_duration=60, max_file_size=1024 * 1024)
    probe_info = VideoProbeInfo(
        format_name="mov,mp4,m4a,3gp",
        duration=10.0,
        file_size=1024,
        bit_rate=800,
        video_codec="h264",
        audio_codec="aac",
        pix_fmt="yuv420p",
        width=640,
        height=360,
        has_video=True,
        has_audio=True,
    )
    svc.probe = AsyncMock(return_value=probe_info)  # type: ignore[method-assign]
    svc._run_ffmpeg = AsyncMock()  # type: ignore[method-assign]
    svc.generate_thumbnail = AsyncMock(return_value=None)  # type: ignore[method-assign]

    res = await svc.smart_process(src, tmp_path / "out")
    assert res.action == "passthrough"
    assert res.output_path == src
    svc._run_ffmpeg.assert_not_called()


async def test_smart_process_remux_for_mkv_h264_aac(tmp_path: Path) -> None:
    src = tmp_path / "clip.mkv"
    src.write_bytes(b"\x00" * 2048)
    out_dir = tmp_path / "out"
    svc = ConverterService(max_duration=60, max_file_size=1024 * 1024)
    mkv_probe = VideoProbeInfo(
        format_name="matroska,webm",
        duration=10.0,
        file_size=2048,
        bit_rate=1600,
        video_codec="h264",
        audio_codec="aac",
        pix_fmt="yuv420p",
        width=640,
        height=360,
        has_video=True,
        has_audio=True,
    )

    async def fake_ffmpeg(args, **kwargs):  # type: ignore[no-untyped-def]
        assert "-c" in args and "copy" in args
        Path(args[-1]).write_bytes(b"\x00" * 2048)

    svc.probe = AsyncMock(return_value=mkv_probe)  # type: ignore[method-assign]
    svc._run_ffmpeg = AsyncMock(side_effect=fake_ffmpeg)  # type: ignore[method-assign]
    svc.generate_thumbnail = AsyncMock(return_value=None)  # type: ignore[method-assign]

    res = await svc.smart_process(src, out_dir)
    assert res.action == "remux"


async def test_smart_process_rejects_excess_duration(tmp_path: Path) -> None:
    src = tmp_path / "long.mp4"
    src.write_bytes(b"\x00" * 512)
    svc = ConverterService(max_duration=60)
    svc.probe = AsyncMock(  # type: ignore[method-assign]
        return_value=VideoProbeInfo(
            format_name="mp4",
            duration=600.0,
            file_size=512,
            bit_rate=100,
            video_codec="h264",
            audio_codec="aac",
            pix_fmt="yuv420p",
            width=640,
            height=360,
            has_video=True,
            has_audio=True,
        )
    )
    with pytest.raises(ConverterError) as exc:
        await svc.smart_process(src, tmp_path / "out")
    assert exc.value.error_code == "DURATION_EXCEEDED"
