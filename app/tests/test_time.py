from __future__ import annotations

import re

from agent_core.session import SessionStore

from tests.support_agent import AgentHarness, FakeLLM

TIME_RE = re.compile(r"（现在是 \d{4}年\d{1,2}月\d{1,2}日 星期[一二三四五六日] \d{2}:\d{2}，[^）]+）")


def build(make_settings, llm, **overrides):
    settings = make_settings(rate_limit_seconds=0, **overrides)
    return AgentHarness(settings, llm)


async def test_time_skipped_for_ordinary_chat(make_settings):
    llm = FakeLLM("好")
    harness = build(make_settings, llm, time_aware=True)

    await harness.send("今天天气挺好的")

    assert "现在是" not in llm.seen[0][-1]["content"]


async def test_time_added_for_meals(make_settings):
    for text in ("晚饭吃什么", "刚吃完早饭", "午饭还没着落"):
        llm = FakeLLM("好")
        harness = build(make_settings, llm, time_aware=True)

        await harness.send(text)

        assert "现在是" in llm.seen[0][-1]["content"], text


async def test_time_added_for_time_questions(make_settings):
    for text in ("你知道现在是什么时候吗", "几点了呀", "现在是几点"):
        llm = FakeLLM("好")
        harness = build(make_settings, llm, time_aware=True)

        await harness.send(text)

        assert "现在是" in llm.seen[0][-1]["content"], text


async def test_time_added_for_daily_activities(make_settings):
    for text in ("我在上课", "刚下班", "今天加班到死", "早八好困", "准备睡觉了"):
        llm = FakeLLM("好")
        harness = build(make_settings, llm, time_aware=True)

        await harness.send(text)

        assert "现在是" in llm.seen[0][-1]["content"], text


async def test_custom_keywords_replace_defaults(make_settings):
    llm = FakeLLM("好")
    harness = build(
        make_settings, llm, time_aware=True, time_keywords=("加班",)
    )

    await harness.send("晚饭吃啥")

    assert "现在是" not in llm.seen[0][-1]["content"]


async def test_current_time_is_appended(make_settings):
    llm = FakeLLM("好")
    harness = build(make_settings, llm, time_aware=True)

    await harness.send("现在几点了")

    content = llm.seen[0][-1]["content"]
    assert "现在是" in content
    assert TIME_RE.search(content), content


async def test_time_is_not_stored_in_history(make_settings):
    llm = FakeLLM("好")
    store = SessionStore()
    settings = make_settings(rate_limit_seconds=0)
    harness = AgentHarness(settings, llm, sessions=store)

    await harness.send("现在几点了")

    turns = store.get("private:20001").turns
    assert turns[0]["content"] == "现在几点了"
    assert "现在是" not in turns[0]["content"]


async def test_time_can_be_disabled(make_settings):
    llm = FakeLLM("好")
    harness = build(make_settings, llm, time_aware=False)

    await harness.send("现在几点了")

    assert "现在是" not in llm.seen[0][-1]["content"]


async def test_time_comes_after_owner_prefix(make_settings):
    llm = FakeLLM("好")
    harness = build(make_settings, llm, owner_qqs=("10001",), time_aware=True)

    await harness.send("几点了", session_key="private:10001")

    content = llm.seen[0][-1]["content"]
    assert content.startswith("【饲养员】几点了")
    assert "现在是" in content
