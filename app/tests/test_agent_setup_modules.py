"""agent_setup 拆分模块与 cua_win32 精简后的单元测试。"""

from __future__ import annotations

import types

import agent_setup
from services import cua_win32, prompt_rules, turn_guards, ui_prefs


def test_prompt_rules_cleaning_and_composition():
    fake = types.SimpleNamespace(system_prompt="【角色名字】示例助手\n喜欢晒太阳")
    assert prompt_rules.bot_display_name(fake) == "示例助手"
    assert prompt_rules.clean_search_query("示例助手，再 帮我查一下今天天气", "示例助手") == "帮我查一下今天天气"
    assert prompt_rules.clean_search_query("示例助手", "示例助手") == "示例助手"

    assert prompt_rules.turn_rules_for("web:main") == prompt_rules.TURN_RULES
    assert prompt_rules.turn_rules_for("web:other") == ""
    composed = prompt_rules.compose_system_prompt("人设内容", "扩展说明")
    assert composed.startswith("人设内容\n\n扩展说明")
    assert composed.endswith(prompt_rules.TURN_RULES.strip())
    assert "[[emotion:" in prompt_rules.emotion_rules()


def test_turn_guards_body_and_cua_helpers():
    assert turn_guards.body_wants("坐下休息会") == (True, False)
    assert turn_guards.body_action_for("去睡觉啦") == ("act", "sleep")
    assert turn_guards.body_action_for("到屏幕左边去") == ("move_to", "left")
    assert turn_guards.body_wants("要不要坐下？") == (False, False)

    assert turn_guards.cua_wants("帮我看屏幕一眼") is True
    assert turn_guards.cua_view_only("截张图给我看") is True
    assert turn_guards.cua_view_only("截张图然后点开B站") is False
    assert turn_guards.cua_talks_desktop("浏览器窗口已经在前面了") is True

    assert turn_guards._cua_nudge_plan([], "截个图给我看", "我帮你看看") == (True, "shot")
    assert turn_guards._cua_nudge_plan([("win_shot", "ok")], "截个图给我看", "给你看") == (False, "")


def test_agent_setup_reexports_all_extracted_symbols():
    for name in (
        "TurnSummaryMemory",
        "LocalHost",
        "summary_client",
        "PetSearchClient",
        "probe_search",
        "TURN_RULES",
        "EMOTION_RULES",
        "body_action_for",
        "build_agent",
        "enable_cua_nudge",
        "enable_body_nudge",
        "enable_power_nudge",
        "enable_tool_markup_guard",
        "enable_game_daily_direct",
    ):
        assert hasattr(agent_setup, name), f"agent_setup 缺少导出：{name}"


def test_cua_win32_png_roundtrip_and_title_matches():
    # 2x2 BGRA buffer: (B=10, G=20, R=30, A=255) -> RGB (30, 20, 10)
    bgra = bytes([10, 20, 30, 255] * 4)
    rgb = cua_win32.bgra_to_rgb(bgra, 2, 2)
    assert rgb == bytes([30, 20, 10] * 4)
    png = cua_win32.png_rgb(2, 2, rgb)
    assert cua_win32.read_png_size(png) == (2, 2)

    assert cua_win32.title_matches("文档1 - Word", "Word") is True
    assert cua_win32.title_matches("Chrome 浏览器", "chrome") is True
    assert cua_win32.title_matches("source code review", "code") is False


def test_cua_win32_engine_permission_default_off():
    engine = cua_win32.CuaEngine()
    real_load = ui_prefs.load
    try:
        ui_prefs.load = lambda: {"cua_permission": "off"}
        assert engine.permission() == "off"
        assert engine.enabled() is False

        ui_prefs.load = lambda: {"cua_permission": "ask-once"}
        assert engine.permission() == "ask-once"
        assert engine.enabled() is True
    finally:
        ui_prefs.load = real_load
