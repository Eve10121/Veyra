from __future__ import annotations

from tests.support_agent import AgentHarness, FakeLLM
from tests.test_tools import FakePhone


def build(make_settings, phone=None, **overrides):
    overrides.setdefault("time_aware", False)
    settings = make_settings(rate_limit_seconds=0, **overrides)
    llm = FakeLLM("好")
    harness = AgentHarness(settings, llm, phone=phone)
    return harness, llm


async def test_ability_block_present_with_phone(make_settings):
    harness, llm = build(make_settings, phone=FakePhone())

    await harness.send("在吗")

    system = llm.seen[0][0]["content"]
    assert "你的能力" in system
    assert "真的有一台安卓手机" in system
    assert "不能只说" in system


async def test_ability_block_absent_without_phone(make_settings):
    harness, llm = build(make_settings, phone=None)

    await harness.send("在吗")

    assert "你的能力" not in llm.seen[0][0]["content"]


async def test_ability_block_mentions_power_tools(make_settings):
    harness, llm = build(make_settings, phone=FakePhone())

    await harness.send("在吗")

    system = llm.seen[0][0]["content"]
    assert "开机关机" in system


async def test_ability_block_forbids_answering_from_memory(make_settings):
    harness, llm = build(make_settings, phone=FakePhone())

    await harness.send("在吗")

    system = llm.seen[0][0]["content"]
    assert "不要凭记忆" in system
    assert "上一轮开过，不代表现在还开着" in system
    assert "也要再调用 power_on_emulator" in system
