"""Async FFmpeg / FFprobe smart video processing service.

Never uses shell=True. All invocations pass argument lists directly with
timeouts, process termination on cancel/timeout, and real progress reporting.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ProgressFn = Callable[[int, str], Awaitable[None]]

COMPATIBLE_CONTAINERS = frozenset({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"})
COMPATIBLE_VIDEO_CODECS = frozenset({"h264"})
COMPATIBLE_AUDIO_CODECS = frozenset({"aac"})
COMPATIBLE_PIX_FMTS = frozenset({"yuv420p", "yuvj420p"})


class ConverterError(Exception):
    """Raised when probing, converting, or validating media with FFmpeg fails."""

    def __init__(self, message: str, error_code: str = "CONVERSION_FAILED") -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(slots=True)
class VideoProbeInfo:
    """Structured metadata returned by ffprobe."""

    format_name: str
    duration: float | None
    file_size: int
    bit_rate: int | None
    video_codec: str | None
    audio_codec: str | None
    pix_fmt: str | None
    width: int | None
    height: int | None
    has_video: bool
    has_audio: bool

    @property
    def is_mp4_container(self) -> bool:
        parts = {p.strip().lower() for p in self.format_name.split(",")}
        return bool(parts & COMPATIBLE_CONTAINERS)

    @property
    def is_stream_compatible(self) -> bool:
        """True if video/audio codecs are already Telegram-ready H.264/AAC."""
        if not self.has_video:
            return False
        video_ok = (self.video_codec or "").lower() in COMPATIBLE_VIDEO_CODECS
        pix_ok = (self.pix_fmt or "yuv420p").lower() in COMPATIBLE_PIX_FMTS
        audio_ok = (not self.has_audio) or (self.audio_codec or "").lower() in COMPATIBLE_AUDIO_CODECS
        return video_ok and pix_ok and audio_ok

    @property
    def needs_transcoding(self) -> bool:
        """True only when re-encoding is actually required."""
        return not self.is_stream_compatible


@dataclass(slots=True)
class ConversionResult:
    """Result of Smart Processing."""

    output_path: Path
    probe: VideoProbeInfo
    action: str  # "passthrough" | "remux" | "transcode" | "compress"
    thumbnail_path: Path | None = None


def parse_ffprobe_output(raw_json: dict[str, Any], fallback_size: int = 0) -> VideoProbeInfo:
    """Parse raw ffprobe JSON into VideoProbeInfo."""
    fmt = raw_json.get("format") or {}
    streams = raw_json.get("streams") or []

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration_raw = fmt.get("duration") or (video_stream or {}).get("duration")
    duration: float | None = None
    if duration_raw is not None:
        try:
            duration = float(duration_raw)
        except (TypeError, ValueError):
            duration = None

    size_raw = fmt.get("size")
    file_size = int(size_raw) if size_raw and str(size_raw).isdigit() else fallback_size

    bit_rate_raw = fmt.get("bit_rate")
    bit_rate = int(bit_rate_raw) if bit_rate_raw and str(bit_rate_raw).isdigit() else None

    return VideoProbeInfo(
        format_name=str(fmt.get("format_name", "")),
        duration=duration,
        file_size=file_size,
        bit_rate=bit_rate,
        video_codec=(video_stream or {}).get("codec_name"),
        audio_codec=(audio_stream or {}).get("codec_name"),
        pix_fmt=(video_stream or {}).get("pix_fmt"),
        width=int(video_stream["width"]) if video_stream and video_stream.get("width") else None,
        height=int(video_stream["height"]) if video_stream and video_stream.get("height") else None,
        has_video=video_stream is not None,
        has_audio=audio_stream is not None,
    )


_FFMPEG_FORMAT_RE = re.compile(r"Input\s+#0,\s*([^,\n]+(?:,[^,\n]+)*?),\s*from\b")
_FFMPEG_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_FFMPEG_BITRATE_RE = re.compile(r"bitrate:\s*(\d+)\s*kb/s")
_FFMPEG_VIDEO_RE = re.compile(r"Stream\s+#\d+:\d+.*?Video:\s*([a-zA-Z0-9_]+)(.*)")
_FFMPEG_AUDIO_RE = re.compile(r"Stream\s+#\d+:\d+.*?Audio:\s*([a-zA-Z0-9_]+)")
_FFMPEG_SIZE_RE = re.compile(r"\b(\d{2,5})x(\d{2,5})\b")
_FFMPEG_PIX_FMT_RE = re.compile(r",\s*(yuv[a-z0-9]+|rgb[a-z0-9]+|nv12|gray[a-z0-9]*)\b")


def parse_ffmpeg_stderr(stderr_text: str, fallback_size: int = 0) -> VideoProbeInfo:
    """Parse media metadata from `ffmpeg -i <file>` stderr when ffprobe is unavailable."""
    fmt_match = _FFMPEG_FORMAT_RE.search(stderr_text)
    format_name = fmt_match.group(1).strip() if fmt_match else ""

    duration: float | None = None
    dur_match = _FFMPEG_DURATION_RE.search(stderr_text)
    if dur_match:
        h, m, s = int(dur_match.group(1)), int(dur_match.group(2)), float(dur_match.group(3))
        duration = round(h * 3600 + m * 60 + s, 3)

    br_match = _FFMPEG_BITRATE_RE.search(stderr_text)
    bit_rate = int(br_match.group(1)) * 1000 if br_match else None

    video_match = _FFMPEG_VIDEO_RE.search(stderr_text)
    audio_match = _FFMPEG_AUDIO_RE.search(stderr_text)

    video_codec: str | None = None
    pix_fmt: str | None = None
    width: int | None = None
    height: int | None = None
    if video_match:
        video_codec = video_match.group(1).lower()
        rest = video_match.group(2)
        size_match = _FFMPEG_SIZE_RE.search(rest)
        if size_match:
            width = int(size_match.group(1))
            height = int(size_match.group(2))
        pix_match = _FFMPEG_PIX_FMT_RE.search(rest)
        if pix_match:
            pix_fmt = pix_match.group(1).lower()

    audio_codec = audio_match.group(1).lower() if audio_match else None

    return VideoProbeInfo(
        format_name=format_name,
        duration=duration,
        file_size=fallback_size,
        bit_rate=bit_rate,
        video_codec=video_codec,
        audio_codec=audio_codec,
        pix_fmt=pix_fmt,
        width=width,
        height=height,
        has_video=video_match is not None,
        has_audio=audio_match is not None,
    )


class ConverterService:
    """Async wrapper around FFmpeg and FFprobe with smart remux/transcode logic."""

    def __init__(
        self,
        ffmpeg_path: str = "ffmpeg",
        ffprobe_path: str = "ffprobe",
        preset: str = "veryfast",
        crf: int = 23,
        max_duration: int = 1800,
        max_file_size: int = 50 * 1024 * 1024,
        allow_auto_compression: bool = False,
        command_timeout: float = 300.0,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path
        self.preset = preset
        self.crf = crf
        self.max_duration = max_duration
        self.max_file_size = max_file_size
        self.allow_auto_compression = allow_auto_compression
        self.command_timeout = command_timeout

    def is_available(self) -> tuple[bool, bool]:
        """Return (ffmpeg_available, ffprobe_available)."""
        return (
            shutil.which(self.ffmpeg_path) is not None or Path(self.ffmpeg_path).is_file(),
            shutil.which(self.ffprobe_path) is not None or Path(self.ffprobe_path).is_file(),
        )

    async def probe(self, input_path: Path) -> VideoProbeInfo:
        """Inspect video container, codecs, resolution, and duration via ffprobe (or ffmpeg fallback)."""
        exists = await asyncio.to_thread(input_path.exists)
        if not exists:
            raise ConverterError(f"Input file missing: {input_path}", "INVALID_MEDIA")

        ffmpeg_ok, ffprobe_ok = self.is_available()
        if not ffprobe_ok:
            if ffmpeg_ok:
                return await self._probe_via_ffmpeg(input_path)
            raise ConverterError(
                f"ffprobe binary not found at '{self.ffprobe_path}' (ffmpeg={ffmpeg_ok})",
                "FFMPEG_MISSING",
            )

        args = [
            self.ffprobe_path,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(input_path),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30.0)
        except TimeoutError as exc:
            await self._terminate_process(proc)  # type: ignore[possibly-undefined]
            raise ConverterError("ffprobe timed out", "TIMEOUT") from exc
        except FileNotFoundError as exc:
            raise ConverterError("ffprobe binary not found", "FFMPEG_MISSING") from exc

        if proc.returncode != 0:
            logger.warning(
                "ffprobe failed (rc=%s): %s", proc.returncode, stderr.decode(errors="ignore")[:300]
            )
            raise ConverterError("Unable to read media metadata", "INVALID_MEDIA")

        try:
            data = json.loads(stdout.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise ConverterError("Malformed ffprobe output", "INVALID_MEDIA") from exc

        file_size = (await asyncio.to_thread(input_path.stat)).st_size
        info = parse_ffprobe_output(data, fallback_size=file_size)
        if not info.has_video:
            raise ConverterError("File does not contain a video stream", "INVALID_MEDIA")
        return info

    async def _probe_via_ffmpeg(self, input_path: Path) -> VideoProbeInfo:
        """Fallback probe using `ffmpeg -hide_banner -i <file>` stderr output."""
        args = [self.ffmpeg_path, "-hide_banner", "-nostdin", "-i", str(input_path)]
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=30.0)
        except TimeoutError as exc:
            await self._terminate_process(proc)
            raise ConverterError("ffmpeg probe timed out", "TIMEOUT") from exc
        except FileNotFoundError as exc:
            raise ConverterError("ffmpeg binary not found", "FFMPEG_MISSING") from exc

        text = stderr.decode("utf-8", errors="replace")
        file_size = (await asyncio.to_thread(input_path.stat)).st_size
        info = parse_ffmpeg_stderr(text, fallback_size=file_size)
        if not info.has_video:
            logger.warning("ffmpeg probe found no video stream: %s", text[:300])
            raise ConverterError("File does not contain a video stream", "INVALID_MEDIA")
        return info

    async def _terminate_process(self, proc: asyncio.subprocess.Process | None) -> None:
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=5.0)
        except (TimeoutError, ProcessLookupError):
            try:
                proc.kill()
                await proc.wait()
            except ProcessLookupError:
                pass

    async def _run_ffmpeg(
        self,
        args: list[str],
        duration: float | None = None,
        progress_callback: ProgressFn | None = None,
        timeout: float | None = None,
    ) -> None:
        ffmpeg_ok, _ = self.is_available()
        if not ffmpeg_ok:
            raise ConverterError(
                f"ffmpeg binary not found at '{self.ffmpeg_path}'",
                "FFMPEG_MISSING",
            )

        cmd = [
            self.ffmpeg_path,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-progress",
            "pipe:1",
            *args,
        ]
        proc: asyncio.subprocess.Process | None = None
        last_pct = -1
        effective_timeout = timeout or self.command_timeout

        async def _read_progress() -> None:
            nonlocal last_pct
            assert proc is not None and proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="ignore").strip()
                if text.startswith("out_time_us=") and duration and duration > 0 and progress_callback:
                    raw = text.split("=", 1)[1]
                    if raw.isdigit():
                        current_sec = int(raw) / 1_000_000
                        pct = min(99, max(0, int((current_sec / duration) * 100)))
                        if pct >= last_pct + 5:
                            last_pct = pct
                            await progress_callback(pct, "MP4 formatiga konvertatsiya qilinmoqda...")

        async def _read_stderr() -> bytes:
            assert proc is not None and proc.stderr is not None
            return await proc.stderr.read()

        stderr = b""
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            progress_task = asyncio.create_task(_read_progress())
            stderr_task = asyncio.create_task(_read_stderr())
            try:
                _, stderr, _ = await asyncio.wait_for(
                    asyncio.gather(progress_task, stderr_task, proc.wait()),
                    timeout=effective_timeout,
                )
            except BaseException:
                progress_task.cancel()
                stderr_task.cancel()
                await asyncio.gather(progress_task, stderr_task, return_exceptions=True)
                raise
        except TimeoutError as exc:
            await self._terminate_process(proc)
            raise ConverterError("FFmpeg processing timed out", "TIMEOUT") from exc
        except asyncio.CancelledError:
            await self._terminate_process(proc)
            raise
        except FileNotFoundError as exc:
            raise ConverterError("ffmpeg binary not found", "FFMPEG_MISSING") from exc

        if proc.returncode != 0:
            err_msg = stderr.decode("utf-8", errors="ignore").strip()[:500]
            logger.error("FFmpeg failed (rc=%s): %s", proc.returncode, err_msg)
            raise ConverterError(f"FFmpeg conversion failed: {err_msg}", "CONVERSION_FAILED")

    async def generate_thumbnail(
        self,
        video_path: Path,
        output_path: Path,
        duration: float | None = None,
    ) -> Path | None:
        """Extract a compact JPEG thumbnail (max 320px wide) for Telegram preview."""
        seek_sec = 0.0
        if duration and duration > 2.0:
            seek_sec = min(10.0, duration * 0.1)

        args = [
            "-ss",
            f"{seek_sec:.2f}",
            "-i",
            str(video_path),
            "-vframes",
            "1",
            "-vf",
            "scale='min(320,iw)':-2",
            "-q:v",
            "5",
            str(output_path),
        ]
        try:
            await self._run_ffmpeg(args, timeout=30.0)
            stat_ok = await asyncio.to_thread(lambda: output_path.exists() and output_path.stat().st_size > 0)
            if stat_ok:
                return output_path
        except ConverterError as exc:
            logger.warning("Thumbnail generation skipped: %s", exc)
        return None

    async def smart_process(
        self,
        input_path: Path,
        output_dir: Path,
        progress_callback: ProgressFn | None = None,
    ) -> ConversionResult:
        """Smart Processing pipeline:

        1. Probe input file metadata & codecs.
        2. Enforce duration limit.
        3. Skip re-encoding if already MP4 + H.264 + AAC + yuv420p.
        4. Remux losslessly (-c copy) if codecs match but container is MKV/MOV/WEBM/AVI.
        5. Otherwise transcode to MP4 (H.264/AAC) preserving aspect ratio.
        6. Optionally compress ONLY if allow_auto_compression=True and file exceeds max_file_size.
        7. Re-probe output & generate thumbnail.
        """
        await asyncio.to_thread(output_dir.mkdir, parents=True, exist_ok=True)
        probe_info = await self.probe(input_path)

        if probe_info.duration is not None and probe_info.duration > self.max_duration:
            raise ConverterError(
                f"Duration {probe_info.duration:.1f}s exceeds limit {self.max_duration}s",
                "DURATION_EXCEEDED",
            )

        stem = input_path.stem
        output_path = output_dir / f"{stem}_javatez.mp4"
        thumb_path = output_dir / f"{stem}_thumb.jpg"

        if probe_info.is_mp4_container and probe_info.is_stream_compatible:
            action = "passthrough"
            target_path = input_path
            if progress_callback:
                await progress_callback(100, "MP4 allaqachon mos formatda — qayta kodlash shart emas.")
        elif not probe_info.needs_transcoding:
            action = "remux"
            if progress_callback:
                await progress_callback(10, "Video sifatini yo'qotmasdan MP4 konteyneriga o'tkazilmoqda...")
            args = [
                "-i",
                str(input_path),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(output_path),
            ]
            await self._run_ffmpeg(args, duration=probe_info.duration, progress_callback=progress_callback)
            target_path = output_path
        else:
            action = "transcode"
            if progress_callback:
                await progress_callback(5, "MP4 (H.264/AAC) formatiga o'tkazilmoqda...")
            args = [
                "-i",
                str(input_path),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-c:v",
                "libx264",
                "-preset",
                self.preset,
                "-crf",
                str(self.crf),
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                str(output_path),
            ]
            await self._run_ffmpeg(args, duration=probe_info.duration, progress_callback=progress_callback)
            target_path = output_path

        out_size = target_path.stat().st_size
        if out_size > self.max_file_size:
            if not self.allow_auto_compression or not probe_info.duration or probe_info.duration <= 0:
                raise ConverterError(
                    f"Output size {out_size} exceeds Telegram limit {self.max_file_size}",
                    "FILE_TOO_LARGE",
                )
            # Explicit opt-in compression to fit Telegram limit
            action = "compress"
            compressed_path = output_dir / f"{stem}_javatez_compressed.mp4"
            target_total_bps = int((self.max_file_size * 0.92 * 8) / probe_info.duration)
            audio_bps = 96_000 if probe_info.has_audio else 0
            video_bps = max(200_000, target_total_bps - audio_bps)
            args = [
                "-i",
                str(target_path),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-c:v",
                "libx264",
                "-preset",
                self.preset,
                "-b:v",
                str(video_bps),
                "-maxrate",
                str(int(video_bps * 1.2)),
                "-bufsize",
                str(int(video_bps * 2)),
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-movflags",
                "+faststart",
                str(compressed_path),
            ]
            await self._run_ffmpeg(args, duration=probe_info.duration, progress_callback=progress_callback)
            target_path = compressed_path
            if target_path.stat().st_size > self.max_file_size:
                raise ConverterError(
                    "Compressed file still exceeds maximum allowed size",
                    "FILE_TOO_LARGE",
                )

        final_probe = probe_info if action == "passthrough" else await self.probe(target_path)
        thumbnail = await self.generate_thumbnail(target_path, thumb_path, duration=final_probe.duration)
        if progress_callback:
            await progress_callback(100, "Video yuborishga tayyor.")
        return ConversionResult(
            output_path=target_path,
            probe=final_probe,
            action=action,
            thumbnail_path=thumbnail,
        )
