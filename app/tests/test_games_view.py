"""「游戏」面板的数据里要带上任务参数（manifest 里标了 game_panel 的那些）。

2026-11-16：用户要求把 MAA 的日常参数直接放到「游戏」的 MAA 卡片上改，
不要只在「扩展」页——连接类配置（maa_dir / adb_path / mode…）留在扩展页。
"""

from __future__ import annotations

from services import extensions as ext_assets
from services import games


def _maa_item() -> dict:
    view = games.view()
    item = next((row for row in view["items"] if row["name"] == "maa"), None)
    assert item is not None, "data\\extensions\\maa 不见了？"
    return item


def test_game_view_exposes_task_params():
    item = _maa_item()
    keys = {field["key"] for field in item["config"]}
    for key in ("stage", "fight_times", "recruit_preserve", "infrast_mode", "mall_first"):
        assert key in keys, f"「游戏」卡片里少了 {key}"
    assert all(field["label"] for field in item["config"]), "每个参数都要有中文标签"


def test_game_view_keeps_connection_settings_off_the_card():
    keys = {field["key"] for field in _maa_item()["config"]}
    for key in ("maa_dir", "adb_path", "adb_address", "mode", "window_title"):
        assert key not in keys, f"{key} 属于连接配置，不该塞进游戏卡片"


# —— 2026-11-21：同一个输入框别在两个面板各出现一次 ——
# 用户反馈「扩展」页的 maa 和「游戏」页的 maa 有一堆一样的设置。
# 约定：标了 game_panel 的任务参数只在「游戏」面板出现；连接类配置只在「扩展」面板出现。

GAME_PANEL_KEYS = (
    "stage",
    "fight_times",
    "fight_medicine",
    "recruit_times",
    "recruit_preserve",
    "infrast_mode",
    "infrast_drones",
    "mall_first",
    "mall_blacklist",
)

CONNECTION_KEYS = ("maa_dir", "mode", "window_title", "client_type", "adb_path", "adb_address")


def _maa_public() -> dict:
    maa = next((e for e in ext_assets.discover() if e.name == "maa"), None)
    assert maa is not None, "data\\extensions\\maa 不见了？"
    return maa.public()


def test_extension_panel_knows_which_fields_belong_to_game_panel():
    """`public()` 必须把 game_panel 标出来，否则前端没法区分（这就是重复的根因）。"""
    fields = {field["key"]: field for field in _maa_public()["config"]}
    for key in GAME_PANEL_KEYS:
        assert fields[key]["game_panel"] is True, f"{key} 应该标成 game_panel"
    for key in CONNECTION_KEYS:
        assert fields[key]["game_panel"] is False, f"{key} 是连接配置，不该标 game_panel"


def test_the_two_panels_never_render_the_same_field():
    """「扩展」面板渲染 = 非 hidden 且非 game_panel；两套键集合不能有交集。"""
    payload = _maa_public()
    shown_in_extensions = {
        field["key"] for field in payload["config"] if not field["hidden"] and not field["game_panel"]
    }
    shown_in_game_panel = {field["key"] for field in _maa_item()["config"]}
    overlap = shown_in_extensions & shown_in_game_panel
    assert not overlap, f"这些设置两个面板都在显示：{sorted(overlap)}"
    # 两边的并集仍要覆盖全部任务参数（别把某一项改没了）
    assert shown_in_game_panel == set(GAME_PANEL_KEYS)
