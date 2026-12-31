"""Unit tests for ConverterService smart processing decisions and ffprobe parsing."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from app.services.converter_service import (
    ConverterError,
    ConverterService,
    VideoProbeInfo,
    parse_ffmpeg_stderr,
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


def test_parse_ffmpeg_stderr_extracts_metadata() -> None:
    sample = (
        "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'sample.mp4':\n"
        "  Duration: 00:01:02.50, start: 0.000000, bitrate: 137 kb/s\n"
        "    Stream #0:0(und): Video: h264 (High) (avc1 / 0x31637661), "
        "yuv420p, 320x240 [SAR 1:1 DAR 4:3], 54 kb/s, 15 fps\n"
        "    Stream #0:1(und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, mono\n"
    )
    info = parse_ffmpeg_stderr(sample, fallback_size=12345)
    assert info.is_mp4_container is True
    assert info.is_stream_compatible is True
    assert info.duration == 62.5
    assert info.width == 320
    assert info.height == 240
    assert info.bit_rate == 137_000
    assert info.file_size == 12345


async def test_real_ffmpeg_smart_process_and_thumbnail(tmp_path: Path) -> None:
    from app.standalone import _detect_ffmpeg_binary

    ffmpeg_bin = _detect_ffmpeg_binary("ffmpeg")
    svc = ConverterService(ffmpeg_path=ffmpeg_bin, ffprobe_path="nonexistent_ffprobe_test")
    ffmpeg_ok, _ = svc.is_available()
    if not ffmpeg_ok:
        pytest.skip("FFmpeg binary not installed on this host")

    src = tmp_path / "real_test.mp4"
    await svc._run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=320x240:rate=15",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(src),
        ]
    )
    result = await svc.smart_process(src, tmp_path / "out")
    assert result.action == "passthrough"
    assert result.probe.width == 320
    assert result.probe.height == 240
    assert result.thumbnail_path is not None and result.thumbnail_path.exists()

    # Also test real transcoding from AVI (mpeg4) -> MP4 (h264/aac) with live progress callback
    avi_src = tmp_path / "legacy.avi"
    await svc._run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=1:size=320x240:rate=15",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "mpeg4",
            "-c:a",
            "mp3",
            "-shortest",
            str(avi_src),
        ]
    )
    progress_events: list[int] = []

    async def _on_prog(pct: int, _msg: str) -> None:
        progress_events.append(pct)

    transcoded = await svc.smart_process(avi_src, tmp_path / "out_avi", progress_callback=_on_prog)
    assert transcoded.action == "transcode"
    assert transcoded.probe.is_mp4_container is True
    assert transcoded.probe.is_stream_compatible is True
    assert transcoded.output_path.exists()
    assert transcoded.thumbnail_path is not None and transcoded.thumbnail_path.exists()
    assert progress_events and progress_events[-1] == 100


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
