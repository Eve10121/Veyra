from __future__ import annotations

from pathlib import Path

from agent_core import skill
from agent_core.engine.context import time_text

from tests.support_agent import AgentHarness, FakeLLM, make_stimulus

SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills"


class _ClockHost:
    @staticmethod
    def _time_text() -> str:
        return time_text()


def build(make_settings, **overrides):
    overrides.setdefault("time_aware", False)
    skill.load(SKILLS_DIR)
    settings = make_settings(rate_limit_seconds=0, **overrides)
    llm = FakeLLM("好")
    harness = AgentHarness(settings, llm, host=_ClockHost())
    return harness, llm


def test_time_tool_is_offered(make_settings):
    harness, _ = build(make_settings, time_tool=True)
    names = [t["function"]["name"] for t in harness.tools.schemas(make_stimulus(text="几点了"))]
    assert "get_time" in names


def test_time_tool_can_be_disabled(make_settings):
    harness, _ = build(make_settings, time_tool=False)
    names = [t["function"]["name"] for t in harness.tools.schemas(make_stimulus(text="几点了"))]
    assert "get_time" not in names


async def test_get_time_tool_returns_real_clock(make_settings):
    harness, _ = build(make_settings)
    stim = make_stimulus(text="几点了")

    note, image, want_send = await harness.tools.run(
        {"function": {"name": "get_time", "arguments": "{}"}}, stim
    )

    assert "现在是" in note
    assert image is None
    assert want_send is False
    assert "星期" in note


async def test_time_text_uses_day_period(make_settings):
    text = time_text()
    assert "20" in text  # 年份
    assert "星期" in text
    assert any(word in text for word in ("凌晨", "早上", "上午", "中午", "下午", "晚上", "深夜"))
