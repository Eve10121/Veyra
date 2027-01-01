"""Windows 本地校准。只操作本进程创建的隐藏控件，不移动鼠标，不读取用户画面。"""

from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
import uuid
from ctypes import wintypes as wt
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from services import cua_win32 as win  # noqa: E402
from services.desktop_observation import Observation, executor_bounds  # noqa: E402


def inventory():
    """在内置进程中调用与 DisplayInventory 相同的显示器枚举函数。"""
    python = ROOT / "runtime/windows-mcp/python/python.exe"
    script = """
import json
from windows_mcp.uia.core import GetDisplays
print(json.dumps([dict(device=m.device_name,
    bounds={k: getattr(m.rect, k) for k in ('left', 'top', 'right', 'bottom')}) for m in GetDisplays()]))
"""
    # 嵌入式 Python 的子进程需要继承工作区目录 ACL。
    cwd = ROOT / ".testtmp" / f"desktop-{uuid.uuid4().hex}"
    cwd.mkdir(parents=True)
    try:
        data = subprocess.check_output([str(python), "-B", "-X", "utf8", "-c", script],
                                       cwd=cwd, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    finally:
        for lock in cwd.glob("comtypes-gen-*.lock"):
            lock.unlink()
        cwd.rmdir()
    return {"structuredContent": {"result": json.loads(data)}}


def check(layout, monitor, remote):
    user = win.user32
    create = user.CreateWindowExW
    create.argtypes = (wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID)
    create.restype = wt.HWND
    user.ChildWindowFromPoint.argtypes = (wt.HWND, wt.POINT)
    user.ChildWindowFromPoint.restype = wt.HWND
    user.SendMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    user.DestroyWindow.argtypes = (wt.HWND,)
    x, y, right, bottom = monitor.bounds
    w, h = right - x, bottom - y
    if remote[monitor.device] != monitor.bounds:
        raise RuntimeError("内置执行端与本机物理范围不同，需在对应 DPI 环境单独验证。")
    # WS_POPUP，不使用 WS_VISIBLE。点击只发送给已核实属于自己的子窗口。
    parent = create(0, "STATIC", "Veyra calibration", 0x80000000, x, y, w, h, None, None, None, None)
    if not parent:
        raise ctypes.WinError()
    try:
        size = win.shot_plan((w, h), (w, h))["size"]
        frame = Observation("test", time.monotonic(), "测试", layout, monitor.bounds, size, None, None)
        controls = []
        for iy in range(3):
            for ix in range(3):
                left = (0, w // 2 - 16, w - 32)[ix]
                top = (0, h // 2 - 16, h - 32)[iy]
                button = create(0, "BUTTON", "", 0x50000003, left, top, 32, 32, parent, None, None, None)
                if not button:
                    raise ctypes.WinError()
                controls.append((button, (0, size[0] // 2, size[0] - 1)[ix],
                                 (0, size[1] // 2, size[1] - 1)[iy]))
        if user.IsWindowVisible(parent):
            raise RuntimeError("校准窗口应始终保持隐藏。")
        # 隐藏窗口没有合成器表面，用 WM_PRINT 将本进程自己的控件绘制到测试 DC。
        def draw_hidden(hwnd, dc, flags):
            if hwnd != parent:
                raise RuntimeError("拒绝绘制其他窗口。")
            user.SendMessageW(hwnd, 0x0317, dc, 0x04 | 0x08 | 0x10)
            return True

        with patch.object(user, "PrintWindow", draw_hidden):
            bits = win.ENGINE._print_window_bits(parent, w, h, *size)
        if not bits or not any(bits):
            raise RuntimeError("测试窗绘制失败。")
        for expected, col, row in controls:
            px, py = frame.point([col, row], remote)
            actual = user.ChildWindowFromPoint(parent, wt.POINT(px - x, py - y))
            if not actual or actual != expected:
                raise RuntimeError(f"坐标 {col},{row} 未命中预期控件。")
            user.SendMessageW(actual, 0x00F5, 0, 0)  # BM_CLICK
            if user.SendMessageW(actual, 0x00F0, 0, 0) != 1:  # BM_GETCHECK
                raise RuntimeError("目标控件未收到点击。")
        print(f"{monitor.device} {w}×{h} {monitor.dpi / 96:.0%} -> {size}  9/9")
    finally:
        user.DestroyWindow(parent)


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("需要 Windows 与内置 Windows-MCP 运行时。")
    with win.physical_pixels():
        layout = win.monitors()
        endpoints = executor_bounds(inventory(), layout)
        for monitor in layout:
            check(layout, monitor, endpoints)
