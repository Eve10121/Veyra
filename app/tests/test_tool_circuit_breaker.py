"""通用工具同回合熔断护栏（2026-12-18）。"""

from __future__ import annotations

import asyncio
import json

from agent_core.engine.tool_breaker import (
    SAME_ARGS_MESSAGE,
    TOOL_TOTAL_MESSAGE,
    ToolCircuitBreaker,
    canonical_args,
)
from services.chat_bridge import step_failed
from tests.support import make_settings
from tests.support_agent import AgentHarness, make_stimulus


def _call(name: str, args: dict):
    return {"id": f"call_{name}", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


def test_same_tool_same_args_two_consecutive_failures_trip_breaker():
    breaker = ToolCircuitBreaker(is_failure=step_failed)
    call = _call("web_search", {"query": "天气"})
    assert breaker.check(call) == ""
    breaker.record(call, "失败：网络不可用")
    assert breaker.check(call) == ""
    breaker.record(call, "失败：网络不可用")
    assert breaker.check(call) == SAME_ARGS_MESSAGE
    assert "相同参数连续失败 2 次" in SAME_ARGS_MESSAGE
    assert "该工具已以相同参数连续失败 2 次，已触发防循环熔断；请勿再次重复调用，直接向用户说明失败原因或换一种排查思路。" == SAME_ARGS_MESSAGE


def test_success_resets_same_args_consecutive_counter():
    breaker = ToolCircuitBreaker(is_failure=step_failed)
    call = _call("web_search", {"query": "天气"})
    breaker.record(call, "失败：超时")
    breaker.record(call, "已完成")
    breaker.record(call, "失败：超时")
    assert breaker.check(call) == ""


def test_changed_args_accumulate_four_failures_then_trip_same_tool():
    breaker = ToolCircuitBreaker(is_failure=step_failed)
    for idx in range(4):
        call = _call("fetch_page", {"url": f"https://example.com/{idx}"})
        assert breaker.check(call) == ""
        breaker.record(call, f"出错：第 {idx} 次失败")
    fifth = _call("fetch_page", {"url": "https://example.com/5"})
    assert breaker.check(fifth) == TOOL_TOTAL_MESSAGE
    assert "累计失败 4 次" in TOOL_TOTAL_MESSAGE


def test_canonical_args_ignores_key_order_and_whitespace():
    assert canonical_args('{"b": 1, "a": 2}') == canonical_args('{"a":2,"b":1}')


def test_tool_breaker_blocks_third_call_and_resets_on_new_turn():
    class _ScriptLLM:
        def __init__(self, replies):
            self.replies = list(replies)
            self.calls = []

        async def chat_raw(self, messages, *, tools=None, **kwargs):
            self.calls.append(list(messages))
            if self.replies:
                return self.replies.pop(0)
            return {"role": "assistant", "content": "好了"}

        async def chat(self, messages, **kwargs):
            return "好了"

    call = _call("web_search", {"query": "同一句"})
    llm = _ScriptLLM(
        [
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "assistant", "content": "我直接说明失败原因"},
        ]
    )
    settings = make_settings(rate_limit_seconds=0, tool_rounds=6)
    harness = AgentHarness(settings, llm)
    executed = []

    async def fake_run(call_arg, stim, conversation=None):
        executed.append(call_arg)
        return ("失败：搜索接口不可用", None, False)

    harness.tools.run = fake_run
    blocked_steps = []
    harness.agent.on_tool_blocked = lambda name, msg: blocked_steps.append((name, msg))
    reply = asyncio.run(harness.agent.turn(make_stimulus("查一下天气"), harness.channel, harness.conversation()))
    assert len(executed) == 2, f"第三次应被熔断不执行底层工具：{len(executed)}"
    assert blocked_steps == [("web_search", SAME_ARGS_MESSAGE)], "熔断必须通过钩子记录可见错误步骤"
    tool_notes = [
        m.get("content")
        for message in llm.calls
        for m in message
        if isinstance(m, dict) and m.get("role") == "tool"
    ]
    assert SAME_ARGS_MESSAGE in tool_notes
    assert reply.text == "我直接说明失败原因"

    # 新回合：熔断状态随回合重建，同样的调用可以重新执行
    llm2 = _ScriptLLM(
        [
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "assistant", "content": "重试完成"},
        ]
    )
    harness2 = AgentHarness(settings, llm2)
    executed2 = []

    async def fake_run2(call_arg, stim, conversation=None):
        executed2.append(call_arg)
        return ("失败：搜索接口不可用", None, False)

    harness2.tools.run = fake_run2
    asyncio.run(harness2.agent.turn(make_stimulus("再查一下"), harness2.channel, harness2.conversation()))
    assert len(executed2) == 1
