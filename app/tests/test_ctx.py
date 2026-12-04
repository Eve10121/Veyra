from __future__ import annotations

from tests.support_agent import AgentHarness, FakeLLM


def build(make_settings, llm=None, **overrides):
    overrides.setdefault("time_aware", False)
    settings = make_settings(rate_limit_seconds=0, **overrides)
    return AgentHarness(settings, llm or FakeLLM("好"))


def test_over_token_budget_uses_recorded_prompt_tokens(make_settings):
    harness = build(
        make_settings, context_window=10000, memory_archive_ratio=0.8, memory_summary=True
    )
    harness.memory.prompt_tokens["private:20001"] = 7000
    assert harness.memory.over_token_budget("private:20001") is False

    harness.memory.prompt_tokens["private:20001"] = 8500
    assert harness.memory.over_token_budget("private:20001") is True


def test_over_token_budget_is_false_before_any_call(make_settings):
    harness = build(
        make_settings, context_window=128000, memory_archive_ratio=0.8, memory_summary=True
    )
    assert harness.memory.over_token_budget("private:20001") is False


async def test_turn_respects_max_history_turns(make_settings):
    llm = FakeLLM("好")
    harness = build(make_settings, llm, max_history_turns=2)
    conv = harness.conversation("private:20001")
    for i in range(5):
        conv.add_user(f"第{i}句")
        conv.add_assistant(f"回{i}")

    await harness.send("最新一句")

    # system + 最近 2 轮（4 条）+ 当前 user = 6 条
    sent = llm.seen[0]
    contents = [m["content"] for m in sent[1:]]
    assert "第0句" not in contents
    assert "第3句" in contents
    assert "第4句" in contents
    assert contents[-1] == "最新一句"


async def test_turn_respects_history_char_budget(make_settings):
    llm = FakeLLM("好")
    harness = build(make_settings, llm, max_history_turns=20, history_char_budget=50)
    conv = harness.conversation("private:20001")
    conv.add_user("旧" * 40)
    conv.add_assistant("答" * 40)
    conv.add_user("新句")
    conv.add_assistant("新答")

    await harness.send("现在")

    contents = [m["content"] for m in llm.seen[0][1:]]
    assert "旧" * 40 not in contents
    assert "新句" in contents
    assert contents[-1] == "现在"
