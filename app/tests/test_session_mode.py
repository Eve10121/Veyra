"""会话模式（§75）：对话 / 工作任务。

三条线要守住：
1. 新会话默认对话；老会话文件里没有 mode 字段时按工作任务算（升级不改老行为）；
2. 对话模式只下发"查东西"的内核工具 + 声明了 chat_safe 的扩展；
3. ContextVar 用完能干净地还原，不串到下一轮/下一个测试。
"""

from __future__ import annotations

from agent_core.engine.context import Stimulus
from ext_tools import ExtToolRegistry
from agent_core.session import Conversation
from services import extensions as ext_assets
from services import session_mode


class _Tool:
    def __init__(self, name: str) -> None:
        self.name = name

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {"name": self.name, "description": "x", "parameters": {}},
        }


def _stim() -> Stimulus:
    return Stimulus(session_key="web:main", text="", channel="web")


def _names(registry) -> set[str]:
    return {item["function"]["name"] for item in registry.schemas(_stim())}


def _registry(make_settings):
    runtimes = [
        ext_assets.ExtensionRuntime(
            name="weather", chat_safe=True, tools=[_Tool("get_weather")]
        ),
        ext_assets.ExtensionRuntime(name="maa", tools=[_Tool("maa_daily")]),
    ]
    return ExtToolRegistry(make_settings(), runtimes=runtimes)


def test_new_conversation_defaults_to_chat():
    assert Conversation(key="web:new").mode == "chat"


def test_old_session_without_mode_is_work():
    """升级前落盘的会话没有 mode 字段，不能因为升级突然不能干活。"""
    conv = Conversation.from_dict({"key": "web:old", "turns": [{"role": "user", "content": "hi"}]})
    assert conv.mode == "work"


def test_mode_survives_roundtrip():
    conv = Conversation(key="web:x", mode="chat")
    again = Conversation.from_dict(conv.to_dict())
    assert again.mode == "chat"
    conv.mode = "work"
    assert Conversation.from_dict(conv.to_dict()).mode == "work"


def test_chat_mode_only_offers_safe_tools(make_settings):
    registry = _registry(make_settings)
    token = session_mode.set_current(session_mode.CHAT)
    try:
        names = _names(registry)
    finally:
        session_mode.reset(token)
    assert "get_weather" in names, "声明了 chat_safe 的扩展要留着"
    assert "maa_daily" not in names, "游戏脚本不能进纯聊天"
    assert "search_memory" in names, "记忆检索是查东西，留着"
    assert "watch_video" not in names, "看视频属于动手，对话模式不给"


def test_work_mode_keeps_everything(make_settings):
    registry = _registry(make_settings)
    token = session_mode.set_current(session_mode.WORK)
    try:
        names = _names(registry)
    finally:
        session_mode.reset(token)
    assert {"get_weather", "maa_daily", "search_memory", "watch_video"} <= names


def test_contextvar_resets():
    token = session_mode.set_current(session_mode.CHAT)
    assert session_mode.is_chat()
    session_mode.reset(token)
    assert not session_mode.is_chat(), "reset 之后要回到默认的工作任务"
    assert session_mode.current() == session_mode.WORK


def test_normalize_unknown_is_work():
    assert session_mode.normalize("chat") == session_mode.CHAT
    assert session_mode.normalize(" CHAT ") == session_mode.CHAT
    assert session_mode.normalize("work") == session_mode.WORK
    assert session_mode.normalize("") == session_mode.WORK
    assert session_mode.normalize(None) == session_mode.WORK
    assert session_mode.normalize("乱写") == session_mode.WORK


# —— 执行闸门（2026-11-21）——
# 只把工具从 schemas 里拿掉是不够的：模型还可能照着上下文里的旧名字硬叫，
# 而 `_by_name` 里所有工具都在，于是对话模式下她照样截了屏（用户实测）。


class _LiveTool(_Tool):
    """真能被执行的假工具：被执行就往 hits 里记一笔。"""

    def __init__(self, name: str, hits: list[str]) -> None:
        super().__init__(name)
        self._hits = hits

    async def call(self, args):
        self._hits.append(self.name)
        return ("ok", None, False)


def _live_registry(make_settings, hits):
    runtimes = [
        ext_assets.ExtensionRuntime(
            name="windows_mcp", tools=[_LiveTool("win_look", hits)]
        ),
        ext_assets.ExtensionRuntime(
            name="weather", chat_safe=True, tools=[_LiveTool("get_weather", hits)]
        ),
    ]
    return ExtToolRegistry(make_settings(), runtimes=runtimes)


def _call(name: str) -> dict:
    return {"function": {"name": name, "arguments": "{}"}}


def test_chat_mode_refuses_desktop_tool_at_run_time(make_settings):
    """对话模式下就算模型叫了 win_look，也**绝不能真执行**。"""
    import asyncio

    hits: list[str] = []
    registry = _live_registry(make_settings, hits)
    token = session_mode.set_current(session_mode.CHAT)
    try:
        out = asyncio.run(registry.run(_call("win_look"), _stim()))
    finally:
        session_mode.reset(token)
    text = out[0] if isinstance(out, tuple) else str(out)
    assert hits == [], "对话模式下工具被执行了（闸门没拦住）"
    assert "对话" in text and "工作任务" in text, f"拒绝话术不对：{text[:80]}"


def test_chat_mode_still_runs_safe_tools(make_settings):
    import asyncio

    hits: list[str] = []
    registry = _live_registry(make_settings, hits)
    token = session_mode.set_current(session_mode.CHAT)
    try:
        asyncio.run(registry.run(_call("get_weather"), _stim()))
    finally:
        session_mode.reset(token)
    assert hits == ["get_weather"], "chat_safe 的工具在对话模式下要照常执行"


def test_work_mode_runs_desktop_tool(make_settings):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import patch

    from services import desktop_policy, ui_prefs

    hits: list[str] = []
    registry = _live_registry(make_settings, hits)
    token = session_mode.set_current(session_mode.WORK)
    try:
        stim = _stim()
        host = SimpleNamespace(active_key=stim.session_key, mode_of=lambda _: "work")
        with (desktop_policy.user_turn(host, stim),
              patch.object(ext_assets, "is_enabled", return_value=True),
              patch.object(ui_prefs, "load", return_value={"cua_permission": "ask-once"})):
            asyncio.run(registry.run(_call("win_look"), stim))
    finally:
        session_mode.reset(token)
    assert hits == ["win_look"], "工作任务模式下必须照常执行"
