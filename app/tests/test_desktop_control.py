"""工作模式的桌面权限、结果与让权。所有工具和屏幕都是替身。"""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ext_tools import ExtToolRegistry
from services import cua_win32, desktop_policy, extensions, ui_prefs
from services.chat_bridge import step_failed, step_kind
from services.tool_confirm import ToolConfirmGate
from services.turn_guards import _cua_nudge_plan
from tests.test_session_mode import _call, _stim
from tests.test_win_tools import _load


@contextmanager
def _desktop(make_settings, mode="ask-once"):
    stim = _stim()
    state = SimpleNamespace(active_key=stim.session_key, mode_of=lambda _: "work", enabled=True,
                            prefs={"cua_permission": mode}, prompts=[], decision="allow",
                            foreground=(45, 87), on_prompt=lambda: None)

    def emit(event):
        if event["type"] == "tool_confirm_request":
            state.prompts.append(event)
            state.on_prompt()
            assert state._tool_confirm.resolve(event["id"], state.decision)["ok"]

    state._tool_confirm = ToolConfirmGate(emit=emit, listener_count=lambda: 1)
    state.handler = Mock(return_value="ok")
    tools = [extensions.ExtensionTool("windows_mcp", name, "", {}, state.handler, risk=risk)
             for name, risk in (("win_look", "safe"), ("win_click", "confirm"), ("win_keys", "confirm"))]
    runtime = extensions.ExtensionRuntime(name="windows_mcp", tools=tools)
    state.registry = ExtToolRegistry(make_settings(), runtimes=[runtime])
    state.stim = stim
    state.call = lambda name="win_click": state.registry.run(_call(name), stim)
    with (patch.object(ui_prefs, "load", side_effect=lambda: state.prefs),
          patch.object(extensions, "is_enabled", side_effect=lambda _: state.enabled),
          patch.object(cua_win32, "foreground_identity", side_effect=lambda: state.foreground),
          desktop_policy.user_turn(state, stim)):
        yield state


async def test_off_blocks_old_call_in_work_mode(make_settings):
    with _desktop(make_settings) as d:
        assert any(t["function"]["name"] == "win_look" for t in d.registry.schemas(d.stim))
        d.prefs["cua_permission"] = "off"
        assert not any(t["function"]["name"] == "win_look" for t in d.registry.schemas(d.stim))
        note, _, _ = await d.call("win_look")
        assert not d.handler.called and step_failed(note)


async def test_live_desktop_scope_rechecked_after_confirm(make_settings):
    for change in (lambda d: d.prefs.update(cua_permission="off"),
                   lambda d: setattr(d, "active_key", "web:other"),
                   lambda d: setattr(d, "mode_of", lambda _: "chat"),
                   lambda d: setattr(d, "foreground", (9, 1)),
                   lambda d: setattr(d, "enabled", False),
                   lambda d: desktop_policy.revoke()):
        with _desktop(make_settings) as d:
            d.on_prompt = lambda change=change, d=d: change(d)
            assert step_failed((await d.call())[0])
            assert len(d.prompts) == 1 and not d.handler.called


async def test_ask_once_is_scoped_and_expires(make_settings):
    with _desktop(make_settings) as d, patch.object(desktop_policy, "time") as clock:
        clock.monotonic.return_value = 100
        await d.call("win_look")
        assert not d.prompts
        await d.call()
        clock.monotonic.return_value = 1899
        await d.call()
        assert len(d.prompts) == 1
        clock.monotonic.return_value = 1900
        await d.call()
        d.foreground = (55, 90)
        await d.call()
        await d.call("win_keys")
        desktop_policy.revoke()
        await d.call()
        assert len(d.prompts) == 5 and d.handler.call_count == 7


async def test_desktop_prompt_is_single_and_per_action(make_settings):
    with _desktop(make_settings, "ask-each-turn") as d:
        d.prefs.update(tool_confirm_prompt=True)
        for name in ("win_look", "win_click", "win_click"):
            await d.call(name)
        assert d.handler.call_count == len(d.prompts) == 3
        assert all(e["desktop_notice"] for e in d.prompts)
    with _desktop(make_settings, "never-ask") as d:
        await d.call()
        d.prefs.update(tool_confirm_prompt=True)
        await d.call()
        assert d.handler.call_count == 2 and len(d.prompts) == 1


async def test_bundled_mcp_uses_veyra_permission_only_for_authorized_calls(make_settings):
    import tomllib
    from pathlib import Path

    module = _load()
    module._screen_locked = lambda: False
    ctx = SimpleNamespace(config={})
    module._conf = lambda _: (str(module.BUNDLED_PYTHON), ["-m", "windows_mcp"], 120, "")
    with (patch.object(module.mcp_client, "get") as get, patch.object(module, "time") as clock):
        server = get.return_value
        server.call.return_value = {"result": _text("clicked")}
        for mode in ("never-ask", "ask-once", "ask-each-turn"):
            with _desktop(make_settings, mode) as d:
                d.handler.side_effect = lambda: module.win_click(ctx=ctx, label="0")
                for _ in range(2):
                    await d.call()
                assert len(d.prompts) == clock.sleep.call_count == {
                    "never-ask": 0, "ask-once": 1, "ask-each-turn": 2
                }[mode]
                clock.reset_mock()
                _assert_released(server, "Click", count=2)
                server.reset_mock()
                key, _, args = get.call_args.args
                assert key == "windows-veyra" and args[:-1] == ["-m", "windows_mcp", "serve", "--config"]
                control = tomllib.loads(Path(args[-1]).read_text(encoding="utf-8"))["control"]
                assert control == dict(enabled=True, consent_countdown_seconds=0, idle_timeout_seconds=1)
                module._server(ctx)
                assert get.call_args.args[0] == "windows" and "--config" not in get.call_args.args[2]
        with _desktop(make_settings, "ask-once") as d:
            clock.sleep.side_effect = lambda _: d.prefs.update(cua_permission="off")
            d.handler.side_effect = lambda: module.win_click(ctx=ctx, label="0")
            await d.call()
            assert not server.call.called
        module._conf = lambda _: ("custom.exe", [], 120, "custom.exe")
        with patch.object(module, "can_dispatch", return_value=True):
            module._server(ctx)
            assert get.call_args.args == ("windows", "custom.exe", ["serve"])


async def test_scope_cannot_be_relaxed_by_session_allow():
    gate = ToolConfirmGate(emit=lambda _: None, listener_count=lambda: 1)
    pending = asyncio.create_task(gate.request("win_click", {}, "s", desktop_notice="每次确认"))
    await asyncio.sleep(0)
    cid, = gate.pending_ids()
    assert not gate.resolve(cid, "allow_session")["ok"]
    assert gate.resolve(cid, "deny")["ok"]
    assert not gate.resolve(cid, "allow")["ok"]
    assert not (await pending)[0]


async def test_denial_and_missing_user_turn_do_not_dispatch(make_settings):
    with _desktop(make_settings) as d:
        d.decision = "deny"
        await d.call()
        await d.call("win_keys")
        assert len(d.prompts) == 1 and not d.handler.called
    with _desktop(make_settings, "never-ask") as d:
        await d.registry.run(_call("win_click"), _stim())
        assert not d.handler.called
    with _desktop(make_settings, "never-ask") as d:
        d.registry.on_tool = lambda _: d.prefs.update(cua_permission="off")
        assert step_failed((await d.call())[0])
        assert not d.handler.called
    with _desktop(make_settings, "never-ask") as d:
        module, server = _fake_mcp(_text("ok"))

        def start(ctx):
            d.enabled = False
            return server

        module._server = start
        d.handler.side_effect = lambda: module.win_click(ctx=d, label="1")
        assert step_failed((await d.call())[0])
        assert not server.call.called


async def test_inflight_uncertainty_or_takeover_stops_the_turn(make_settings):
    for result in (TimeoutError("timeout"), _text("USER_CONTROL"), _text("TAKEOVER_PENDING"), {}):
        module, server = _fake_mcp(result)
        if isinstance(result, Exception):
            server.call.side_effect = result
        with _desktop(make_settings, "never-ask") as d:
            d.handler.side_effect = lambda module=module: module.win_click(label="0")
            note, _, _ = await d.call()
            assert note.status in ("unknown", "paused")
            await d.call()
            await d.call("win_keys")
            _assert_released(server, "Click")
            with desktop_policy.user_turn(d, d.stim):
                await d.call()
            _assert_released(server, "Click", count=2)


def _assert_released(server, tool, *, count=1):
    calls = server.call.call_args_list
    assert [c.args[0] for c in calls] == [tool, "ControlStatus"] * count, calls
    assert all(c.args[1] == {"release": True} for c in calls[1::2])


def _fake_mcp(payload):
    module = _load()
    module._screen_locked = lambda: False
    server = Mock()
    server.call.return_value = {"result": payload}
    module._server = lambda ctx: server
    module._browser_exe = lambda: "fake.exe"
    return module, server


def _text(text, **kwargs):
    return dict(content=[{"type": "text", "text": text}], **kwargs)


def test_browser_receipt_is_not_a_page_load():
    for result in (_text("not found", isError=True), _text("Error launching app"), {},
                   _text("failed", structuredContent={"success": False})):
        module, server = _fake_mcp(result)
        note = module.win_open_url(url="https://example.org/")
        assert "已经用浏览器打开" not in note and step_failed(note), note
        _assert_released(server, "App")
    module, _ = _fake_mcp(_text('{"pid": 44}'))
    note = module.win_open_url(url="https://example.org/")
    assert "待核实" in note and "已经用浏览器打开" not in note


def test_desktop_error_and_step_kind():
    assert step_kind("win_shot") == "desktop"
    assert step_failed("【查询于 12-31 12:00:00】Windows-MCP 报错：missing")
    assert not step_failed("【查询于 12-31 12:00:00】窗口标题含有失败字样")


def test_user_control_does_not_replay():
    module, server = _fake_mcp(_text("busy", structuredContent={"code": "USER_CONTROL"}))
    with patch("time.sleep") as sleep:
        note = module.win_click(loc="[10, 20]", coordinate_space="desktop")
    _assert_released(server, "Click")
    assert not sleep.called and "点击未执行" in note and step_failed(note)


def test_desktop_control_receipts_distinguish_denial_from_interruption():
    for code, status, outcome in (
        ("CONTROL_UNAVAILABLE", {"state": "ready"}, "paused"),
        ("CONTROL_DENIED", {"state": "user"}, "denied"),
        ("PHYSICAL_INPUT_HELD", {"state": "user"}, "paused"),
        ("TAKEOVER_PENDING", {"state": "takeover_pending"}, "paused"),
        ("CONTROL_PREEMPTED", {"executed_steps": 0}, "unknown"),
        ("CONTROL_PREEMPTED", {"executed_steps": 1}, "unknown"),
        ("CONTROL_UNAVAILABLE", {"state": "unavailable", "executed_steps": 0}, "unknown"),
        ("CONTROL_UNAVAILABLE", {}, "unknown"),
    ):
        data = {"code": code, "status": status, "private": "不应转述"}
        for payload in (_text("blocked", structuredContent=data),
                        _text("Error calling tool 'Click': " + json.dumps(data), isError=True)):
            module, server = _fake_mcp(payload)
            note = module.win_click(label="5")
            _assert_released(server, "Click")
            assert note.status == outcome and code in note and step_failed(note), note
            assert "不应转述" not in note and "不应转述" not in note.terminal_reply
            assert ("点击未执行" in note.terminal_reply) == (outcome != "unknown")
            assert ("无法确认" in note.terminal_reply) == (outcome == "unknown")
            if "executed_steps" in status:
                assert f"已记录 {status['executed_steps']} 步" in note


def test_desktop_release_does_not_replay_or_override_result():
    module, server = _fake_mcp({})
    server.call.side_effect = [{"result": _text("clicked")}, TimeoutError()]
    note = module.win_click(label="5")
    _assert_released(server, "Click")
    assert note.status == "pending"
    module, server = _fake_mcp(_text('{"state":"ready"}'))
    assert "ready" in module.win_status()
    assert server.call.call_count == 1 and server.call.call_args.args == ("ControlStatus", {})
    module, server = _fake_mcp(_text("Warning: modal dialog, the click went nowhere."))
    note = module.win_click(label="5")
    _assert_released(server, "Click")
    assert note.status == "error" and "没有到达目标" in note.terminal_reply


def test_no_broader_screenshot_on_scoped_requests():
    module, server = _fake_mcp(_text("Error capturing screenshot"))
    module.can_dispatch = lambda: True
    with patch.object(module.desktop_observation, "capture", side_effect=ValueError("不可用")) as capture:
        for note in (module.win_shot(display="[1]"), module.win_look(image="true", region="[1,2,3,4]"),
                     module.win_look(region="[1,2,3,4]")):
            assert isinstance(note, str) and step_failed(note), note
        assert capture.call_count == 2 and not server.call.called
        assert capture.call_args_list[0].kwargs["display"] == [1]
        assert capture.call_args_list[1].kwargs["region"] == [1, 2, 3, 4]


def test_scroll_axis_and_invalid_inputs():
    module, server = _fake_mcp(_text("ok"))
    for direction in ("left", "right", "up", "down"):
        module.win_scroll(direction=direction)
        args = server.call.call_args_list[-2].args[1]
        assert args["type"] == ("horizontal" if direction in ("left", "right") else "vertical")
    server.call.reset_mock()
    for note in (module.win_scroll(direction="side"), module.win_click(loc="[10]"),
                 module.win_click(label="1", loc="[1,2]"), module.win_type(text="test"),
                 module.win_click(loc="[1.5, 2]"), module.win_move(loc="bad"),
                 module.win_type(loc="[1,2]", text="test", press_enter="maybe")):
        assert step_failed(note), note
    assert not server.call.called


def test_guard_wont_repeat_after_actions_or_infer_permission():
    for actions, said in (
        ([("win_click", "ok"), ("win_shot", "ok")], "点一下"),
        ([("win_look", "Windows-MCP 报错")], "点一下"),
        ([], "这个怎么解释"), ([], "解释一下截图"), ([], "不用截图"),
        ([], "帮我搜索一下天气"), ([], "这张截图上是什么"),
    ):
        assert _cua_nudge_plan(actions, said, "浏览器窗口在前面") == (False, ""), said
