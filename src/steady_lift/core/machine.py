"""Describe the machine and the memory a run used, for benchmark records."""

from __future__ import annotations

import os
import platform
from pathlib import Path
from typing import Any


def peak_memory_mib() -> float | None:
    """Peak resident memory of this process so far, where the platform reports it."""
    try:
        import resource
    except ImportError:  # Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports kibibytes, macOS bytes.
    return round(peak / (1024 * 1024 if platform.system() == "Darwin" else 1024), 1)


def hardware() -> dict[str, Any]:
    """Describe the machine so a reader can judge the timings."""
    info: dict[str, Any] = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "logical_cpus": os.cpu_count(),
        "cpu_model": None,
        "memory_gib": None,
    }
    try:
        cpu = Path("/proc/cpuinfo").read_text(encoding="utf-8")
        names = [line.split(":", 1)[1].strip() for line in cpu.splitlines() if "model name" in line]
        info["cpu_model"] = names[0] if names else None
        memory = Path("/proc/meminfo").read_text(encoding="utf-8").split()
        info["memory_gib"] = round(int(memory[memory.index("MemTotal:") + 1]) / 1024**2, 1)
    except (OSError, ValueError, IndexError):
        pass
    return info
