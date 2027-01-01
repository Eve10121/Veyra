r"""PC 桌面视觉与窗口辅助（纯 ctypes 调 user32 / gdi32，不装第三方包）。

说明：原 `pc_cua` 键鼠注入扩展已在 2026-11-21 下线，这里保留实际仍在使用的能力：
- 本地整屏截图与局部放大（`win_shot` / `win_look(image=true)`）
- `cua_permission` 开关判定（`ENGINE.enabled()` / `ENGINE.permission()`）
- 锁屏检测（`session_locked()`）
- 应用标题精准匹配（`title_matches()`，供 `app_launcher.py` 复用）
"""

from __future__ import annotations

import ctypes
import logging
import struct
import time
import zlib
from contextlib import contextmanager
from dataclasses import dataclass

from services import ui_prefs

logger = logging.getLogger("cua")

# —— GDI / 常量 ——
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
HALFTONE = 4
DIB_RGB_COLORS = 0
NULL_BRUSH = 5          # GetStockObject(NULL_BRUSH)：空心画刷，画圈不填
SM_CXSCREEN = 0
SM_CYSCREEN = 1
# 物理屏幕尺寸（GetDeviceCaps 的索引）：非 DPI 感知进程里 SM_CXSCREEN 给的是逻辑尺寸，
# 而 StretchBlt 从屏幕 DC 抓的是物理像素 —— 两者混用就只截到屏幕左上角一块
DESKTOPHORZRES = 118
DESKTOPVERTRES = 117


class CuaUnavailable(RuntimeError):
    """这台机器上跑不了（非 Windows、进程权限不够之类）。"""


_HAS_WINDLL = hasattr(ctypes, "windll")
if _HAS_WINDLL:  # pragma: no cover - 非 Windows 上导入不炸，调用才炸
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]
else:
    wintypes = None
    user32 = gdi32 = None
    BITMAPINFOHEADER = BITMAPINFO = None


def _bind() -> None:
    """把用到的 Win32 函数签名钉死（x64 上不钉会把句柄截断）。"""
    if not _HAS_WINDLL:
        return
    u, g = user32, gdi32
    u.GetDC.argtypes = (wintypes.HWND,)
    u.GetDC.restype = wintypes.HDC
    u.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
    u.GetSystemMetrics.argtypes = (ctypes.c_int,)
    u.GetSystemMetrics.restype = ctypes.c_int
    u.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    u.GetForegroundWindow.argtypes = ()
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    u.WindowFromPoint.argtypes = (wintypes.POINT,)
    u.WindowFromPoint.restype = wintypes.HWND
    u.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    u.GetAncestor.restype = wintypes.HWND
    g.GetDeviceCaps.argtypes = (wintypes.HDC, ctypes.c_int)
    g.GetDeviceCaps.restype = ctypes.c_int
    g.CreateCompatibleDC.argtypes = (wintypes.HDC,)
    g.CreateCompatibleDC.restype = wintypes.HDC
    g.CreateDIBSection.argtypes = (
        wintypes.HDC,
        ctypes.POINTER(BITMAPINFO),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    )
    g.CreateDIBSection.restype = wintypes.HBITMAP
    g.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
    g.SelectObject.restype = wintypes.HGDIOBJ
    g.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
    g.DeleteDC.argtypes = (wintypes.HDC,)
    g.SetStretchBltMode.argtypes = (wintypes.HDC, ctypes.c_int)
    g.StretchBlt.argtypes = (
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.DWORD,
    )
    g.CreatePen.argtypes = (ctypes.c_int, ctypes.c_int, wintypes.COLORREF)
    g.CreatePen.restype = wintypes.HPEN
    g.GetStockObject.argtypes = (ctypes.c_int,)
    g.GetStockObject.restype = wintypes.HGDIOBJ
    g.Ellipse.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
    u.IsWindowVisible.argtypes = (wintypes.HWND,)
    u.IsWindowVisible.restype = wintypes.BOOL
    u.IsIconic.argtypes = (wintypes.HWND,)
    u.IsIconic.restype = wintypes.BOOL
    u.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    u.GetWindowRect.restype = wintypes.BOOL
    u.PrintWindow.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
    u.PrintWindow.restype = wintypes.BOOL


PW_RENDERFULLCONTENT = 0x00000002


def foreground_identity() -> tuple[int, int] | None:
    """只读前台进程和窗口编号，不采集标题。"""
    if not _HAS_WINDLL:
        return None
    hwnd = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    if not hwnd or not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value:
        return None
    return pid.value, hwnd


def find_window_by_pids(pids: set[int] | list[int]) -> int | None:
    """在当前桌面查找属于目标 PID 集合的最大可见非最小化主窗口句柄。"""
    if not _HAS_WINDLL or not pids:
        return None
    target_pids = {int(p) for p in pids if int(p) > 0}
    if not target_pids:
        return None

    best_hwnd: int | None = None
    best_area = 0
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        nonlocal best_hwnd, best_area
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if int(pid.value) not in target_pids:
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        w = int(rect.right - rect.left)
        h = int(rect.bottom - rect.top)
        if w < 160 or h < 90:
            return True
        area = w * h
        if area > best_area:
            best_area = area
            best_hwnd = int(hwnd)
        return True

    cb = WNDENUMPROC(_cb)
    user32.EnumWindows.argtypes = (WNDENUMPROC, wintypes.LPARAM)
    user32.EnumWindows.restype = wintypes.BOOL
    user32.EnumWindows(cb, 0)
    return best_hwnd


_bind()


@contextmanager
def physical_pixels():
    """只在当前同步调用期间使用每显示器物理像素，不改宿主进程的 DPI 设置。"""
    if not _HAS_WINDLL or not hasattr(user32, "SetThreadDpiAwarenessContext"):
        raise CuaUnavailable("此环境无法确认桌面物理坐标。")
    set_context = user32.SetThreadDpiAwarenessContext
    set_context.argtypes = (ctypes.c_void_p,)
    set_context.restype = ctypes.c_void_p
    old = set_context(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    if not old:
        raise CuaUnavailable("无法切换至按显示器感知 DPI 的坐标系。")
    try:
        yield
    finally:
        set_context(old)


@dataclass(frozen=True)
class Monitor:
    device: str
    bounds: tuple[int, int, int, int]
    primary: bool
    dpi: int


def monitors() -> tuple[Monitor, ...]:
    """调用方须处于 physical_pixels()。主屏编号 0，执行端按设备名配对。"""
    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("rect", wintypes.RECT), ("work", wintypes.RECT),
                    ("flags", wintypes.DWORD), ("device", wintypes.WCHAR * 32)]

    items = []
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                                 ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    @callback
    def visit(handle, dc, rect, data):
        info = Info()
        info.size = ctypes.sizeof(info)
        monitor = wintypes.HANDLE(handle)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return False
        x, y = wintypes.UINT(), wintypes.UINT()
        if ctypes.windll.shcore.GetDpiForMonitor(monitor, 0, ctypes.byref(x), ctypes.byref(y)):
            return False
        r = info.rect
        items.append(Monitor(info.device, (r.left, r.top, r.right, r.bottom), bool(info.flags & 1), x.value))
        return True

    if not user32.EnumDisplayMonitors(None, None, visit, 0) or not items:
        raise CuaUnavailable("无法确认显示器布局和缩放。")
    if sum(m.primary for m in items) != 1 or len(set(m.device for m in items)) != len(items):
        raise CuaUnavailable("显示器布局不明确。")
    return tuple(sorted(items, key=lambda m: (not m.primary, m.device)))


@dataclass(frozen=True)
class Window:
    pid: int
    hwnd: int
    bounds: tuple[int, int, int, int]


def window_info(hwnd: int) -> Window:
    rect, pid = wintypes.RECT(), wintypes.DWORD()
    if (not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd)
            or not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            or not user32.GetWindowRect(hwnd, ctypes.byref(rect))
            or rect.right <= rect.left or rect.bottom <= rect.top):
        raise CuaUnavailable("目标窗口不可见、已最小化或已关闭。")
    return Window(pid.value, hwnd, (rect.left, rect.top, rect.right, rect.bottom))


def foreground_window() -> Window:
    return window_info(user32.GetForegroundWindow())


def visible_windows(bounds) -> tuple[Window, ...]:
    """只记录范围内可见窗口的位置、归属和叠放顺序，不读取窗口文字。"""
    items = []
    left, top, right, bottom = bounds
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @proc
    def visit(hwnd, data):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        try:
            item = window_info(hwnd)
        except CuaUnavailable:
            return True
        x1, y1, x2, y2 = item.bounds
        if max(left, x1) < min(right, x2) and max(top, y1) < min(bottom, y2):
            items.append(item)
        return True

    if not user32.EnumWindows(visit, 0):
        raise CuaUnavailable("无法核实观察范围内的窗口位置。")
    return tuple(items)


def named_window(wanted: str) -> Window:
    if wanted == "foreground":
        return foreground_window()
    matches = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @proc
    def visit(hwnd, data):
        if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            buf = ctypes.create_unicode_buffer(1024)
            if user32.GetWindowTextW(hwnd, buf, len(buf)) and title_matches(buf.value, wanted):
                matches.append(hwnd)
        return True

    if not user32.EnumWindows(visit, 0) or len(matches) != 1:
        raise CuaUnavailable("未能唯一定位可见窗口，请确认窗口标题和可见状态。")
    return window_info(matches[0])


def window_at(point: tuple[int, int]) -> int:
    """点处的顶层窗口，拒绝把窗口截图上的动作落到遮挡窗口。"""
    hwnd = user32.WindowFromPoint(wintypes.POINT(*point))
    return user32.GetAncestor(hwnd, 2) if hwnd else 0  # GA_ROOT


# —— 像素与 PNG（不依赖 Pillow）——————————————————————————————————


def bgra_to_rgb(bits: bytes, width: int, height: int) -> bytes:
    """BGRA → RGB。三段扩展切片赋值，全是 C 速度（1M 像素约 10ms）。"""
    total = width * height
    if len(bits) < total * 4:
        raise CuaUnavailable(f"像素数据不够：{len(bits)} < {total * 4}")
    out = bytearray(total * 3)
    out[0::3] = bits[2::4]   # R
    out[1::3] = bits[1::4]   # G
    out[2::3] = bits[0::4]   # B
    return bytes(out)


def png_rgb(width: int, height: int, rgb: bytes) -> bytes:
    """最小 PNG 编码器：8 位真彩、无 alpha、每行 filter=0。"""
    stride = width * 3
    raw = b"".join(
        b"\x00" + rgb[i * stride:(i + 1) * stride] for i in range(height)
    )

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def read_png_size(png: bytes) -> tuple[int, int]:
    """读 PNG 的宽高（离线自检 / 工具回话用，不做完整解码）。"""
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) < 24:
        raise ValueError("不是 PNG")
    width, height = struct.unpack(">II", png[16:24])
    return width, height


# —— 截图几何（纯函数，可单测）——————————————————————————————


def shot_plan(
    logical: tuple[int, int],
    physical: tuple[int, int],
    max_width: int = 1024,
    max_height: int = 640,
) -> dict:
    """算截图的尺寸和「图 → 点按」换算比。"""
    lw, lh = max(1, int(logical[0])), max(1, int(logical[1]))
    pw, ph = max(1, int(physical[0])), max(1, int(physical[1]))
    shrink = min(1.0, max_width / float(pw), max_height / float(ph))
    shot_w = max(1, int(round(pw * shrink)))
    shot_h = max(1, int(round(ph * shrink)))
    return {
        "size": (shot_w, shot_h),
        "scale": shot_w / float(lw),
        "logical": (lw, lh),
        "physical": (pw, ph),
    }


# —— 窗口标题匹配（供 app_launcher.py 使用）——————————————————————

_TITLE_SEPARATORS = (" - ", " – ", " — ", " | ", ": ")


def title_matches(title: str, wanted: str) -> bool:
    """标题是不是在说这个应用（整句 / 词首 / 某一段等于或结尾是它）。"""
    line = str(title or "").lower()
    name = str(wanted or "").strip().lower()
    if not name:
        return False
    if line == name:
        return True
    if line.startswith(name):
        rest = line[len(name):len(name) + 1]
        if not rest or not (rest.isalnum() or rest == "_"):
            return True
    for piece in _split_title(line):
        text = piece.strip()
        if text == name or text.endswith(" " + name):
            return True
    return False


def _split_title(line: str) -> list[str]:
    """按 Windows 的标题分隔符切成几段（没有分隔符就是整句一段）。"""
    parts = [line]
    for sep in _TITLE_SEPARATORS:
        next_parts: list[str] = []
        for part in parts:
            next_parts.extend(part.split(sep))
        parts = next_parts
    return parts


class CuaEngine:
    """桌面权限开关与本地整屏截图引擎（`ENGINE`）。"""

    def __init__(self) -> None:
        self._last_shot: dict | None = None
        self._last_shot_at = 0.0

    def permission(self) -> str:
        try:
            value = str(ui_prefs.load().get("cua_permission") or "off")
        except Exception:  # noqa: BLE001 - 读不到偏好就当没开
            logger.warning("读 cua_permission 失败，按 off 处理", exc_info=True)
            return "off"
        return value if value in ("off", "ask-each-turn", "ask-once", "never-ask") else "off"

    def enabled(self) -> bool:
        return self.permission() != "off"

    def _cursor(self) -> tuple[int, int]:
        point = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            return (0, 0)
        return (int(point.x), int(point.y))

    def screen_size(self) -> tuple[int, int]:
        if not _HAS_WINDLL:
            raise CuaUnavailable("非 Windows 环境")
        return (
            int(user32.GetSystemMetrics(SM_CXSCREEN)),
            int(user32.GetSystemMetrics(SM_CYSCREEN)),
        )

    def physical_screen_size(self) -> tuple[int, int]:
        """物理像素尺寸（不受 DPI 缩放影响）。"""
        if not _HAS_WINDLL:
            raise CuaUnavailable("非 Windows 环境")
        dc = user32.GetDC(None)
        if not dc:
            return self.screen_size()
        try:
            width = int(gdi32.GetDeviceCaps(dc, DESKTOPHORZRES))
            height = int(gdi32.GetDeviceCaps(dc, DESKTOPVERTRES))
        finally:
            user32.ReleaseDC(None, dc)
        if width > 0 and height > 0:
            return width, height
        return self.screen_size()

    def _capture(self, src, dst_size, draw=None) -> bytes:
        """从屏幕抓 src=(x,y,w,h)，缩放到 dst_size，返回 BGRA bytes（自上而下）。"""
        if not _HAS_WINDLL:
            raise CuaUnavailable("非 Windows 环境")
        sx, sy, sw, sh = src
        dw, dh = dst_size
        screen_dc = user32.GetDC(None)
        if not screen_dc:
            raise CuaUnavailable("拿不到屏幕 DC")
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        hbmp = None
        old = None
        try:
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = dw
            bmi.bmiHeader.biHeight = -dh        # 负 = 自上而下
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = 0     # BI_RGB
            bits = ctypes.c_void_p()
            hbmp = gdi32.CreateDIBSection(
                mem_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0
            )
            if not hbmp or not bits:
                raise CuaUnavailable("CreateDIBSection 失败")
            old = gdi32.SelectObject(mem_dc, hbmp)
            gdi32.SetStretchBltMode(mem_dc, HALFTONE)
            ok = gdi32.StretchBlt(
                mem_dc, 0, 0, dw, dh, screen_dc, sx, sy, sw, sh, SRCCOPY | CAPTUREBLT
            )
            if not ok:
                raise CuaUnavailable("StretchBlt 失败（桌面可能被锁屏挡住）")
            if draw is not None:
                draw(mem_dc, dw, dh)
            return ctypes.string_at(bits, dw * dh * 4)
        finally:
            if mem_dc:
                if old:
                    gdi32.SelectObject(mem_dc, old)
                if hbmp:
                    gdi32.DeleteObject(hbmp)
                gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(None, screen_dc)

    def _draw_crosshair(self, hdc, width: int, height: int) -> None:
        """在光标处画红圈：模型看截图时知道"鼠标在哪"。"""
        cx, cy = self._cursor()
        if self._last_shot:
            scale = self._last_shot.get("scale") or 1.0
            cx = int(cx * scale)
            cy = int(cy * scale)
        if not (0 <= cx < width and 0 <= cy < height):
            return
        radius = max(9, int(min(width, height) * 0.018))
        pen = gdi32.CreatePen(0, max(2, radius // 8), 0x0000FF)
        if not pen:
            return
        old_pen = gdi32.SelectObject(hdc, pen)
        old_brush = gdi32.SelectObject(hdc, gdi32.GetStockObject(NULL_BRUSH))
        try:
            gdi32.Ellipse(hdc, cx - radius, cy - radius, cx + radius, cy + radius)
            gdi32.Ellipse(hdc, cx - 2, cy - 2, cx + 2, cy + 2)
        finally:
            gdi32.SelectObject(hdc, old_pen)
            gdi32.SelectObject(hdc, old_brush)
            gdi32.DeleteObject(pen)

    def screenshot(
        self, max_width: int = 1024, max_height: int = 640, *, show_cursor: bool = True
    ) -> dict:
        """整屏截图（≤ 上限尺寸，等比），默认光标处画红圈。返回 png + 坐标换算信息。"""
        started = time.monotonic()
        logical_w, logical_h = self.screen_size()
        phys_w, phys_h = self.physical_screen_size()
        if phys_w <= 0 or phys_h <= 0:
            raise CuaUnavailable("拿不到屏幕尺寸")
        plan = shot_plan((logical_w, logical_h), (phys_w, phys_h), max_width, max_height)
        shot_w, shot_h = plan["size"]
        self._last_shot = {
            "scale": plan["scale"],
            "screen": (logical_w, logical_h),
            "size": (shot_w, shot_h),
            "physical": (phys_w, phys_h),
        }
        bits = self._capture(
            (0, 0, phys_w, phys_h),
            (shot_w, shot_h),
            draw=self._draw_crosshair if show_cursor else None,
        )
        sample = bits[::4093][:4000]
        dark = bool(sample) and max(sample) <= 3
        png = png_rgb(shot_w, shot_h, bgra_to_rgb(bits, shot_w, shot_h))
        self._last_shot_at = time.monotonic()
        cx, cy = self._cursor()
        meta = {
            "png": png,
            "width": shot_w,
            "height": shot_h,
            "dark": dark,
            "screen_w": logical_w,
            "screen_h": logical_h,
            "physical_w": phys_w,
            "physical_h": phys_h,
            "scale": self._last_shot["scale"],
            "cursor": (int(cx * self._last_shot["scale"]), int(cy * self._last_shot["scale"])),
            "ms": int((time.monotonic() - started) * 1000),
        }
        logger.info(
            "截图 %dx%d（屏幕 逻辑 %dx%d / 物理 %dx%d，缩放 %.2f，%dms，%d 字节）",
            shot_w, shot_h, logical_w, logical_h, phys_w, phys_h,
            meta["scale"], meta["ms"], len(png),
        )
        return meta

    def zoom(self, x: int, y: int, w: int = 480, h: int = 320) -> dict:
        """按截图坐标裁剪一块，1:1 物理像素出图。"""
        if not self._last_shot:
            raise CuaUnavailable("先截一次屏，才知道坐标怎么换算")
        scale = self._last_shot["scale"] or 1.0
        logical_w, logical_h = self._last_shot["screen"]
        phys_w, phys_h = self._last_shot.get("physical") or (logical_w, logical_h)
        ratio_w = phys_w / float(max(1, logical_w))
        ratio_h = phys_h / float(max(1, logical_h))
        px = int(round(x / scale * ratio_w))
        py = int(round(y / scale * ratio_h))
        pw = max(16, min(int(round(w / scale * ratio_w)), phys_w))
        ph = max(16, min(int(round(h / scale * ratio_h)), phys_h))
        px = max(0, min(px, phys_w - pw))
        py = max(0, min(py, phys_h - ph))
        bits = self._capture((px, py, pw, ph), (pw, ph))
        png = png_rgb(pw, ph, bgra_to_rgb(bits, pw, ph))
        return {"png": png, "rect": (px, py, pw, ph), "scale": scale}

    def _print_window_bits(self, hwnd: int, src_w: int, src_h: int, dst_w: int, dst_h: int,
                           *, crop: tuple[int, int, int, int] | None = None) -> bytes | None:
        """通过 PrintWindow(PW_RENDERFULLCONTENT) 抓取指定窗口并等比缩放到 (dst_w, dst_h)。"""
        screen_dc = user32.GetDC(None)
        if not screen_dc:
            return None
        src_dc = gdi32.CreateCompatibleDC(screen_dc)
        dst_dc = None
        src_hbmp = None
        src_old = None
        dst_hbmp = None
        dst_old = None
        try:
            bmi_src = BITMAPINFO()
            bmi_src.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi_src.bmiHeader.biWidth = src_w
            bmi_src.bmiHeader.biHeight = -src_h
            bmi_src.bmiHeader.biPlanes = 1
            bmi_src.bmiHeader.biBitCount = 32
            bmi_src.bmiHeader.biCompression = 0
            src_bits = ctypes.c_void_p()
            src_hbmp = gdi32.CreateDIBSection(
                src_dc, ctypes.byref(bmi_src), DIB_RGB_COLORS, ctypes.byref(src_bits), None, 0
            )
            if not src_hbmp or not src_bits:
                return None
            src_old = gdi32.SelectObject(src_dc, src_hbmp)
            ok = user32.PrintWindow(hwnd, src_dc, PW_RENDERFULLCONTENT)
            if not ok:
                return None
            if crop is None and (dst_w, dst_h) == (src_w, src_h):
                return ctypes.string_at(src_bits, dst_w * dst_h * 4)

            dst_dc = gdi32.CreateCompatibleDC(screen_dc)
            bmi_dst = BITMAPINFO()
            bmi_dst.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi_dst.bmiHeader.biWidth = dst_w
            bmi_dst.bmiHeader.biHeight = -dst_h
            bmi_dst.bmiHeader.biPlanes = 1
            bmi_dst.bmiHeader.biBitCount = 32
            bmi_dst.bmiHeader.biCompression = 0
            dst_bits = ctypes.c_void_p()
            dst_hbmp = gdi32.CreateDIBSection(
                dst_dc, ctypes.byref(bmi_dst), DIB_RGB_COLORS, ctypes.byref(dst_bits), None, 0
            )
            if not dst_hbmp or not dst_bits:
                return None
            dst_old = gdi32.SelectObject(dst_dc, dst_hbmp)
            gdi32.SetStretchBltMode(dst_dc, HALFTONE)
            if not gdi32.StretchBlt(
                dst_dc, 0, 0, dst_w, dst_h, src_dc, *(crop or (0, 0, src_w, src_h)), SRCCOPY
            ):
                return None
            return ctypes.string_at(dst_bits, dst_w * dst_h * 4)
        finally:
            if dst_dc:
                if dst_old:
                    gdi32.SelectObject(dst_dc, dst_old)
                if dst_hbmp:
                    gdi32.DeleteObject(dst_hbmp)
                gdi32.DeleteDC(dst_dc)
            if src_dc:
                if src_old:
                    gdi32.SelectObject(src_dc, src_old)
                if src_hbmp:
                    gdi32.DeleteObject(src_hbmp)
                gdi32.DeleteDC(src_dc)
            user32.ReleaseDC(None, screen_dc)

    def capture_window(
        self, hwnd: int, max_width: int = 1280, max_height: int = 720
    ) -> dict | None:
        """抓取单个窗口画面：优先 PrintWindow(PW_RENDERFULLCONTENT)，黑屏时回退裁剪窗口屏幕区域。"""
        if not _HAS_WINDLL or not hwnd:
            return None
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return None
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        win_w = int(rect.right - rect.left)
        win_h = int(rect.bottom - rect.top)
        if win_w <= 0 or win_h <= 0:
            return None
        scale = min(1.0, max_width / float(win_w), max_height / float(win_h))
        dst_w = max(1, int(round(win_w * scale)))
        dst_h = max(1, int(round(win_h * scale)))

        bits = self._print_window_bits(hwnd, win_w, win_h, dst_w, dst_h)
        is_dark = True
        if bits:
            sample = bits[::4093][:4000]
            is_dark = bool(sample) and max(sample) <= 3

        if not bits or is_dark:
            # PrintWindow 黑屏或失败（如部分 DX12/Vulkan 独占全屏）时，按窗口屏幕坐标裁剪
            logical_w, logical_h = self.screen_size()
            phys_w, phys_h = self.physical_screen_size()
            ratio_w = phys_w / float(max(1, logical_w)) if logical_w > 0 else 1.0
            ratio_h = phys_h / float(max(1, logical_h)) if logical_h > 0 else 1.0
            px1 = max(0, min(int(round(rect.left * ratio_w)), phys_w))
            py1 = max(0, min(int(round(rect.top * ratio_h)), phys_h))
            px2 = max(0, min(int(round(rect.right * ratio_w)), phys_w))
            py2 = max(0, min(int(round(rect.bottom * ratio_h)), phys_h))
            cw, ch = px2 - px1, py2 - py1
            if cw <= 0 or ch <= 0:
                return None
            c_scale = min(1.0, max_width / float(cw), max_height / float(ch))
            dst_w = max(1, int(round(cw * c_scale)))
            dst_h = max(1, int(round(ch * c_scale)))
            try:
                bits = self._capture((px1, py1, cw, ch), (dst_w, dst_h))
            except Exception:  # noqa: BLE001
                return None
            sample = bits[::4093][:4000]
            if bool(sample) and max(sample) <= 3:
                return None

        png = png_rgb(dst_w, dst_h, bgra_to_rgb(bits, dst_w, dst_h))
        return {"png": png, "width": dst_w, "height": dst_h, "dark": False}

    def screenshot_process_window(
        self, pids: set[int] | list[int], max_width: int = 1280, max_height: int = 720
    ) -> dict | None:
        """按进程 PID 集合查找可见主窗口并截图。"""
        hwnd = find_window_by_pids(pids)
        if not hwnd:
            return None
        return self.capture_window(hwnd, max_width=max_width, max_height=max_height)


ENGINE = CuaEngine()


def session_locked() -> bool:
    """当前 Windows 会话是不是锁屏了。"""
    if not _HAS_WINDLL:
        return False
    try:
        u = ctypes.windll.user32
        handle = u.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_READOBJECTS
        if handle:
            u.CloseDesktop(handle)
            return False
        return True
    except Exception:  # noqa: BLE001 - 判断不了就当没锁
        return False


__all__ = [
    "CuaEngine",
    "CuaUnavailable",
    "ENGINE",
    "bgra_to_rgb",
    "find_window_by_pids",
    "png_rgb",
    "read_png_size",
    "session_locked",
    "shot_plan",
    "title_matches",
]
