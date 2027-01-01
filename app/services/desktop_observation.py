"""本轮桌面观察的几何信息。只保存编号、边界与时间，不缓存图片。"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass, replace
from datetime import datetime

from services import cua_win32 as win
from services.desktop_targets import Circle, find_circles

TTL = 90
Rect = tuple[int, int, int, int]


class ObservationError(ValueError):
    """可直接告诉用户的观察失效原因，不含窗口标题和屏幕内容。"""


def _size(rect: Rect):
    return rect[2] - rect[0], rect[3] - rect[1]


def _inside(point, bounds):
    x, y = point
    l, t, r, b = bounds
    return l <= x < r and t <= y < b


def _region(region, size):
    if (not isinstance(region, list) or len(region) != 4
            or not all(type(x) is int for x in region)):
        raise ValueError("区域需要四个整数 [左,上,右,下]。")
    x1, y1, x2, y2 = region
    if not (0 <= x1 < x2 <= size[0] and 0 <= y1 < y2 <= size[1]):
        raise ValueError("区域超出观察范围，未扩大或替换截图。")
    return x1, y1, x2, y2


def _project(point, size, bounds):
    """按像素中心投影，横纵轴独立，右下边界不包含在内。"""
    if (len(point) != 2 or any(type(n) is not int for n in point)
            or not _inside(point, (0, 0, *size))):
        raise ObservationError("坐标不在图内。")
    w, h = _size(bounds)
    return (bounds[0] + (2 * point[0] + 1) * w // (2 * size[0]),
            bounds[1] + (2 * point[1] + 1) * h // (2 * size[1]))


@dataclass(frozen=True)
class Observation:
    id: str
    created: float
    source: str
    layout: tuple[win.Monitor, ...]
    bounds: Rect
    size: tuple[int, int]
    foreground: win.Window | None
    window: win.Window | None
    visible: tuple[win.Window, ...] = ()
    window_query: str = ""
    circles: tuple[Circle, ...] = ()

    def describe(self):
        devices = [index for index, monitor in enumerate(self.layout)
                   if _intersects(self.bounds, monitor.bounds)]
        target = self.window or self.foreground
        scope = "目标窗口" if self.window else "前台窗口"
        identity = f"{scope} {target.hwnd} / 进程 {target.pid}" if target else "无前台窗口"
        description = (
            f"电脑{self.source}，显示器 {devices}，{identity}。"
            f"物理范围 {list(self.bounds)}，图像 {self.size[0]}×{self.size[1]}，"
            f"采集于 {datetime.now():%H:%M:%S}。observation_id={self.id}。"
            f"仅本轮最新观察有效，限 {TTL} 秒。使用图内整数坐标，左上角为 [0,0]，无需换算。"
        )
        if self.circles:
            points = "、".join(f"{c.color}直径约{c.diameter}px loc=[{c.x},{c.y}]" for c in self.circles)
            description += (
                f"\n本图像素测得的候选圆心（不代表可点击）：{points}。"
                "仅当颜色、位置和内容与用户目标相符且要点圆心时，直接用对应 loc。无法确认时不要猜。"
            )
        return description

    def validate(self, *, for_click=False):
        if time.monotonic() - self.created >= TTL:
            raise ObservationError(f"观察已超过 {TTL} 秒有效期。")
        if self.layout != win.monitors():
            raise ObservationError("显示器布局或缩放已变化。")
        if self.window:
            # 同一个浏览器句柄也可能已切到其他标签页。重新匹配原来指定的标题。
            if self.window_query:
                try:
                    current = win.named_window(self.window_query)
                except win.CuaUnavailable as exc:
                    raise ObservationError("无法按原标题唯一定位目标窗口，请检查标签页和窗口状态。") from exc
            else:
                current = win.window_info(self.window.hwnd)
            if (current.pid, current.hwnd) != (self.window.pid, self.window.hwnd):
                raise ObservationError("目标窗口或所属进程已更换。")
            if current.bounds != self.window.bounds:
                raise ObservationError("目标窗口的位置或大小已变化。")
        elif self.visible != win.visible_windows(self.bounds):
            raise ObservationError("观察区域内的窗口位置或叠放顺序已变化。")

        front = _foreground()
        if front == self.foreground:
            return
        if for_click and self.window_query and self.window:
            # 用户从聊天切回指定窗口，或原前台应用只调整了大小。
            # point() 仍要逐点验证实际命中的顶层窗口，授权期间也会再查前台身份。
            if front == self.window:
                return
            if (front and self.foreground and front.hwnd == self.foreground.hwnd
                    and front.pid == self.foreground.pid and front.hwnd != self.window.hwnd):
                return
        raise ObservationError("前台窗口已变化，请保持目标窗口在前台。")

    def crop(self, region) -> Rect:
        x1, y1, x2, y2 = _region(region, self.size)
        w, h = _size(self.bounds)
        x, y = self.bounds[:2]
        return (x + x1 * w // self.size[0], y + y1 * h // self.size[1],
                x + x2 * w // self.size[0], y + y2 * h // self.size[1])

    def point(self, loc, remote: dict[str, Rect]) -> list[int]:
        physical = _project(loc, self.size, self.bounds)
        if self.window and win.window_at(physical) != self.window.hwnd:
            raise ObservationError("落点被其他窗口遮挡或已不在目标窗口内。")
        hits = [m for m in self.layout if _inside(physical, m.bounds)]
        if len(hits) != 1:
            raise ObservationError("目标不在唯一的显示器内。")
        monitor = hits[0]
        x = physical[0] - monitor.bounds[0]
        y = physical[1] - monitor.bounds[1]
        return list(_project((x, y), _size(monitor.bounds), remote[monitor.device]))


def _intersects(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def _foreground():
    identity = win.foreground_identity()
    return win.window_info(identity[1]) if identity else None


def _capture(frame):
    x, y = frame.bounds[:2]
    w, h = _size(frame.bounds)
    width, height = frame.size
    if frame.window:
        bounds = frame.window.bounds
        sw, sh = _size(bounds)
        if sw * sh > 33_554_432:
            raise ValueError("窗口过大，请先缩小窗口。")
        crop = None if bounds == frame.bounds else (x - bounds[0], y - bounds[1], w, h)
        bits = win.ENGINE._print_window_bits(frame.window.hwnd, sw, sh, width, height, crop=crop)
        if not bits:
            raise ValueError("无法单独捕获窗口，未改用桌面截图。")
    else:
        bits = win.ENGINE._capture((x, y, w, h), frame.size)
    rgb = win.bgra_to_rgb(bits, width, height)
    if not any(rgb):
        raise ValueError("画面全黑，无法核实目标。")
    return rgb


def capture(*, display=None, window="", region=None, previous: Observation | None = None, locate=False):
    """区域相对所选屏幕或窗口。放大时只允许在上一张图的范围内重新采样。"""
    with win.physical_pixels():
        query = ""
        if previous:
            if display is not None or window or region is None:
                raise ValueError("放大只需 observation_id 和原图中的 region。")
            previous.validate()
            layout, target = previous.layout, previous.window
            query = previous.window_query
            bounds, source = previous.crop(region), "局部放大"
        else:
            layout = win.monitors()
            if window:
                if display is not None or not isinstance(window, str) or not window.strip():
                    raise ValueError("请只选一个窗口或一块显示器。")
                wanted = window.strip()
                target = win.named_window(wanted)
                if wanted != "foreground":
                    query = wanted
                bounds, source = target.bounds, "窗口"
            else:
                index = 0 if display is None else display
                if isinstance(index, list) and len(index) == 1:
                    index = index[0]
                if type(index) is not int or not 0 <= index < len(layout):
                    raise ValueError("请用 win_displays 确认单个有效显示器编号。")
                target = None
                bounds, source = layout[index].bounds, "整屏"
            if region is not None:
                left, top, right, bottom = _region(region, _size(bounds))
                x, y = bounds[:2]
                bounds = (x + left, y + top, x + right, y + bottom)
                source += "区域"

        size = win.shot_plan(_size(bounds), _size(bounds))["size"]
        frame = Observation(secrets.token_hex(8), time.monotonic(), source, layout, bounds, size,
                            _foreground(), target, () if target else win.visible_windows(bounds), query)
        rgb = _capture(frame)
        png = win.png_rgb(*size, rgb)
        if locate:
            frame = replace(frame, circles=find_circles(rgb, *size))
        frame.validate()
        if win.read_png_size(png) != size:
            raise ObservationError("截图尺寸与观察范围不符。")
        return frame, png


def executor_bounds(payload, layout) -> dict[str, Rect]:
    """Windows-MCP 返回设备名和自身坐标范围。旧版本缺失布局时不猜单位。"""
    if payload.get("isError"):
        raise ValueError("执行端无法提供显示器布局。")
    rows = payload.get("structuredContent")
    if isinstance(rows, dict):
        rows = rows.get("result")
    if not isinstance(rows, list):
        rows = []
        for block in payload.get("content", []):
            if block.get("type") == "text":
                item = json.loads(block.get("text", ""))
                rows.extend(item if isinstance(item, list) else [item])
    remote = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("bounds"), dict):
            raise ValueError("执行端未提供显示器坐标。")
        device = row.get("device")
        rect = tuple(row["bounds"].get(k) for k in ("left", "top", "right", "bottom"))
        if (not isinstance(device, str) or device in remote
                or any(type(n) is not int for n in rect) or min(_size(rect)) <= 0):
            raise ValueError("执行端显示器范围异常。")
        remote[device] = rect
    if set(remote) != {m.device for m in layout}:
        raise ValueError("执行端显示器与截图不一致。")
    for m in layout:
        dst = remote[m.device]
        sw, sh = _size(m.bounds)
        dw, dh = _size(dst)
        if (abs(dw * sh - dh * sw) > sw + sh
                or any(_intersects(dst, other) for name, other in remote.items() if name != m.device)):
            raise ValueError("执行端布局重叠或显示器比例不符。")
    return remote
