from __future__ import annotations

from tests.support_agent import AgentHarness, FakeLLM


class FakeEmulator:
    can_power_on = True

    def __init__(self, online: bool) -> None:
        self.online = online
        self.checks = 0

    async def device_online(self) -> bool:
        self.checks += 1
        return self.online

    async def power_on(self) -> str:
        return "开机完成"

    async def power_off(self) -> str:
        return "已经关了"


def build(make_settings, emulator):
    settings = make_settings(
        rate_limit_seconds=0, time_aware=False
    )
    llm = FakeLLM("好")
    harness = AgentHarness(settings, llm, emulator=emulator)
    return harness, llm


async def test_offline_state_is_attached_when_asking_to_power_on(make_settings):
    emulator = FakeEmulator(online=False)
    harness, llm = build(make_settings, emulator)

    await harness.send("把手机打开")

    content = llm.seen[0][-1]["content"]
    assert "手机当前：没开机" in content
    assert emulator.checks == 1


async def test_online_state_is_attached_when_already_running(make_settings):
    emulator = FakeEmulator(online=True)
    harness, llm = build(make_settings, emulator)

    await harness.send("手机开着吗")

    content = llm.seen[0][-1]["content"]
    assert "手机当前：已开机" in content


async def test_no_state_check_for_unrelated_chat(make_settings):
    emulator = FakeEmulator(online=True)
    harness, llm = build(make_settings, emulator)

    await harness.send("今天吃什么")

    assert "手机当前" not in llm.seen[0][-1]["content"]
    assert emulator.checks == 0
