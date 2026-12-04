"""工具表按需暴露：manifest 里声明的 requires_ui / hide_tools 要真的生效。

2026-11-17 的工具审计：
- 桌宠关着（pet_enabled=false）时，pet_* 四个工具只会回「桌宠没开着」，别摆给模型；
- `win_search` 跟 `web_search` 语义打架，而且只是 `win_open_url` 的语法糖，直接不暴露。
"""

from __future__ import annotations

from agent_core.engine.context import Stimulus
from ext_tools import ExtToolRegistry
from services import extensions as ext_assets
from services import ui_prefs


class _Tool:
    def __init__(self, name: str) -> None:
        self.name = name

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {"name": self.name, "description": "x", "parameters": {}},
        }


def _stim() -> Stimulus:
    return Stimulus(session_key="web:main", text="", is_owner=True, user_name="你", channel="web")


def _names(registry) -> set[str]:
    return {item["function"]["name"] for item in registry.schemas(_stim())}


def _with_pet(enabled: bool):
    """临时把 ui_prefs.load 换成固定值。"""
    real = ui_prefs.load
    ui_prefs.load = lambda: {"pet_enabled": enabled}
    return real


def test_hidden_tools_are_not_offered(make_settings):
    runtime = ext_assets.ExtensionRuntime(
        name="demo",
        tools=[_Tool("demo_visible"), _Tool("demo_hidden")],
        hide_tools=["demo_hidden"],
    )
    registry = ExtToolRegistry(make_settings(), runtimes=[runtime])
    names = _names(registry)
    assert "demo_visible" in names
    assert "demo_hidden" not in names


def test_pet_tools_hidden_while_pet_is_off(make_settings):
    runtime = ext_assets.ExtensionRuntime(
        name="desktop_pet",
        requires_ui="pet_enabled",
        tools=[_Tool("pet_act"), _Tool("pet_move_to")],
    )
    registry = ExtToolRegistry(make_settings(), runtimes=[runtime])

    real = _with_pet(False)
    try:
        assert "pet_act" not in _names(registry)
    finally:
        ui_prefs.load = real

    real = _with_pet(True)
    try:
        assert "pet_act" in _names(registry), "开了桌宠就该给工具"
    finally:
        ui_prefs.load = real


def test_notes_tool_merged():
    """read_note 已经并进 search_notes，不该再单独下发。"""
    notes = next((ext for ext in ext_assets.discover() if ext.name == "notes"), None)
    assert notes is not None, "data\\extensions\\notes 不见了？"
    names = {tool.get("name", "") for tool in notes.tools}
    assert "search_notes" in names
    assert "read_note" not in names
