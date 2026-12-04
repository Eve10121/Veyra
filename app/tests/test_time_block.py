from __future__ import annotations

from tests.support_agent import AgentHarness, FakeLLM


def build(make_settings, **overrides):
    overrides.setdefault("time_aware", False)
    settings = make_settings(rate_limit_seconds=0, **overrides)
    return AgentHarness(settings, FakeLLM("好"))


async def test_system_prompt_tells_her_to_check_time(make_settings):
    harness = build(make_settings, time_tool=True)

    await harness.send("在吗")

    system = harness.persona.system_prompt(harness.tools.capabilities())
    assert "【关于时间】" in system
    assert "先调用 get_time" in system
    assert "上课" in system


async def test_time_block_separates_clock_from_phone(make_settings):
    harness = build(make_settings, time_tool=True)

    system = harness.persona.system_prompt(harness.tools.capabilities())
    assert "和手机没有任何关系" in system
    assert "不要拿「看不到屏幕」当理由" in system


async def test_time_block_absent_when_tool_disabled(make_settings):
    harness = build(make_settings, time_tool=False)
    assert "【关于时间】" not in harness.persona.system_prompt(harness.tools.capabilities())
