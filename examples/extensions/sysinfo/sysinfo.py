"""系统状态扩展：只用标准库（ctypes 调 Win32），不依赖 psutil。"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import shutil
import time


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


def _gib(value: float) -> str:
    return f"{value / (1024 ** 3):.1f}G"


def _memory() -> str:
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return "内存读不到"
    used = status.ullTotalPhys - status.ullAvailPhys
    return (
        f"内存 {status.dwMemoryLoad}%"
        f"（已用 {_gib(used)} / 共 {_gib(status.ullTotalPhys)}）"
    )


def _cpu() -> str:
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


def _disk() -> str:
    usage = shutil.disk_usage("C:\\")
    return (
        f"C 盘剩 {_gib(usage.free)} / 共 {_gib(usage.total)}"
        f"（{usage.used / usage.total * 100:.0f}% 已用）"
    )


def _uptime() -> str:
    millis = ctypes.windll.kernel32.GetTickCount64()
    minutes = millis // 60000
    days, rest = divmod(minutes, 60 * 24)
    hours, mins = divmod(rest, 60)
    if days:
        return f"开机 {days} 天 {hours} 小时"
    return f"开机 {hours} 小时 {mins} 分"


def sys_status(ctx) -> str:
    return "；".join([_memory(), _disk(), _cpu(), _uptime()])
