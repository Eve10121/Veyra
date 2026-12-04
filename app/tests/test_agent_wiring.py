"""桌面版 agent 的工具装配。

历史：
- 2026-11-16 早些时候：`build_agent()` 建 `ExtToolRegistry` 时**没传 phone / emulator**，
  于是网页端连 `power_on_emulator` / `look_at_screen` 都没有，让她挂日常时只能拿 `win_*`
  去开始菜单翻模拟器。
- 2026-11-16 晚上用户改主意：**不需要操控手机这个功能了**——宿主在电脑上，MuMu 唯一的用处
  是跑游戏脚本（扩展自己开）。所以现在**故意不传 phone**（模型拿不到任何手机工具），
  只把 emulator 交给 PreActions，让「开机 / 关机」这类确定性指令还能用。
"""

from __future__ import annotations

import agent_setup


def _build_capturing(settings):
    """跑一遍 build_agent，把传给 ExtToolRegistry 的关键字捞出来。

    那几个 `enable_* / disable_*` 是**全局补丁**（会改 Agent 类和 PreActions 的方法），
    在测试进程里真跑一遍会污染后面的用例（实测把 test_auto_search 全带崩），
    所以这里临时换成空函数，只保留装配本身。
    """
    captured: dict = {}
    real_registry = agent_setup.ExtToolRegistry
    noop_names = (
        "widen_search_hints",
        "disable_auto_search",
        "enable_tool_markup_guard",
        "enable_cua_nudge",
        "enable_body_nudge",
        "enable_power_nudge",
        "enable_game_daily_direct",
    )
    saved = {name: getattr(agent_setup, name) for name in noop_names}

    class Spy(real_registry):
        def __init__(self, settings, **kwargs):  # noqa: A002 - 跟父类签名一致
            captured.update(kwargs)
            super().__init__(settings, **kwargs)

    try:
        for name in noop_names:
            setattr(agent_setup, name, lambda *a, **k: None)
        agent_setup.ExtToolRegistry = Spy
        agent_setup.build_agent(settings)
    finally:
        agent_setup.ExtToolRegistry = real_registry
        for name, func in saved.items():
            setattr(agent_setup, name, func)
    return captured


def test_build_agent_does_not_give_the_model_phone_tools(make_settings):
    settings = make_settings(
        android_enabled=True,
        adb_path="adb.exe",
        android_serial="127.0.0.1:16384",
    )
    captured = _build_capturing(settings)
    assert captured.get("phone") is None, "不该再把 AdbClient 交给模型（手机操控已下线）"


def test_build_agent_keeps_emulator_for_power_commands(make_settings):
    settings = make_settings(
        android_enabled=True,
        adb_path="adb.exe",
        android_serial="127.0.0.1:16384",
    )
    captured = _build_capturing(settings)
    assert captured.get("emulator") is not None, "开关机的确定性指令还要用 EmulatorController"


def test_build_agent_without_android_has_nothing(make_settings):
    settings = make_settings(android_enabled=False)
    captured = _build_capturing(settings)
    assert captured.get("phone") is None
    assert captured.get("emulator") is None
