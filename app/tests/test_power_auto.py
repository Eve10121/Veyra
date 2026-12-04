from __future__ import annotations

from agent_core.session import SessionStore

from tests.support_agent import AgentHarness


class FakeEmulator:
    can_power_on = True

    def __init__(self) -> None:
        self.online = False
        self.powered = 0

    async def device_online(self) -> bool:
        return self.online

    async def adb_connect(self) -> bool:
        return True

    async def power_on(self) -> str:
        self.powered += 1
        self.online = True
        return "开机完成，已经连上 adb"

    async def power_off(self) -> str:
        self.powered += 1
        self.online = False
        return "已经把模拟器关了"


class CountingLLM:
    """记录被调用了几次，每次都想只说不做。"""

    def __init__(self) -> None:
        self.chat_calls = 0
        self.raw_calls = 0

    async def chat(self, messages, **kwargs):
        self.chat_calls += 1
        return "开好了，能截图了"

    async def chat_raw(self, messages, *, tools=None, **kwargs):
        self.raw_calls += 1
        return {"role": "assistant", "content": "得等它起来，我先试着开一下。"}


def build(make_settings, emulator, llm):
    settings = make_settings(
        rate_limit_seconds=0, time_aware=False, emulator_tool=True
    )
    return AgentHarness(
        settings,
        llm,
        sessions=SessionStore(),
        phone=None,
        emulator=emulator,
    )


async def test_power_command_executes_without_asking_model(make_settings):
    """明确说开机时，系统直接执行，不等模型决定。"""
    emulator = FakeEmulator()
    llm = CountingLLM()
    harness = build(make_settings, emulator, llm)

    await harness.send("你把手机打开")

    assert emulator.powered == 1
    assert llm.raw_calls == 0, "不应该再走工具循环"
    assert harness.channel.texts[-1] == "开好了，能截图了"


async def test_auto_execution_result_is_in_context(make_settings):
    emulator = FakeEmulator()
    llm = CountingLLM()
    harness = build(make_settings, emulator, llm)

    await harness.send("把手机打开")

    # 模型看到的是"系统已经替你执行了" + 结果
    assert llm.chat_calls == 1


async def test_power_off_phrase_is_detected(make_settings):
    emulator = FakeEmulator()
    emulator.online = True
    llm = CountingLLM()
    harness = build(make_settings, emulator, llm)

    await harness.send("把模拟器关了")

    assert emulator.powered == 1
    assert emulator.online is False


async def test_plain_chat_does_not_trigger_power(make_settings):
    emulator = FakeEmulator()
    llm = CountingLLM()
    harness = build(make_settings, emulator, llm)

    await harness.send("今天好累")

    assert emulator.powered == 0
    assert llm.raw_calls == 1  # 正常走工具循环


async def test_long_sentence_is_not_treated_as_command(make_settings):
    emulator = FakeEmulator()
    llm = CountingLLM()
    harness = build(make_settings, emulator, llm)

    await harness.send("我记得你昨天说过要帮我开机，但是后来又忘了，算了")

    assert emulator.powered == 0


def test_power_action_detection(make_settings):
    harness = build(make_settings, FakeEmulator(), CountingLLM())
    power_action = harness.agent.pre.power_action

    assert power_action("开机") == "power_on_emulator"
    assert power_action("把手机打开") == "power_on_emulator"
    assert power_action("把模拟器关了") == "power_off_emulator"
    assert power_action("关掉手机") == "power_off_emulator"
    assert power_action("手机好玩吗") == ""
    assert power_action("") == ""
