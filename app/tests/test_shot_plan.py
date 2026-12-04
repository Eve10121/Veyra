r"""整屏截图的 DPI 几何（2026-11-27）。

用户实机反馈「win_shot 只截了一部分」：本机 2560x1600 @150%，非 DPI 感知进程里
`GetSystemMetrics(SM_CXSCREEN)` 给的是**逻辑**尺寸 1707x1067，而 `StretchBlt` 从屏幕 DC
抓的是**物理**像素 —— 拿逻辑尺寸当截图区域，只截到左上角 1707x1067，右边和下边就没了。

修法：取图用**物理**尺寸（`GetDeviceCaps(DESKTOPHORZRES/DESKTOPVERTRES)`），
点按换算用**逻辑**尺寸（`SetCursorPos` 那套坐标系）。
"""

from __future__ import annotations

from services import cua_win32


def test_shot_plan_uses_physical_size_for_the_image():
    plan = cua_win32.shot_plan((1707, 1067), (2560, 1600))
    assert plan["size"] == (1024, 640), "图按物理 2560x1600 等比缩到上限"
    assert plan["physical"] == (2560, 1600)
    assert plan["logical"] == (1707, 1067)


def test_shot_plan_scale_maps_image_to_logical_coordinates():
    """scale 是「图宽 / 逻辑宽」—— 点按走逻辑坐标，不能拿物理宽度算。"""
    plan = cua_win32.shot_plan((1707, 1067), (2560, 1600))
    assert abs(plan["scale"] - 1024 / 1707) < 1e-3

    # 100% DPI：两个尺寸相同，scale 就是 1024/1280
    same = cua_win32.shot_plan((1280, 720), (1280, 720))
    assert same["size"] == (1024, 576)
    assert abs(same["scale"] - 0.8) < 1e-6

    # 带鱼屏：按宽度顶到 1024，高度按比例
    wide = cua_win32.shot_plan((3440, 1440), (3440, 1440))
    assert wide["size"][0] == 1024
    assert wide["size"][1] < 640


def _fake_engine(logical, physical):
    """绕开 __init__：只放截图路径用得到的东西。"""
    engine = object.__new__(cua_win32.CuaEngine)
    engine._last_shot = None
    engine._last_shot_at = 0.0
    engine.screen_size = lambda: logical
    engine.physical_screen_size = lambda: physical
    engine._cursor = lambda: (10, 20)
    return engine


def test_screenshot_captures_the_physical_screen():
    engine = _fake_engine((1707, 1067), (2560, 1600))
    seen: dict = {}

    def fake_capture(src, dst, draw=None):
        seen["src"] = src
        seen["dst"] = dst
        return b"\x00" * (dst[0] * dst[1] * 4)

    engine._capture = fake_capture
    meta = engine.screenshot()

    assert seen["src"] == (0, 0, 2560, 1600), "截的必须是整块物理屏幕"
    assert (meta["width"], meta["height"]) == (1024, 640)
    assert (meta["physical_w"], meta["physical_h"]) == (2560, 1600)
    assert (meta["screen_w"], meta["screen_h"]) == (1707, 1067)
    assert abs(meta["scale"] - 1024 / 1707) < 1e-3


def test_zoom_converts_image_coordinates_to_physical_pixels():
    """zoom 的入参是截图坐标，抓图要换成物理像素，否则 150% 下会裁错地方。"""
    engine = _fake_engine((1707, 1067), (2560, 1600))
    engine._last_shot = {
        "scale": 1024 / 1707,
        "screen": (1707, 1067),
        "size": (1024, 640),
        "physical": (2560, 1600),
    }
    seen: dict = {}

    def fake_capture(src, dst, draw=None):
        seen["src"] = src
        return b"\x00" * (dst[0] * dst[1] * 4)

    engine._capture = fake_capture
    engine.zoom(300, 200, 480, 320)

    px, py, pw, ph = seen["src"]
    # 图上 (300,200) ÷ scale(0.59988) ≈ 逻辑 (500,333) ×1.5 ≈ 物理 (750,500)
    assert abs(px - 750) <= 2
    assert abs(py - 500) <= 3
    assert abs(pw - 1200) <= 3
    assert abs(ph - 800) <= 3
