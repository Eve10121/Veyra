"""用合成像素与假 MCP 核对完整桌面坐标链路，不捕获或操作用户桌面。"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from services import cua_win32 as win
from services import desktop_observation as obs
from services import desktop_policy, extensions
from services.desktop_targets import find_circles
from tests.support import raises
from tests.support_agent import AgentHarness, FakeLLM, make_stimulus
from tests.test_desktop_control import _assert_released, _desktop, _fake_mcp, _text

MAIN = win.Monitor("A", (0, 0, 2560, 1440), True, 144)
LEFT = win.Monitor("B", (-1920, -360, 0, 720), False, 120)
TOP = win.Monitor("C", (0, -1200, 1920, 0), False, 192)
WINDOW = win.Window(10, 25, (-1800, -200, -800, 400))
LAYOUT = (MAIN, LEFT, TOP)


@contextmanager
def _screens():
    def bits(src, dst):
        return bytes((10, 20, 30, 0)) * (dst[0] * dst[1])

    with (patch.object(win, "physical_pixels", side_effect=nullcontext),
          patch.object(win, "monitors", return_value=LAYOUT) as layout,
          patch.object(win, "visible_windows", return_value=(WINDOW,)) as visible,
          patch.object(obs, "_foreground", return_value=WINDOW) as foreground,
          patch.object(win, "named_window", return_value=WINDOW) as named,
          patch.object(win, "window_info", return_value=WINDOW) as target,
          patch.object(win, "window_at", return_value=WINDOW.hwnd) as hit,
          patch.object(win.ENGINE, "_capture", side_effect=bits) as screen,
          patch.object(win.ENGINE, "_print_window_bits",
                       side_effect=lambda hwnd, w, h, dw, dh, **kw: bits(None, (dw, dh))) as window):
        yield SimpleNamespace(layout=layout, foreground=foreground, target=target, visible=visible,
                              hit=hit, screen=screen, window=window, named=named)


def _inventory():
    # 故意打乱执行端的显示器顺序，副屏按另一套单位报告边界。
    return [{"device": m.device, "bounds": dict(zip(("left", "top", "right", "bottom"), rect, strict=True))}
            for m, rect in ((TOP, TOP.bounds), (LEFT, (-1536, -288, 0, 576)), (MAIN, MAIN.bounds))]


def _draw(rgb, width, center, radius, color, inside):
    cx, cy = center
    for y in range(max(0, cy - radius), min(len(rgb) // (width * 3), cy + radius + 1)):
        for x in range(max(0, cx - radius), min(width, cx + radius + 1)):
            if inside(x - cx, y - cy):
                offset = (y * width + x) * 3
                rgb[offset:offset + 3] = bytes(color)


def test_colored_centers_exclude_square_glyph_ring_and_clipped_disc():
    width, height = 257, 101
    rgb = bytearray(width * height * 3)
    green = (196, 247, 101)
    _draw(rgb, width, (2, 50), 20, green, lambda x, y: x*x + y*y <= 400)
    _draw(rgb, width, (50, 50), 18, green, lambda x, y: True)
    _draw(rgb, width, (100, 50), 18, green, lambda x, y: abs(x) <= 6 or abs(y) <= 6)
    _draw(rgb, width, (150, 50), 18, green, lambda x, y: 256 <= x*x + y*y <= 324)
    assert not find_circles(bytes(rgb), width, height)
    _draw(rgb, width, (211, 51), 18, (235, 40, 50), lambda x, y: x*x + y*y <= 324)
    disc, = find_circles(bytes(rgb), width, height)
    assert (disc.x, disc.y) == (211, 51) and "红" in disc.color


async def test_internal_circle_hint_uses_image_pixels_and_does_not_change_sent_shot(make_settings):
    width, height = 1024, 557
    rgb = bytearray(width * height * 3)
    _draw(rgb, width, (433, 306), 25, (196, 247, 101),
          lambda x, y: x*x + y*y <= 625 and not (abs(x) < 5 and abs(y) < 10))
    bgra = bytearray(width * height * 4)
    bgra[0::4], bgra[1::4], bgra[2::4] = rgb[2::3], rgb[1::3], rgb[0::3]
    with _desktop(make_settings, "never-ask") as d, _screens() as fake:
        run, calls, _ = _installed(d)
        fake.named.return_value = replace(WINDOW, bounds=(0, 0, 2560, 1392))
        fake.window.side_effect = None
        fake.window.return_value = bytes(bgra)
        note, png, send = await run("win_look", image=True, window="测试窗口")
        assert not send and "亮黄绿色" in note and "loc=[433,306]" in note, note
        identifier = note.split("observation_id=")[1].split("。")[0]
        loc = json.loads(note.split("loc=")[1].split("。")[0])
        with patch.object(obs, "find_circles", side_effect=AssertionError("用户截图不分析")):
            shared, original, visible = await run("win_shot", window="测试窗口")
        assert visible and original == png and "loc=" not in shared
        assert not calls
        await run("win_click", observation_id=identifier, loc=loc)
        assert len(calls) == 1 and calls[0][1]["loc"] == [1083, 765]
        assert obs._project([433, 349], (width, height), (0, 0, 2560, 1392)) == (1083, 873)


def test_pixel_center_projection_round_trip_and_corners():
    for dpi in (96, 120, 144, 192):
        for monitor in LAYOUT:
            m = replace(monitor, dpi=dpi)
            l, t, r, b = m.bounds
            size = win.shot_plan((r - l, b - t), (r - l, b - t))["size"]
            width, height = size
            frame = obs.Observation("1", time.monotonic(), "整屏", (m,), m.bounds, size, None, None)
            target = tuple(round(p * 96 / dpi) for p in m.bounds)
            for x in (0, width // 2, width - 1):
                for y in (0, height // 2, height - 1):
                    px, py = frame.point([x, y], {m.device: target})
                    assert target[0] <= px < target[2] and target[1] <= py < target[3]
                    assert abs((px - target[0] + 0.5) * width / (target[2] - target[0]) - 0.5 - x) <= 1
                    assert abs((py - target[1] + 0.5) * height / (target[3] - target[1]) - 0.5 - y) <= 1


def test_region_and_zoom_keep_negative_physical_origin():
    with _screens() as fake:
        frame, png = obs.capture(display=[1])
        assert fake.screen.call_args.args == ((-1920, -360, 1920, 1080), (1024, 576))
        assert win.read_png_size(png) == frame.size
        zoom, _ = obs.capture(previous=frame, region=[0, 0, 256, 128])
        assert fake.screen.call_args.args == ((-1920, -360, 480, 240), (480, 240))
        assert zoom.bounds == (-1920, -360, -1440, -120)
        assert zoom.id != frame.id and "局部放大" in zoom.describe()
        crop, _ = obs.capture(display=2, region=[60, 120, 260, 220])
        assert crop.bounds == (60, -1080, 260, -980)
        assert fake.screen.call_args.args == ((60, -1080, 200, 100), (200, 100))


def test_window_capture_never_reads_occluding_desktop():
    with _screens() as fake:
        frame, _ = obs.capture(window="记事本", region=[10, 20, 110, 120])
        assert fake.window.call_args.kwargs["crop"] == (10, 20, 100, 100)
        assert frame.bounds == (-1790, -180, -1690, -80)
        fake.hit.return_value = 700
        with raises(ValueError):
            frame.point([10, 30], {"B": LEFT.bounds})
        fake.window.side_effect = None
        for bad in (None, bytes(40000)):
            fake.window.return_value = bad
            with raises(ValueError):
                obs.capture(window="记事本", region=[0, 0, 100, 100])
        assert not fake.screen.called


def test_out_of_scope_and_malformed_regions_rejected_before_capture():
    with _screens() as fake:
        for kwargs in (dict(display=-1), dict(display=[0, 1]), dict(display=5), dict(display=False),
                       dict(display=0, window="记事本"), dict(region=[-1, 0, 1, 1]),
                       dict(region=[0, 0, 2561, 1440]), dict(region=[0, 0, 1.0, 1]),
                       dict(window="记事本", region=[10, 10, 10, 15])):
            with raises(ValueError):
                obs.capture(**kwargs)
        assert not fake.screen.called and not fake.window.called


def test_stale_observations_cannot_move_input_or_zoom():
    with _screens() as fake:
        frame, _ = obs.capture(window="foreground")
        for point in ([-1, 0], [0, -1], [1000, 1], [1, 600], [True, 1]):
            with raises(ValueError):
                frame.point(point, {"B": LEFT.bounds})
        with raises(obs.ObservationError) as expired:
            replace(frame, created=time.monotonic() - obs.TTL).validate()
        assert "90 秒" in str(expired.value)
        for attr, changed in ((fake.target, replace(WINDOW, bounds=(-1700, -100, -700, 500))),
                              (fake.layout, (MAIN,)), (fake.foreground, None)):
            old = attr.return_value
            attr.return_value = changed
            with raises(ValueError):
                obs.capture(previous=frame, region=[1, 1, 10, 10])
            attr.return_value = old
        assert fake.window.call_count == 1
        other, _ = obs.capture(display=1)
        fake.visible.return_value = (replace(WINDOW, bounds=(-1600, -100, -600, 500)),)
        with raises(ValueError):
            other.validate()


def test_executor_inventory_requires_unique_matching_endpoints():
    rows = _inventory()
    for data in ({"structuredContent": {"result": rows}}, _text(json.dumps(rows)),
                 {"content": [_text(json.dumps(r))["content"][0] for r in rows]}):
        assert obs.executor_bounds(data, LAYOUT)["B"] == (-1536, -288, 0, 576)
    for bad in ([], rows[:2], rows + rows[:1],
                [dict(rows[0], bounds=rows[2]["bounds"]), *rows[1:]], [{"device": "X"}]):
        with raises(ValueError):
            obs.executor_bounds({"structuredContent": {"result": bad}}, LAYOUT)


def _installed(d):
    """按实际 manifest 装配所有工具，保留注册表、回执与确认路径。"""
    module, server = _fake_mcp(_text("ok"))
    calls = []

    def dispatch(tool, args, **kwargs):
        if tool == "ControlStatus":
            assert args == {"release": True}
            return {"result": _text('{"state":"ready"}')}
        if tool == "DisplayInventory":
            return {"result": {"structuredContent": {"result": _inventory()}}}
        calls.append((tool, args))
        return {"result": _text("ok")}

    server.call.side_effect = dispatch
    manifest = json.loads(module.Path(module.__file__).with_name("manifest.json").read_text(encoding="utf-8"))
    runtime = extensions.ExtensionRuntime(name="windows_mcp")
    for item in manifest["tools"]:
        name = item["name"]
        runtime.tools.append(extensions.ExtensionTool(
            runtime.name, name, "", item["parameters"], getattr(module, name), ctx=runtime.ctx(),
            required=item.get("required"), risk=item.get("risk", "safe"),
        ))
    d.settings = d.registry.settings
    registry = type(d.registry)(d.settings, runtimes=[runtime])

    async def run(name, **args):
        call = {"function": {"name": name, "arguments": json.dumps(args)}}
        return await registry.run(call, d.stim)

    d.registry = registry
    return run, calls, server


async def test_registry_maps_click_type_scroll_and_both_drag_points(make_settings):
    with _desktop(make_settings, "never-ask") as d, _screens():
        run, calls, _ = _installed(d)
        for name, args in (("win_click", {}), ("win_scroll", {"direction": "left"}),
                           ("win_type", {"text": "测试"}), ("win_move", {"drag": "true", "from_loc": "[0,0]"})):
            note, png, send = await run("win_look", image="true", display="[1]")
            assert png and not send, note
            identifier = note.split("observation_id=")[1].split("。")[0]
            receipt, _, _ = await run(name, loc="[512,288]", observation_id=identifier, **args)
            assert receipt.status == "pending", receipt
            assert calls[-1][1]["loc"] == [-768, 144], calls[-1]
            with raises(ValueError):
                desktop_policy.observation(identifier)
        assert [c[0] for c in calls] == ["Click", "Scroll", "Type", "Move"]
        assert calls[-1][1]["from_loc"] == [-1536, -288]
        assert all("observation_id" not in args for _, args in calls)


async def test_frame_invalidated_by_turn_scope_or_late_layout_change(make_settings):
    with _desktop(make_settings, "never-ask") as d, _screens() as fake:
        run, calls, server = _installed(d)
        note, _, _ = await run("win_look", image=True)
        old = note.split("observation_id=")[1].split("。")[0]
        with desktop_policy.user_turn(d, d.stim):
            with raises(ValueError):
                desktop_policy.observation(old)
        note, _, _ = await run("win_look", image=True, observation_id=old, region="[2,3,50,60]")
        new = note.split("observation_id=")[1].split("。")[0]
        with raises(ValueError):
            desktop_policy.observation(old)

        def changed(*args, **kwargs):
            fake.layout.return_value = (MAIN,)
            return {"result": _text(json.dumps(_inventory()))}

        server.call.side_effect = changed
        receipt, _, _ = await run("win_click", observation_id=new, loc="[0,0]")
        assert receipt.status == "invalid" and not calls
        assert "显示器布局" in receipt.terminal_reply and "过期" not in receipt
        _assert_released(server, "DisplayInventory")


async def test_named_click_allows_return_to_the_same_unobscured_target(make_settings):
    chat = win.Window(20, 30, (0, 0, 600, 600))
    for front in (WINDOW, replace(chat, bounds=(0, 0, 700, 700))):
        with _desktop(make_settings, "never-ask") as d, _screens() as fake:
            run, calls, server = _installed(d)
            fake.foreground.return_value = chat
            d.foreground = (chat.pid, chat.hwnd)
            note, _, _ = await run("win_look", image=True, window="C1 点按测试")
            identifier = note.split("observation_id=")[1].split("。")[0]
            fake.foreground.return_value = front
            d.foreground = (front.pid, front.hwnd)
            with raises(obs.ObservationError):  # 只有指定窗口的点按可以接受这种变化
                desktop_policy.observation(identifier).validate()
            receipt, _, _ = await run("win_click", observation_id=identifier, loc="[440,330]")
            assert receipt.status == "pending", receipt
            assert [c[0] for c in calls] == ["Click"] and fake.hit.call_count == 1
            assert [c.args[0] for c in server.call.call_args_list] == ["DisplayInventory", "Click", "ControlStatus"]


def test_named_click_rechecks_title_identity_position_and_occlusion_after_zoom():
    with _screens() as fake:
        frame, _ = obs.capture(window="C1 点按测试")
        zoom, _ = obs.capture(previous=frame, region=[1, 1, 101, 101])
        assert zoom.window_query == frame.window_query == "C1 点按测试"
        for new, reason in ((replace(WINDOW, hwnd=9), "更换"), (replace(WINDOW, pid=1), "更换"),
                            (replace(WINDOW, bounds=(-1800, -200, -790, 400)), "位置或大小")):
            fake.named.return_value = new
            with raises(obs.ObservationError) as changed:
                zoom.validate(for_click=True)
            assert reason in str(changed.value)
        fake.named.side_effect = win.CuaUnavailable("标题已不匹配")
        with raises(obs.ObservationError) as missing:
            zoom.validate(for_click=True)
        assert "原标题" in str(missing.value)
        fake.named.side_effect = None
        fake.named.return_value = WINDOW
        fake.hit.return_value = 12345
        with raises(obs.ObservationError) as covered:
            zoom.point([50, 50], {"B": LEFT.bounds})
        assert "遮挡" in str(covered.value)


async def test_late_focus_change_ends_turn_without_a_second_look(make_settings):
    with _desktop(make_settings, "never-ask") as d, _screens() as fake:
        run, calls, server = _installed(d)
        note, _, _ = await run("win_look", image=True, window="C1 点按测试")
        identifier = note.split("observation_id=")[1].split("。")[0]
        dispatch = server.call.side_effect

        def changed(tool, args, **kwargs):
            if tool == "DisplayInventory":
                fake.foreground.return_value = win.Window(30, 31, (0, 0, 400, 400))
            return dispatch(tool, args, **kwargs)

        server.call.side_effect = changed
        click = {"name": "win_click", "arguments": json.dumps({"observation_id": identifier, "loc": [440, 330]})}
        look = {"name": "win_look", "arguments": json.dumps({"image": True, "window": "C1 点按测试"})}
        llm = FakeLLM()
        llm.chat_raw = AsyncMock(side_effect=[
            {"tool_calls": [{"id": str(i), "type": "function", "function": action}]}
            for i, action in enumerate((click, look))
        ])
        harness = AgentHarness(d.settings, llm)
        harness.agent.tools = d.registry
        actions = []
        reply = await harness.agent._tool_loop(d.stim, [], [], channel=harness.channel,
                                               conversation=harness.conversation(), actions=actions)
        assert "点击未执行" in reply and "前台窗口" in reply and "重新观察" not in reply
        assert "权限" not in reply and "过期" not in reply
        assert llm.chat_raw.await_count == len(actions) == fake.window.call_count == 1
        assert not calls and not fake.hit.called
        _assert_released(server, "DisplayInventory")
        with raises(ValueError):
            desktop_policy.observation(identifier)


async def test_later_block_preserves_dispatched_click_after_reobservation(make_settings):
    with _desktop(make_settings, "never-ask") as d, _screens() as fake:
        run, calls, server = _installed(d)
        note, _, _ = await run("win_look", image=True, window="C1 点按测试")
        first_id = note.split("observation_id=")[1].split("。")[0]
        dispatch = server.call.side_effect

        def changed(tool, args, **kwargs):
            if tool == "DisplayInventory" and calls:
                fake.foreground.return_value = win.Window(30, 31, (0, 0, 400, 400))
            return dispatch(tool, args, **kwargs)

        server.call.side_effect = changed
        steps = [
            ("win_click", dict(observation_id=first_id, loc=[264, 154])),
            ("win_look", dict(image=True, window="C1 点按测试")),
            ("win_click", dict(observation_id="second", loc=[602, 458])),
        ]
        llm = FakeLLM()
        llm.chat_raw = AsyncMock(side_effect=[
            {"tool_calls": [{"id": str(i), "type": "function",
                             "function": {"name": name, "arguments": json.dumps(args)}}]}
            for i, (name, args) in enumerate(steps)
        ])
        harness = AgentHarness(d.settings, llm)
        harness.agent.tools = d.registry
        actions = []
        with patch.object(obs.secrets, "token_hex", return_value="second"):
            reply = await harness.agent._tool_loop(d.stim, [], [], channel=harness.channel,
                                                   conversation=harness.conversation(), actions=actions)
        assert "已发出 1 次点击请求" in reply and "后续点击未执行" in reply and "前台窗口" in reply, reply
        assert "命中" not in reply and "避免重复" in reply
        assert [tool for tool, _ in calls] == ["Click"]
        assert llm.chat_raw.await_count == len(actions) == 3


async def test_click_blocked_before_or_during_dispatch_cannot_be_reported_as_done(make_settings):
    for where in ("DisplayInventory", "Click"):
        with _desktop(make_settings, "never-ask") as d, _screens():
            run, _, server = _installed(d)
            note, png, _ = await run("win_look", image=True, window="C1 点按测试")
            assert png, note
            identifier = note.split("observation_id=")[1].split("。")[0]
            responses = [{"result": _text('{"code":"CONTROL_UNAVAILABLE","status":{"state":"ready"}}',
                                         isError=True)}, {"result": _text('{"state":"ready"}')}]
            expected = ["DisplayInventory", "ControlStatus"]
            if where == "Click":
                responses.insert(0, {"result": _text(json.dumps(_inventory()))})
                expected.insert(1, "Click")
            server.call.side_effect = responses
            args = json.dumps({"observation_id": identifier, "loc": [463, 305]})
            click = {"name": "win_click", "arguments": args}
            llm = FakeLLM()
            llm.chat_raw = AsyncMock(side_effect=[
                {"tool_calls": [{"id": str(i), "type": "function", "function": click} for i in (1, 2)]},
                {"content": "已经点了一次。"},
            ])
            harness = AgentHarness(d.settings, llm)
            harness.agent.tools = d.registry
            actions = []
            reply = await harness.agent._tool_loop(d.stim, [], [], channel=harness.channel,
                                                   conversation=harness.conversation(), actions=actions)
            assert llm.chat_raw.await_count == 1 and len(actions) == 1
            assert "点击未执行" in reply and "无法取得控制权" in reply and "点了一次" not in reply, reply
            assert [c.args[0] for c in server.call.call_args_list] == expected
            assert server.call.call_args.args[1] == {"release": True}
            with raises(ValueError):
                desktop_policy.observation(identifier)


async def test_image_permission_and_unambiguous_coordinates(make_settings):
    for settings in ({"cua_images": False}, {"vision_enabled": False}):
        with _desktop(make_settings, "never-ask") as d, _screens() as fake:
            run, _, _ = _installed(d)
            if "cua_images" in settings:
                d.prefs.update(settings)
                visible = {t["function"]["name"]: t["function"] for t in d.registry.schemas(d.stim)}
                assert "win_shot" not in visible and not visible["win_look"]["parameters"]["properties"]
            else:
                d.settings = replace(d.settings, **settings)
            note, image, send = await run("win_look", image="true")
            assert not image and not send and not fake.screen.called, note
    with _desktop(make_settings, "ask-each-turn") as d, _screens():
        run, _, server = _installed(d)
        note, png, send = await run("win_shot", region="[10,10,40,30]")
        assert png and send and "聊天" in d.prompts[-1]["desktop_notice"], note
        await run("win_look", image=True)
        assert d.settings.vision_model in d.prompts[-1]["desktop_notice"]
        receipt, _, _ = await run("win_click", loc="[100,100]")
        assert receipt.status == "invalid" and not server.call.called


async def test_internal_picture_never_sent_to_chat_and_shared_picture_not_given_to_llm(make_settings):
    png = win.png_rgb(1, 1, b"ABC")
    for tool, separate in (("win_look", False), ("win_shot", False), ("win_look", True)):
        settings = make_settings(model="primary", vision_model="vision" if separate else "primary")
        llm = FakeLLM()
        call = {"id": "1", "type": "function", "function": {"name": tool, "arguments": "{}"}}
        llm.chat_raw = AsyncMock(side_effect=[{"tool_calls": [call]}, {"content": "完成"}])
        vision = FakeLLM("图内参考点 [0,0]") if separate else None
        harness = AgentHarness(settings, llm, vision_llm=vision)
        harness.tools.run = AsyncMock(return_value=("观察元数据", png, tool == "win_shot"))
        actions = []
        await harness.agent._tool_loop(make_stimulus(), [], [], channel=harness.channel,
                                       conversation=harness.conversation(), actions=actions)
        final = str(llm.chat_raw.call_args.args[0])
        assert ("base64" in final) == (tool == "win_look" and not separate)
        assert ("电脑桌面观察" in final) == (tool == "win_look" and not separate)
        assert ("图内参考点" in final) == separate
        if separate:
            assert "base64" in str(vision.seen)
        assert bool(harness.channel.images) == (tool == "win_shot")
        assert "base64" not in str(actions) and "手机屏幕" not in final
