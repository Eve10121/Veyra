from __future__ import annotations

from agent_core import appnames

from tests.support_agent import AgentHarness, make_stimulus


class FakePhone:
    def __init__(self, packages=None) -> None:
        self.packages_list = packages or ["tv.danmaku.bili", "com.tencent.mm"]
        self.launched: list[str] = []
        self.taps: list = []
        self.captured = 0

    async def screen_size(self):
        return (1080, 1920)

    async def packages(self):
        return self.packages_list

    async def launch(self, package):
        self.launched.append(package)

    async def tap(self, x, y):
        self.taps.append((x, y))

    async def screencap(self):
        self.captured += 1
        from tests.test_tools import PNG

        return PNG

    async def dump_ui(self):
        from tests.test_tools import XML

        return XML


class ChatOnlyLLM:
    """只记录 chat 调用，永远不调工具。"""

    def __init__(self) -> None:
        self.chat_calls = 0
        self.raw_calls = 0
        self.seen: list = []

    async def chat(self, messages, **kwargs):
        self.chat_calls += 1
        self.seen.append(messages)
        return "打开了，是首页"

    async def chat_raw(self, messages, *, tools=None, **kwargs):
        self.raw_calls += 1
        return {"role": "assistant", "content": "好的我点开"}


def build(make_settings, phone, llm):
    settings = make_settings(rate_limit_seconds=0, time_aware=False)
    return AgentHarness(settings, llm, phone=phone)


# —— 应用名解析 ——


def test_alias_lookup():
    assert appnames.lookup("哔哩哔哩") == "tv.danmaku.bili"
    assert appnames.lookup("B站") == "tv.danmaku.bili"
    assert appnames.lookup("微信") == "com.tencent.mm"
    assert appnames.lookup("不存在的东西") == ""


def test_guess_from_installed_packages():
    packages = ["tv.danmaku.bili", "com.tencent.mm"]
    assert appnames.guess_from_packages("bilibili", packages) == "tv.danmaku.bili"
    assert appnames.guess_from_packages("qqq", packages) == ""


# —— 自动打开应用 ——


async def test_open_app_is_executed_automatically(make_settings):
    """"点开哔哩哔哩" 由系统直接执行，不等模型。"""
    phone = FakePhone()
    llm = ChatOnlyLLM()
    harness = build(make_settings, phone, llm)

    await harness.send("点开哔哩哔哩")

    assert phone.launched == ["tv.danmaku.bili"]
    assert phone.captured >= 1, "打开后应该顺手截一张"
    assert llm.raw_calls == 0


async def test_open_app_accepts_chinese_name(make_settings):
    phone = FakePhone()
    harness = build(make_settings, phone, ChatOnlyLLM())
    stim = make_stimulus("打开B站")

    note, image, send = await harness.tools.run(
        {"function": {"name": "open_app", "arguments": '{"package": "B站"}'}},
        stim,
    )

    assert phone.launched == ["tv.danmaku.bili"]
    assert "实际画面" in note


async def test_open_app_resolves_unknown_name_via_pm(make_settings):
    phone = FakePhone(packages=["com.example.unknownapp"])
    harness = build(make_settings, phone, ChatOnlyLLM())
    stim = make_stimulus("打开 unknownapp")

    note, _, _ = await harness.tools.run(
        {"function": {"name": "open_app", "arguments": '{"package": "unknownapp"}'}},
        stim,
    )

    assert phone.launched == ["com.example.unknownapp"]


async def test_open_app_reports_when_not_found(make_settings):
    phone = FakePhone(packages=["com.tencent.mm"])
    harness = build(make_settings, phone, ChatOnlyLLM())
    stim = make_stimulus("打开某应用")

    note, _, _ = await harness.tools.run(
        {"function": {"name": "open_app", "arguments": '{"package": "某不存在的应用名"}'}},
        stim,
    )

    assert "没找到" in note
    assert phone.launched == []


async def test_open_app_then_screenshot_in_same_message(make_settings):
    """"点进去B站，然后截个图" 应该先开应用，再截图，而不是只截图。"""
    phone = FakePhone()
    llm = ChatOnlyLLM()
    harness = build(make_settings, phone, llm)

    await harness.send("点进去哔哩哔哩，然后截个图")

    assert phone.launched == ["tv.danmaku.bili"]
    assert phone.captured >= 1
    assert llm.raw_calls == 0


async def test_unknown_app_falls_back_to_model(make_settings):
    phone = FakePhone()
    llm = ChatOnlyLLM()
    harness = build(make_settings, phone, llm)

    await harness.send("打开心扉")

    assert phone.launched == []
    assert llm.raw_calls >= 1, "认不出应用就交回给她自己处理"


# —— 只说不做的强制 ——


async def test_plain_tap_still_goes_through_nudge(make_settings):
    phone = FakePhone()
    llm = ChatOnlyLLM()
    harness = build(make_settings, phone, llm)

    await harness.send("点一下屏幕中间")

    assert llm.raw_calls >= 2, "她没动手时应该被催一次"


async def test_no_nudge_for_plain_chat(make_settings):
    phone = FakePhone()
    llm = ChatOnlyLLM()
    harness = build(make_settings, phone, llm)

    await harness.send("今天好累")

    assert llm.raw_calls == 1
