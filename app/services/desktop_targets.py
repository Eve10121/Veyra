"""从交给视觉模型的 RGB 图像测量彩色圆形，只提供候选坐标，不替用户选择目标。"""

from __future__ import annotations

from colorsys import rgb_to_hsv
from dataclasses import dataclass
from math import cos, sin, tau


@dataclass(frozen=True)
class Circle:
    x: int
    y: int
    diameter: int
    color: str


_HUES = ("红", "橙", "黄", "黄绿", "绿", "青绿", "青", "天蓝", "蓝", "紫", "品红", "粉红")
_RING = tuple((cos(i * tau / 24), sin(i * tau / 24)) for i in range(24))


def _measure_disc(rgb, width, x, y, radius):
    """在约 3/4 半径处核对底色，避开中间的文字。四角同色的矩形不算圆。"""
    def pixel(dx, dy):
        i = 3 * ((y + dy) * width + x + dx)
        return rgb[i:i + 3]

    ring = [pixel(round(dx * radius * 0.78), round(dy * radius * 0.78)) for dx, dy in _RING]
    color = tuple(sorted(channel)[len(ring) // 2] for channel in zip(*ring, strict=True))

    def same(p):
        return all(abs(v - ref) <= 30 for v, ref in zip(p, color, strict=True))

    if sum(map(same, ring)) < 22:
        return None
    c = round(radius * 0.88)
    if any(same(pixel(dx, dy)) for dx in (-c, c) for dy in (-c, c)):
        return None
    hue, saturation, value = rgb_to_hsv(*(v / 255 for v in color))
    if saturation < 0.3 or value < 0.5:
        return None
    name = ("亮" if value >= 0.85 else "") + _HUES[round(hue * 12) % 12] + "色"

    # 以原图的像素间距复核四条半径。内外缘缺失、尺寸不一时不提供候选。
    def edge(dx, dy):
        for r in range(round(radius * 0.75), radius + 2):
            if not same(pixel(dx * r, dy * r)):
                return r - 1
        return radius + 1

    left, right, top, bottom = (edge(-1, 0), edge(1, 0), edge(0, -1), edge(0, 1))
    if min(left, right, top, bottom) < radius * 0.8:
        return None
    return Circle(round(x + (right - left) / 2), round(y + (bottom - top) / 2),
                  round((left + right + top + bottom) / 2) + 1, name)


def find_circles(rgb: bytes, width: int, height: int) -> tuple[Circle, ...]:
    """以两像素间距找连通色块，用外接框求中心。只保留完整、近圆且有填充的候选。"""
    if min(width, height) < 16 or len(rgb) != width * height * 3:
        return ()
    cols, rows = (width + 1) // 2, (height + 1) // 2
    stride = cols + 2  # 留一圈零值，邻域不会跨行
    mask = bytearray(stride * (rows + 2))
    for row in range(rows):
        start = row * width * 6
        end = start + width * 3
        base = (row + 1) * stride + 1
        channels = (rgb[start + channel:end:6] for channel in range(3))
        for col, (r, g, b) in enumerate(zip(*channels, strict=True)):
            peak = max(r, g, b)
            if peak >= 128 and peak - min(r, g, b) >= 56:
                mask[base + col] = 1

    found = []
    start = 0
    while (start := mask.find(b"\x01", start)) >= 0:
        top, left = divmod(start, stride)
        bottom, right, area = top, left, 0
        stack = [start]
        mask[start] = 0
        while stack:
            i = stack.pop()
            row, col = divmod(i, stride)
            area += 1
            left, right, bottom = min(left, col), max(right, col), max(bottom, row)
            for j in (i - 1, i + 1, i - stride, i + stride):
                if mask[j]:
                    mask[j] = 0
                    stack.append(j)
        w, h = right - left + 1, bottom - top + 1
        if left == 1 or top == 1 or right == cols or bottom == rows:
            continue
        if min(w, h) < 8 or abs(w - h) > max(w, h) * 0.12 or not 0.52 <= area / (w * h) <= 0.88:
            continue
        # 下采样点 i 对应原图 2*(i-1)，中心取左右、上下两个端点的均值。
        x, y = left + right - 2, top + bottom - 2
        disc = _measure_disc(rgb, width, x, y, min(w, h))
        if disc:
            found.append(disc)
    return tuple(sorted(found, key=lambda c: -c.diameter)[:8])
