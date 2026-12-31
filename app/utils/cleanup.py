"""Safe temporary file and job directory cleanup utilities."""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

logger = logging.getLogger(__name__)


def safe_resolve_within(base_dir: Path, target: Path) -> Path:
    """Resolve target and ensure it remains strictly inside base_dir."""
    base_resolved = base_dir.resolve()
    target_resolved = target.resolve()
    if target_resolved == base_resolved:
        raise ValueError("Refusing to operate directly on storage root directory")
    if base_resolved not in target_resolved.parents:
        raise ValueError(f"Path traversal detected: {target} escapes {base_dir}")
    return target_resolved


def remove_path_safely(base_dir: Path, target: Path) -> bool:
    """Delete a file or directory safely within base_dir. Returns True if removed."""
    try:
        resolved = safe_resolve_within(base_dir, target)
    except ValueError as exc:
        logger.warning("Skipped unsafe cleanup path: %s", exc)
        return False

    if not resolved.exists() and not resolved.is_symlink():
        return False

    try:
        if resolved.is_dir() and not resolved.is_symlink():
            shutil.rmtree(resolved, ignore_errors=False)
        else:
            resolved.unlink(missing_ok=True)
        return True
    except OSError as exc:
        logger.warning("Failed to remove temporary path %s: %s", resolved, exc)
        return False


def create_job_dir(base_dir: Path, job_id: str) -> Path:
    """Create an isolated temporary working directory for a single job."""
    safe_id = "".join(ch for ch in job_id if ch.isalnum() or ch in ("-", "_"))
    if not safe_id:
        raise ValueError("Invalid job_id for workspace creation")
    base_dir.mkdir(parents=True, exist_ok=True)
    job_dir = safe_resolve_within(base_dir, base_dir / safe_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    return job_dir


def cleanup_expired_files(base_dir: Path, ttl_seconds: int) -> int:
    """Remove files and empty job directories older than ttl_seconds inside base_dir."""
    if not base_dir.exists():
        return 0

    now = time.time()
    removed_count = 0

    for entry in list(base_dir.iterdir()):
        if entry.name == ".gitkeep":
            continue
        try:
            stat = entry.lstat()
        except OSError:
            continue

        age = now - stat.st_mtime
        if age >= ttl_seconds:
            if remove_path_safely(base_dir, entry):
                removed_count += 1
        elif entry.is_dir() and not entry.is_symlink():
            for child in list(entry.iterdir()):
                try:
                    if now - child.lstat().st_mtime >= ttl_seconds and remove_path_safely(base_dir, child):
                        removed_count += 1
                except OSError:
                    continue
            try:
                if not any(entry.iterdir()):
                    entry.rmdir()
            except OSError:
                pass

    if removed_count:
        logger.info("Cleaned up %d expired temporary path(s) from %s", removed_count, base_dir)
    return removed_count
