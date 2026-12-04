from __future__ import annotations

import json

from tests.support_agent import AgentHarness, make_stimulus

PNG = b"\x89PNG\r\n\x1a\n" + b"screen-body"
XML = """<hierarchy>
  <node text="设置" clickable="true" class="android.widget.TextView"
        bounds="[40,300][400,360]" enabled="true" package="com.android.settings"/>
</hierarchy>"""


class FakePhone:
    def __init__(self) -> None:
        self.captures = 0
        self.taps: list[tuple[int, int]] = []
        self.swipes: list[tuple] = []
        self.keys: list[str] = []
        self.launches: list[str] = []

    async def screencap(self) -> bytes:
        self.captures += 1
        return PNG

    async def screen_size(self):
        return (1080, 1920)

    async def dump_ui(self) -> str:
        return XML

    async def tap(self, x, y):
        self.taps.append((x, y))

    async def swipe(self, x1, y1, x2, y2, duration=200):
        self.swipes.append((x1, y1, x2, y2, duration))

    async def key(self, code):
        self.keys.append(str(code))

    async def launch(self, package):
        self.launches.append(package)


def tool_reply(name: str, **args) -> dict:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": f"call_{name}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
        ],
    }


def text_reply(text: str) -> dict:
    return {"role": "assistant", "content": text}


class ScriptLLM:
    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    async def chat(self, messages, **kwargs):
        self.calls.append({"messages": list(messages), "tools": None})
        # 自动执行完开关机后走的是普通 chat，这里把脚本里的文本回复给它
        if self.responses:
            item = self.responses[0]
            if isinstance(item, dict) and not item.get("tool_calls"):
                self.responses.pop(0)
                return str(item.get("content") or "")
        return "（兜底）"

    async def chat_raw(self, messages, *, tools=None, **kwargs):
        self.calls.append({"messages": list(messages), "tools": tools})
        if not self.responses:
            return text_reply("好了")
        return self.responses.pop(0)


def build(make_settings, llm, phone=None, emulator=None, **kwargs):
    settings = make_settings(rate_limit_seconds=0, **kwargs)
    harness = AgentHarness(
        settings,
        llm,
        phone=phone or FakePhone(),
        emulator=emulator,
    )
    return harness


class FakeEmulator:
    available = True
    can_power_on = True

    def __init__(self) -> None:
        self.log: list[str] = []

    async def power_on(self) -> str:
        self.log.append("on")
        return "开机完成，已经连上 adb"

    async def power_off(self) -> str:
        self.log.append("off")
        return "已经把模拟器关了"


async def test_look_does_not_send_screenshot(make_settings):
    phone = FakePhone()
    llm = ScriptLLM(tool_reply("look_at_screen"), text_reply("看到设置页面了"))
    harness = build(make_settings, llm, phone)

    await harness.send("你在哪个界面")

    assert phone.captures == 1
    assert len(harness.channel.images) == 0  # 只看，不发
    assert harness.channel.texts[-1] == "看到设置页面了"

    tool_message = [m for m in llm.calls[1]["messages"] if m.get("role") == "tool"]
    assert "设置" in tool_message[0]["content"]


async def test_send_screenshot_sends(make_settings):
    """明确要截图时系统直接截并发，不靠模型调工具。"""
    phone = FakePhone()
    llm = ScriptLLM(text_reply("给你发了"))
    harness = build(make_settings, llm, phone)

    await harness.send("截张图给我看看")

    assert phone.captures == 1
    assert len(harness.channel.images) == 1
    assert harness.channel.texts[-1] == "给你发了"


async def test_model_can_tap(make_settings):
    phone = FakePhone()
    llm = ScriptLLM(tool_reply("tap", x=220, y=330), text_reply("点开了"))
    harness = build(make_settings, llm, phone)

    await harness.send("点一下设置图标")

    assert phone.taps == [(220, 330)]
    assert harness.channel.texts[-1] == "点开了"


async def test_model_can_swipe_and_open_app(make_settings):
    phone = FakePhone()
    llm = ScriptLLM(
        tool_reply("swipe", x1=540, y1=1600, x2=540, y2=700, duration=200),
        text_reply("好了"),
    )
    harness = build(make_settings, llm, phone)

    await harness.send("往下滑一点")

    assert phone.swipes == [(540, 1600, 540, 700, 200)]


async def test_press_key_home(make_settings):
    phone = FakePhone()
    llm = ScriptLLM(tool_reply("press_key", key="home"), text_reply("回桌面了"))
    harness = build(make_settings, llm, phone)

    await harness.send("回桌面")
    assert phone.keys == ["home"]


async def test_invalid_coordinates_do_not_crash(make_settings):
    phone = FakePhone()
    llm = ScriptLLM(tool_reply("tap", x=99999, y=99999), text_reply("点不到"))
    harness = build(make_settings, llm, phone)

    await harness.send("点一下")

    assert phone.taps == []
    tool_message = [m for m in llm.calls[1]["messages"] if m.get("role") == "tool"]
    assert "失败" in tool_message[0]["content"]
    assert harness.channel.texts[-1] == "点不到"


async def test_action_tools_can_be_disabled(make_settings):
    """关掉动作工具后，操控手机的都不该出现（2026-11-16 起这些工具已整体删除）。"""
    llm = ScriptLLM(text_reply("我看不了"))
    harness = build(make_settings, llm, action_tool=False)

    await harness.send("点一下设置")

    names = [t["function"]["name"] for t in llm.calls[0]["tools"]]
    for gone in ("tap", "swipe", "open_app", "press_key", "look_at_screen", "send_screenshot"):
        assert gone not in names, f"{gone} 还下发给模型了"


async def test_group_only_looks_not_acts(make_settings):
    """群里更严格：操控手机的工具一个都不给（现在连"看"也没有了）。"""
    llm = ScriptLLM(text_reply("嗯"))
    harness = build(make_settings, llm, screen_tool_group=True, action_tool_group=False)

    await harness.send("看看", session_key="group:90001", is_group=True)

    names = [t["function"]["name"] for t in llm.calls[0]["tools"]]
    for gone in ("tap", "look_at_screen", "send_screenshot", "open_app"):
        assert gone not in names, f"{gone} 不该出现在群里"


async def test_round_limit_stops_loop(make_settings):
    phone = FakePhone()
    replies = [tool_reply("press_key", key="back") for _ in range(10)]
    llm = ScriptLLM(*replies)
    harness = build(make_settings, llm, phone, tool_rounds=2)

    await harness.send("一直返回")

    assert len(llm.calls) <= 3  # 2 轮 + 1 次收尾
    assert harness.channel.texts  # 至少回了一句


async def test_screenshot_count_is_capped(make_settings):
    phone = FakePhone()
    llm = ScriptLLM(
        tool_reply("send_screenshot"),
        tool_reply("send_screenshot"),
        tool_reply("send_screenshot"),
        text_reply("发完啦"),
    )
    harness = build(make_settings, llm, phone, screen_shots_max=2)

    await harness.send("多发几张截图")

    assert phone.captures == 3
    assert len(harness.channel.images) == 2

    tool_notes = [
        m["content"] for m in llm.calls[-1]["messages"] if m.get("role") == "tool"
    ]
    assert "上限" in tool_notes[-1]


async def test_tap_returns_screenshot_for_verification(make_settings):
    """点完必须把画面回给模型，否则她会编「点进去了」。"""
    phone = FakePhone()
    llm = ScriptLLM(text_reply("嗯"))
    harness = build(make_settings, llm, phone=phone)

    stim = make_stimulus(text="点一下")
    note, png, send = await harness.tools.run(
        {"function": {"name": "tap", "arguments": '{"x": 100, "y": 200}'}}, stim
    )

    assert phone.taps == [(100, 200)]
    assert png is not None
    assert send is False
    assert "实际画面" in note


async def test_phone_control_tools_are_not_offered(make_settings):
    """2026-11-16 用户要求删掉操控手机的工具：模型手里不该再有它们。"""
    llm = ScriptLLM(text_reply("嗯"))
    harness = build(make_settings, llm)

    await harness.send("看看")

    names = [t["function"]["name"] for t in llm.calls[0]["tools"]]
    for gone in (
        "look_at_screen",
        "send_screenshot",
        "tap",
        "swipe",
        "open_app",
        "press_key",
    ):
        assert gone not in names, f"{gone} 还下发给模型了"


async def test_power_tools_available_with_emulator(make_settings):
    llm = ScriptLLM(text_reply("嗯"))
    harness = build(make_settings, llm, emulator=FakeEmulator())

    await harness.send("看看")

    names = [t["function"]["name"] for t in llm.calls[0]["tools"]]
    assert "power_on_emulator" in names
    assert "power_off_emulator" in names


async def test_power_tools_hidden_without_emulator(make_settings):
    llm = ScriptLLM(text_reply("嗯"))
    harness = build(make_settings, llm, emulator=None)

    await harness.send("看看")

    names = [t["function"]["name"] for t in llm.calls[0]["tools"]]
    assert "power_on_emulator" not in names


async def test_power_off_is_executed(make_settings):
    """明确说关机时，系统直接执行，不指望模型自己动手。"""
    emulator = FakeEmulator()
    llm = ScriptLLM(text_reply("关掉啦"))
    harness = build(make_settings, llm, emulator=emulator)

    await harness.send("把模拟器关了")

    assert emulator.log == ["off"]
    assert harness.channel.texts[-1] == "关掉啦"


async def test_power_on_is_executed(make_settings):
    """明确说开机时，系统直接执行。"""
    emulator = FakeEmulator()
    llm = ScriptLLM(text_reply("开好了"))
    harness = build(make_settings, llm, emulator=emulator)

    await harness.send("开机")

    assert emulator.log == ["on"]
    assert harness.channel.texts[-1] == "开好了"
