"""系统状态扩展：只用标准库，支持 Windows / Linux / macOS。"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


def _gib(value: float) -> str:
    return f"{value / (1024 ** 3):.1f}G"


def _memory_win() -> str:
    import ctypes.wintypes as wintypes

    class _MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return "内存读不到"
    used = status.ullTotalPhys - status.ullAvailPhys
    return (
        f"内存 {status.dwMemoryLoad}%"
        f"（已用 {_gib(used)} / 共 {_gib(status.ullTotalPhys)}）"
    )


def _memory_linux() -> str:
    try:
        info: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split(":")
            if len(parts) != 2:
                continue
            nums = parts[1].strip().split()
            if nums and nums[0].isdigit():
                info[parts[0].strip()] = int(nums[0]) * 1024
        total = info.get("MemTotal", 0)
        avail = info.get("MemAvailable", info.get("MemFree", 0))
        if total <= 0:
            return "内存读不到"
        used = max(0, total - avail)
        pct = used / total * 100
        return f"内存 {pct:.0f}%（已用 {_gib(used)} / 共 {_gib(total)}）"
    except OSError:
        return "内存读不到"


def _memory_macos() -> str:
    try:
        total = int(
            subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=3).strip()
        )
        vm_out = subprocess.check_output(["vm_stat"], text=True, timeout=3)
        page_match = re.search(r"page size of (\d+) bytes", vm_out)
        page_size = int(page_match.group(1)) if page_match else 4096
        counts: dict[str, int] = {}
        for line in vm_out.splitlines():
            m = re.match(r"^([^:]+):\s+(\d+)", line)
            if m:
                counts[m.group(1).strip()] = int(m.group(2))
        avail_pages = (
            counts.get("Pages free", 0)
            + counts.get("Pages inactive", 0)
            + counts.get("Pages speculative", 0)
        )
        avail = avail_pages * page_size
        used = max(0, total - avail)
        pct = used / total * 100 if total > 0 else 0.0
        return f"内存 {pct:.0f}%（已用 {_gib(used)} / 共 {_gib(total)}）"
    except (OSError, ValueError, subprocess.SubprocessError):
        return "内存读不到"


def _memory() -> str:
    if sys.platform == "win32":
        return _memory_win()
    if sys.platform == "darwin":
        return _memory_macos()
    return _memory_linux()


def _cpu_win() -> str:
    import ctypes.wintypes as wintypes

    kernel32 = ctypes.windll.kernel32

    def snapshot() -> tuple[int, int, int]:
        idle, kernel, user = (wintypes.FILETIME() for _ in range(3))
        kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
        )

        def to_int(value) -> int:
            return (value.dwHighDateTime << 32) | value.dwLowDateTime

        return to_int(idle), to_int(kernel), to_int(user)

    idle1, kernel1, user1 = snapshot()
    time.sleep(0.35)
    idle2, kernel2, user2 = snapshot()
    idle_delta = idle2 - idle1
    total = (kernel2 - kernel1) + (user2 - user1)
    if total <= 0:
        return "CPU 读不到"
    busy = max(0.0, min(100.0, (1 - idle_delta / total) * 100))
    return f"CPU {busy:.0f}%"


def _cpu_linux() -> str:
    def read_stat() -> tuple[int, int] | None:
        try:
            first = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0]
            nums = [int(x) for x in first.split()[1:]]
            idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
            return idle, sum(nums)
        except (OSError, IndexError, ValueError):
            return None

    s1 = read_stat()
    if s1 is None:
        return "CPU 读不到"
    time.sleep(0.35)
    s2 = read_stat()
    if s2 is None:
        return "CPU 读不到"
    total = s2[1] - s1[1]
    if total <= 0:
        return "CPU 读不到"
    busy = max(0.0, min(100.0, (1 - (s2[0] - s1[0]) / total) * 100))
    return f"CPU {busy:.0f}%"


def _cpu() -> str:
    if sys.platform == "win32":
        return _cpu_win()
    if sys.platform.startswith("linux"):
        return _cpu_linux()
    if hasattr(os, "getloadavg"):
        try:
            load1, _, _ = os.getloadavg()
            cores = os.cpu_count() or 1
            return f"CPU 负载 {load1:.2f}（{cores} 核）"
        except OSError:
            pass
    return "CPU 读不到"


def _disk() -> str:
    target = "C:\\" if sys.platform == "win32" else "/"
    label = "C 盘" if sys.platform == "win32" else "根分区"
    usage = shutil.disk_usage(target)
    return (
        f"{label}剩 {_gib(usage.free)} / 共 {_gib(usage.total)}"
        f"（{usage.used / usage.total * 100:.0f}% 已用）"
    )


def _format_uptime(seconds: float) -> str:
    minutes = int(max(0.0, seconds) // 60)
    days, rest = divmod(minutes, 60 * 24)
    hours, mins = divmod(rest, 60)
    if days:
        return f"开机 {days} 天 {hours} 小时"
    return f"开机 {hours} 小时 {mins} 分"


def _uptime() -> str:
    if sys.platform == "win32":
        millis = ctypes.windll.kernel32.GetTickCount64()
        return _format_uptime(millis / 1000.0)
    if sys.platform.startswith("linux"):
        try:
            secs = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
            return _format_uptime(secs)
        except (OSError, ValueError, IndexError):
            return "开机时间读不到"
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "kern.boottime"], text=True, timeout=3
            )
            m = re.search(r"sec\s*=\s*(\d+)", out)
            if m:
                return _format_uptime(time.time() - int(m.group(1)))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return "开机时间读不到"


def sys_status(ctx) -> str:
    return "；".join([_memory(), _disk(), _cpu(), _uptime()])
