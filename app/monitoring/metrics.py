"""System resource metrics (CPU, RAM, disk) and lightweight latency tracking."""

from __future__ import annotations

import shutil
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import psutil


@dataclass(slots=True)
class SystemMetrics:
    """Snapshot of host CPU, RAM, and disk utilization."""

    cpu_percent: float
    ram_percent: float
    ram_used_mb: float
    ram_total_mb: float
    disk_free_bytes: int
    disk_total_bytes: int
    disk_used_percent: float


def collect_system_metrics(storage_path: Path) -> SystemMetrics:
    """Sample current CPU, memory, and disk usage without blocking the event loop."""
    cpu = float(psutil.cpu_percent(interval=None))
    vm = psutil.virtual_memory()
    target = storage_path if storage_path.exists() else Path(".")
    usage = shutil.disk_usage(target)
    disk_pct = round((usage.used / usage.total) * 100.0, 1) if usage.total > 0 else 0.0
    return SystemMetrics(
        cpu_percent=round(cpu, 1),
        ram_percent=round(float(vm.percent), 1),
        ram_used_mb=round(vm.used / (1024 * 1024), 1),
        ram_total_mb=round(vm.total / (1024 * 1024), 1),
        disk_free_bytes=int(usage.free),
        disk_total_bytes=int(usage.total),
        disk_used_percent=disk_pct,
    )


def has_sufficient_resources(
    storage_path: Path,
    *,
    min_free_disk_bytes: int,
    max_cpu_percent: float,
    max_ram_percent: float,
) -> tuple[bool, str]:
    """Check whether server resources allow safely starting a new media job."""
    m = collect_system_metrics(storage_path)
    if m.disk_free_bytes < min_free_disk_bytes:
        return False, f"Insufficient disk space ({m.disk_free_bytes} bytes free)"
    if m.ram_percent >= max_ram_percent:
        return False, f"RAM usage too high ({m.ram_percent}%)"
    if m.cpu_percent >= max_cpu_percent:
        return False, f"CPU usage too high ({m.cpu_percent}%)"
    return True, "ok"


class LatencyTracker:
    """Bounded rolling window tracker for p50/p95 handler and queue latencies (ms)."""

    def __init__(self, maxlen: int = 500) -> None:
        self._samples: dict[str, deque[float]] = {}
        self._maxlen = maxlen

    def record(self, metric: str, duration_ms: float) -> None:
        dq = self._samples.setdefault(metric, deque(maxlen=self._maxlen))
        dq.append(duration_ms)

    def percentile(self, metric: str, q: float) -> float:
        samples = sorted(self._samples.get(metric, ()))
        if not samples:
            return 0.0
        idx = min(len(samples) - 1, max(0, int(round((q / 100.0) * (len(samples) - 1)))))
        return round(samples[idx], 2)

    def summary(self) -> dict[str, dict[str, float]]:
        return {
            name: {
                "count": float(len(dq)),
                "p50_ms": self.percentile(name, 50),
                "p95_ms": self.percentile(name, 95),
            }
            for name, dq in self._samples.items()
        }
