"""Media orchestration service combining platform download and smart FFmpeg processing."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.platforms.base import BasePlatformAdapter, MediaMetadata, ProgressCallback
from app.services.converter_service import ConversionResult, ConverterService
from app.services.platform_service import PlatformService


@dataclass(slots=True)
class PreparedMedia:
    """Final MP4 media ready for Telegram delivery."""

    file_path: Path
    thumbnail_path: Path | None
    metadata: MediaMetadata
    duration: float | None
    width: int | None
    height: int | None
    file_size: int
    processing_action: str


class MediaService:
    """Downloads permitted media via adapters and prepares compatible MP4 files."""

    def __init__(
        self,
        platform_service: PlatformService,
        converter_service: ConverterService,
        max_file_size: int,
    ) -> None:
        self.platform_service = platform_service
        self.converter_service = converter_service
        self.max_file_size = max_file_size

    async def download(
        self,
        url: str,
        job_dir: Path,
        progress_callback: ProgressCallback | None = None,
    ) -> tuple[BasePlatformAdapter, Path, MediaMetadata]:
        """Validate URL with adapter and stream permitted media into job_dir."""
        adapter = self.platform_service.detect_adapter(url)
        await adapter.validate_url(url)
        result = await adapter.get_media(
            url=url,
            destination_dir=job_dir,
            max_file_size=self.max_file_size,
            progress_callback=progress_callback,
        )
        return adapter, result.file_path, result.metadata

    async def prepare_mp4(
        self,
        source_path: Path,
        metadata: MediaMetadata,
        job_dir: Path,
        progress_callback: ProgressCallback | None = None,
    ) -> PreparedMedia:
        """Run smart FFmpeg processing to ensure Telegram-ready MP4 output."""
        converted: ConversionResult = await self.converter_service.smart_process(
            input_path=source_path,
            output_dir=job_dir,
            progress_callback=progress_callback,
        )
        out_size = converted.output_path.stat().st_size
        return PreparedMedia(
            file_path=converted.output_path,
            thumbnail_path=converted.thumbnail_path,
            metadata=metadata,
            duration=converted.probe.duration,
            width=converted.probe.width,
            height=converted.probe.height,
            file_size=out_size,
            processing_action=converted.action,
        )
