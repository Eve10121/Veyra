from __future__ import annotations

from tests.support_agent import AgentHarness
from tests.test_tools import FakePhone


class CountingLLM:
    def __init__(self) -> None:
        self.chat_calls = 0
        self.raw_calls = 0
        self.seen: list = []

    async def chat(self, messages, **kwargs):
        self.chat_calls += 1
        self.seen.append(list(messages))
        return "截好了，你看"

    async def chat_raw(self, messages, *, tools=None, **kwargs):
        self.raw_calls += 1
        self.seen.append(list(messages))
        return {"role": "assistant", "content": "等等，我先截个图。"}


def build(make_settings, llm, phone):
    settings = make_settings(rate_limit_seconds=0, time_aware=False)
    return AgentHarness(settings, llm, phone=phone)


class OfflineEmulator:
    """模拟 adb 里没有在线设备。"""

    can_power_on = True

    async def device_online(self) -> bool:
        return False

    async def adb_connect(self) -> bool:
        return False


class BrokenPhone(FakePhone):
    """adb 通着，但截图一直失败。"""

    async def screencap(self):
        from agent_core.android.adb import AdbError

        self.captures += 1
        raise AdbError("device offline")


def build_with_emulator(make_settings, llm, phone, emulator):
    settings = make_settings(rate_limit_seconds=0, time_aware=False)
    return AgentHarness(settings, llm, phone=phone, emulator=emulator)


async def test_offline_adb_does_not_fake_a_screenshot(make_settings):
    """adb 没在线设备：不发图，让她如实说手机没开。"""
    phone = FakePhone()
    llm = CountingLLM()
    harness = build_with_emulator(make_settings, llm, phone, OfflineEmulator())

    await harness.send("截个图我看看")

    assert harness.channel.images == []
    assert phone.captures == 0
    assert llm.chat_calls == 1
    note = str(llm.seen[-1][-1]) if llm.seen else ""
    assert "手机没连上" in note or "没开" in note


async def test_screenshot_failure_after_reconnect_is_reported(make_settings):
    """adb 通但截不到图：重连一次仍失败，就如实说，不编画面。"""

    class OnlineEmulator(OfflineEmulator):
        async def device_online(self) -> bool:
            return True

        async def adb_connect(self) -> bool:
            return True

    phone = BrokenPhone()
    llm = CountingLLM()
    harness = build_with_emulator(make_settings, llm, phone, OnlineEmulator())

    await harness.send("截个图我看看")

    assert harness.channel.images == []
    assert phone.captures == 2, "应该重连后再试一次"
    note = str(llm.seen[-1][-1]) if llm.seen else ""
    assert "截不到" in note or "失败" in note


async def test_screenshot_image_is_given_to_model(make_settings):
    """截图要同时塞回模型上下文，否则她不知道画面上有什么，只会说"等等我截"."""
    seen: list = []

    class VLLM(CountingLLM):
        async def chat(self, messages, **kwargs):
            seen.append(messages)
            return "桌面上有游戏中心和一堆图标"

    phone = FakePhone()
    llm = VLLM()
    harness = build(make_settings, llm, phone)

    await harness.send("你截个图看看")

    last = seen[-1][-1]
    assert isinstance(last["content"], list), "最后一条应该带图片"
    assert any(block.get("type") == "image_url" for block in last["content"])
    assert "不要再承诺去截图" in str(last["content"][0]["text"])


async def test_screenshot_is_actually_sent(make_settings):
    """截完要真的把图发出去，不能只发文字。"""
    phone = FakePhone()
    llm = CountingLLM()
    harness = build(make_settings, llm, phone)

    await harness.send("你截个图看看")

    assert harness.channel.images, "应该发一张图给对方"
    assert llm.chat_calls == 1


async def test_screenshot_request_is_executed_automatically(make_settings):
    """明确要截图时，系统直接截，不等模型决定。"""
    phone = FakePhone()
    llm = CountingLLM()
    harness = build(make_settings, llm, phone)

    await harness.send("截个图我看看")

    assert phone.captures >= 1
    assert llm.raw_calls == 0, "不应该再走工具循环"
    assert llm.chat_calls == 1


async def test_screenshot_phrase_variants(make_settings):
    for text in ("截图", "给我看看屏幕", "截屏发我", "再截一张", "截张图", "再来一张"):
        phone = FakePhone()
        llm = CountingLLM()
        harness = build(make_settings, llm, phone)

        await harness.send(text)

        assert phone.captures >= 1, text


async def test_multi_screenshot_falls_back_to_model(make_settings):
    """「多发几张」交给模型走工具循环，不被自动逻辑抢走。"""
    phone = FakePhone()
    llm = CountingLLM()
    harness = build(make_settings, llm, phone)

    await harness.send("多发几张截图")

    assert llm.raw_calls >= 1


async def test_plain_chat_does_not_capture(make_settings):
    phone = FakePhone()
    llm = CountingLLM()
    harness = build(make_settings, llm, phone)

    await harness.send("今天吃什么")

    assert phone.captures == 0


async def test_event_broadcast_does_not_trigger_pre_actions(make_settings):
    """扩展事件播报里的「截图」「打开」是结果摘要，不是主人操作指令。"""
    phone = FakePhone()
    llm = CountingLLM()
    harness = build(make_settings, llm, phone)

    await harness.send("（事件·明日方舟日常）日常跑完了……（截图已经发到聊天里了）")

    assert phone.captures == 0
    assert phone.launches == []
    assert harness.channel.images == []

    await harness.send("（事件·扩展）已经打开明日方舟并启动模拟器，顺便截图")

    assert phone.captures == 0
    assert phone.launches == []
    assert harness.channel.images == []
