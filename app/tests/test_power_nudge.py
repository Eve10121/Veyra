from __future__ import annotations

from agent_core.session import SessionStore

from tests.support_agent import AgentHarness


class FakeEmulator:
    can_power_on = True

    def __init__(self) -> None:
        self.online = False

    async def device_online(self) -> bool:
        return self.online

    async def power_on(self) -> str:
        return "开机完成"

    async def power_off(self) -> str:
        return "已经关了"


class LazyLLM:
    """只说不做，用来验证"催她一次"这条兜底路径。"""

    def __init__(self) -> None:
        self.rounds: list[list] = []

    async def chat(self, messages, **kwargs):
        return "我先看看"

    async def chat_raw(self, messages, *, tools=None, **kwargs):
        self.rounds.append(list(messages))
        return {"role": "assistant", "content": "我先看看"}


def build(make_settings, emulator, llm):
    settings = make_settings(
        rate_limit_seconds=0, time_aware=False, emulator_tool=True
    )
    return AgentHarness(
        settings, llm, sessions=SessionStore(), phone=None, emulator=emulator
    )


async def test_nudge_fires_for_ambiguous_device_talk(make_settings):
    """不是明确的开/关机命令，但她又没动手时，会被催一次。"""
    llm = LazyLLM()
    harness = build(make_settings, FakeEmulator(), llm)

    await harness.send("手机没开吗")

    assert len(llm.rounds) == 2
    second = llm.rounds[1]
    assert any("还没有真的动手" in str(m.get("content")) for m in second)


async def test_no_nudge_for_plain_chat(make_settings):
    llm = LazyLLM()
    harness = build(make_settings, FakeEmulator(), llm)

    await harness.send("今天天气不错")

    assert len(llm.rounds) == 1
