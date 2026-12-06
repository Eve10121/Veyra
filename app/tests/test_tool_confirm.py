r"""高危工具人工确认闸门（HITL）单元测试。

覆盖：
1. manifest.json 风险等级声明与默认 safe 行为；
2. ExtToolRegistry 对扩展高危工具、安全工具及内置高危工具的拦截与放行；
3. ToolConfirmGate 的单次允许、拒绝、本会话放行、超时、断线与取消释放；
4. POST /api/tool/confirm 路由协议校验。
"""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path

from ext_tools import BUILTIN_CONFIRM_TOOLS, ExtToolRegistry
from server import routes_chat
from services.chat_bridge import Bridge
from services.extensions import ExtensionRuntime, ExtensionTool
from services.tool_confirm import ToolConfirmGate, summarize_args

from tests.support_agent import make_stimulus

ROOT = Path(__file__).resolve().parents[2]
EXT_DIR = ROOT / "data" / "extensions"


class _FakeHttpHandler:
    def __init__(self, bridge, body: dict) -> None:
        self.bridge = bridge
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status: int | None = None
        self.resp_headers: list[tuple[str, str]] = []

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, key: str, value: str) -> None:
        self.resp_headers.append((key, value))

    def end_headers(self) -> None:
        return None


def test_manifest_risk_levels_declared():
    app_ctrl = json.loads((EXT_DIR / "app_control" / "manifest.json").read_text(encoding="utf-8"))
    by_name = {t["name"]: t.get("risk", "safe") for t in app_ctrl["tools"]}
    assert by_name["app_close"] == "confirm"
    assert by_name["app_find"] == "safe"

    win = json.loads((EXT_DIR / "windows_mcp" / "manifest.json").read_text(encoding="utf-8"))
    win_risk = {t["name"]: t.get("risk", "safe") for t in win["tools"]}
    assert win_risk["win_click"] == "confirm"
    assert win_risk["win_type"] == "confirm"
    assert win_risk["win_look"] == "safe"
    assert win_risk["win_status"] == "safe"


async def test_ext_tool_registry_blocks_confirm_tool_when_denied(make_settings):
    called: list[dict] = []

    def dangerous(target: str = "") -> str:
        called.append({"target": target})
        return f"closed {target}"

    runtime = ExtensionRuntime(
        name="app_control",
        tools=[
            ExtensionTool(
                ext="app_control",
                name="app_close",
                description="close app",
                parameters={"target": "app"},
                handler=dangerous,
                risk="confirm",
            )
        ],
    )
    reg = ExtToolRegistry(make_settings(), runtimes=[runtime])
    seen: list[tuple[str, dict, str]] = []

    async def deny(name: str, args: dict, session_key: str):
        seen.append((name, args, session_key))
        return False, "用户拒绝了本次关闭操作"

    reg.confirm_tool = deny
    stim = make_stimulus("关闭游戏", session_key="web:s1")
    call = {"function": {"name": "app_close", "arguments": '{"target": "StarRail"}'}}

    text, png, send_img = await reg.run(call, stim)
    assert called == []
    assert seen == [("app_close", {"target": "StarRail"}, "web:s1")]
    assert "拒绝" in text
    assert png is None and send_img is False


async def test_ext_tool_registry_allows_confirm_tool_when_approved(make_settings):
    called: list[str] = []

    def dangerous(target: str = "") -> str:
        called.append(target)
        return f"closed {target}"

    runtime = ExtensionRuntime(
        name="app_control",
        tools=[
            ExtensionTool(
                ext="app_control",
                name="app_close",
                description="close app",
                parameters={"target": "app"},
                handler=dangerous,
                risk="confirm",
            )
        ],
    )
    reg = ExtToolRegistry(make_settings(), runtimes=[runtime])

    async def approve(name: str, args: dict, session_key: str):
        return True, ""

    reg.confirm_tool = approve
    call = {"function": {"name": "app_close", "arguments": '{"target": "MuMu"}'}}
    text, _, _ = await reg.run(call, make_stimulus("关掉", session_key="web:s1"))
    assert called == ["MuMu"]
    assert "closed MuMu" in text


async def test_ext_tool_registry_skips_confirm_for_safe_tool(make_settings):
    confirm_calls: list[str] = []

    runtime = ExtensionRuntime(
        name="weather",
        tools=[
            ExtensionTool(
                ext="weather",
                name="get_weather",
                description="weather",
                parameters={"city": "city"},
                handler=lambda city="": f"{city} 晴",
                risk="safe",
            )
        ],
    )
    reg = ExtToolRegistry(make_settings(), runtimes=[runtime])

    async def should_not_run(name: str, args: dict, session_key: str):
        confirm_calls.append(name)
        return False, "should not be called"

    reg.confirm_tool = should_not_run
    call = {"function": {"name": "get_weather", "arguments": '{"city": "上海"}'}}
    text, _, _ = await reg.run(call, make_stimulus("天气", session_key="web:s1"))
    assert confirm_calls == []
    assert "上海 晴" in text


async def test_ext_tool_registry_gates_builtin_confirm_tools(make_settings):
    assert "power_off_emulator" in BUILTIN_CONFIRM_TOOLS
    reg = ExtToolRegistry(make_settings())
    assert reg.risk_of("power_off_emulator") == "confirm"
    assert reg.risk_of("search_memory") == "safe"

    async def deny(name: str, args: dict, session_key: str):
        return False, "已拦截内置高危工具"

    reg.confirm_tool = deny
    call = {"function": {"name": "power_off_emulator", "arguments": "{}"}}
    text, _, _ = await reg.run(call, make_stimulus("关机", session_key="web:s1"))
    assert "已拦截内置高危工具" in text


async def test_gate_allow_deny_and_session_remember():
    events: list[dict] = []
    gate = ToolConfirmGate(emit=events.append, listener_count=lambda: 1, timeout=5.0)

    # 1. deny
    task = asyncio.create_task(gate.request("app_close", {"target": "MuMu"}, "s1"))
    await asyncio.sleep(0.02)
    cid = gate.pending_ids()[0]
    res = gate.resolve(cid, "deny")
    assert res["ok"] is True
    allowed, reason = await task
    assert allowed is False and "拒绝" in reason
    assert any(e["type"] == "tool_confirm_request" and e["id"] == cid for e in events)
    assert any(e["type"] == "tool_confirm_resolved" and e["id"] == cid and e["decision"] == "deny" for e in events)

    # 2. allow_session -> second call skips prompt
    task2 = asyncio.create_task(gate.request("win_click", {"loc": [10, 20]}, "s1"))
    await asyncio.sleep(0.02)
    cid2 = gate.pending_ids()[0]
    assert gate.resolve(cid2, "allow_session")["ok"] is True
    assert await task2 == (True, "")

    before = len(events)
    assert await gate.request("win_click", {"loc": [30, 40]}, "s1") == (True, "")
    assert len(events) == before  # 未再推送确认事件

    # 3. clear_session resets auto-allow
    gate.clear_session("s1")
    assert gate.is_session_allowed("s1", "win_click") is False


async def test_gate_timeout_disconnect_and_cancel():
    events: list[dict] = []
    listeners = [0]
    gate = ToolConfirmGate(emit=events.append, listener_count=lambda: listeners[0], timeout=5.0)

    # 无连接直接拒绝
    allowed, reason = await gate.request("app_close", {}, "s1")
    assert allowed is False and "没有可确认" in reason

    # 超时自动拒绝
    listeners[0] = 1
    allowed, reason = await gate.request("app_close", {}, "s1", timeout=0.06)
    assert allowed is False and "超时" in reason

    # cancel_all 立刻释放
    task = asyncio.create_task(gate.request("win_type", {"text": "abc"}, "s1", timeout=10.0))
    await asyncio.sleep(0.02)
    assert len(gate.pending_ids()) == 1
    gate.cancel_all()
    allowed, reason = await task
    assert allowed is False and "取消" in reason
    assert gate.pending_ids() == []
    assert "text=abc" in summarize_args({"text": "abc"})


def test_http_route_tool_confirm_dispatches_to_bridge():
    calls: list[tuple] = []

    class _FakeBridge:
        def note_tool_confirm(self, cid, decision="", *, allow=None, remember_session=False):
            calls.append((cid, decision, allow, remember_session))
            if cid == "ok1":
                return {"ok": True, "id": cid, "decision": "allow"}
            return {"ok": False, "error": "已过期"}

    ok_h = _FakeHttpHandler(_FakeBridge(), {"id": "ok1", "decision": "allow"})
    routes_chat.tool_confirm(ok_h)
    assert ok_h.status == 200
    assert json.loads(ok_h.wfile.getvalue().decode("utf-8"))["ok"] is True

    bad_h = _FakeHttpHandler(_FakeBridge(), {"id": "expired", "decision": "deny"})
    routes_chat.tool_confirm(bad_h)
    assert bad_h.status == 400
    assert calls[0] == ("ok1", "allow", None, False)


def test_bridge_confirm_tool_auto_allows_without_prompt():
    """高危工具默认不弹「允许/拒绝」卡片：桥接层直接放行。"""
    from services import ui_prefs

    old = ui_prefs.load
    ui_prefs.load = lambda: {"tool_confirm_prompt": False}
    try:
        allowed, reason = asyncio.run(
            Bridge.confirm_tool(None, "maa_daily", {}, "web:test")
        )
    finally:
        ui_prefs.load = old
    assert allowed is True
    assert reason == ""


def test_bridge_confirm_tool_uses_gate_when_habit_toggle_is_on():
    from services import ui_prefs

    calls: list[tuple] = []

    class _Gate:
        async def request(self, tool, args, session_key):
            calls.append((tool, args, session_key))
            return False, "用户拒绝执行"

    class _Self:
        _tool_confirm = _Gate()

    old = ui_prefs.load
    ui_prefs.load = lambda: {"tool_confirm_prompt": True}
    try:
        allowed, reason = asyncio.run(
            Bridge.confirm_tool(_Self(), "maa_daily", {"x": 1}, "web:test")
        )
    finally:
        ui_prefs.load = old
    assert allowed is False
    assert reason == "用户拒绝执行"
    assert calls == [("maa_daily", {"x": 1}, "web:test")]

    values, _errors = ui_prefs.clean({"tool_confirm_prompt": "on"})
    assert values["tool_confirm_prompt"] is True
    values, _errors = ui_prefs.clean({"tool_confirm_prompt": "off"})
    assert values["tool_confirm_prompt"] is False
