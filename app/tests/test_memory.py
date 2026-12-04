from __future__ import annotations

import asyncio

from agent_core.config import Settings
from agent_core.llm import LLMError
from agent_core.memory import Summarizer
from agent_core.session import Conversation, SessionStore

from tests.support_agent import AgentHarness


class FakeLLM:
    """既能回答聊天，也能回答摘要请求。"""

    def __init__(self) -> None:
        self.calls: list[list[dict[str, str]]] = []
        self.last_usage: dict = {}

    async def chat(self, messages, **kwargs):
        self.calls.append(list(messages))
        system = messages[0]["content"] if messages else ""
        if "长期记忆" in system:
            return "她记得：你们约好周末看电影，她怕黑。"
        return "好的"

    async def chat_raw(self, messages, *, tools=None, **kwargs):
        self.calls.append(list(messages))
        return {"role": "assistant", "content": "好的"}

    async def aclose(self) -> None:
        return None


def make_summarizer(settings: Settings, llm: FakeLLM | None = None) -> tuple[Summarizer, FakeLLM]:
    llm = llm or FakeLLM()
    return Summarizer(llm, settings), llm


async def test_compress_returns_summary(make_settings):
    summarizer, llm = make_summarizer(make_settings())
    turns = [
        {"role": "user", "content": "周末一起看电影吧"},
        {"role": "assistant", "content": "好呀，我怕黑，要白天看"},
    ]
    summary = await summarizer.compress("", turns)
    assert "电影" in summary
    assert len(llm.calls) == 1
    assert "周末一起看电影吧" in llm.calls[0][-1]["content"]


async def test_compress_merges_existing(make_settings):
    summarizer, llm = make_summarizer(make_settings())
    await summarizer.compress("之前聊过猫", [{"role": "user", "content": "新话题"}])
    prompt = llm.calls[0][-1]["content"]
    assert "之前聊过猫" in prompt
    assert "新话题" in prompt


async def test_compress_empty_turns_returns_existing(make_settings):
    summarizer, llm = make_summarizer(make_settings())
    assert await summarizer.compress("旧摘要", []) == "旧摘要"
    assert llm.calls == []


async def test_compress_respects_limit(make_settings):
    class LongLLM(FakeLLM):
        async def chat(self, messages, **kwargs):
            return "很" * 2000

    summarizer, _ = make_summarizer(make_settings(summary_max_chars=100), LongLLM())
    summary = await summarizer.compress("", [{"role": "user", "content": "hi"}])
    assert len(summary) <= 100


async def test_compress_propagates_error(make_settings):
    class BrokenLLM(FakeLLM):
        async def chat(self, messages, **kwargs):
            raise LLMError("模型挂了")

    summarizer, _ = make_summarizer(make_settings(), BrokenLLM())
    try:
        await summarizer.compress("", [{"role": "user", "content": "hi"}])
    except LLMError:
        return
    raise AssertionError("应该抛出 LLMError")


def test_summary_is_injected_into_system_prompt():
    conv = Conversation("k", summary="她记得：你答应周末陪她。")
    conv.add_user("今天干嘛")
    messages = conv.build_messages("你是小柚")
    assert messages[0]["role"] == "system"
    assert "你是小柚" in messages[0]["content"]
    assert "你答应周末陪她" in messages[0]["content"]


def test_summary_only_message_when_no_prompt():
    conv = Conversation("k", summary="记忆内容")
    conv.add_user("hi")
    messages = conv.build_messages("")
    assert messages[0]["content"].startswith("【你记得的事")


def test_summary_survives_persistence():
    from agent_core.session import SessionStore

    from tests.test_persistence import scratch

    tmp = scratch()
    store = SessionStore(persist_dir=tmp)
    conv = store.get("private:1")
    conv.add_user("聊点别的")
    conv.summary = "她记得：你们聊过猫"
    conv.save()

    again = SessionStore(persist_dir=tmp)
    assert again.get("private:1").summary == "她记得：你们聊过猫"


async def test_memory_summarizes_when_window_full(make_settings):
    llm = FakeLLM()
    llm.last_usage = {"prompt_tokens": 900}
    settings = make_settings(
        max_history_turns=40,
        rate_limit_seconds=0,
        memory_summary=True,
        context_window=1000,
        memory_archive_ratio=0.8,
    )
    harness = AgentHarness(settings, llm, sessions=SessionStore())

    for i in range(6):
        await harness.send(f"第{i}句")
        await asyncio.sleep(0)

    await harness.flush_summaries()

    conv = harness.conversation("private:20001")
    assert conv.summary, "窗口满之后应该生成摘要"
    assert len(conv.turns) <= settings.max_history_turns * 2

    # 下一次对话应该能把摘要带进 system 里
    await harness.send("还记得我们聊过什么吗")
    system_text = llm.calls[-1][0]["content"]
    assert "她记得" in system_text


async def test_summary_failure_keeps_history(make_settings):
    class BrokenLLM(FakeLLM):
        async def chat(self, messages, **kwargs):
            if "长期记忆" in messages[0]["content"]:
                raise LLMError("摘要失败")
            return "好的"

    settings = make_settings(
        max_history_turns=40,
        rate_limit_seconds=0,
        memory_summary=True,
        context_window=1000,
        memory_archive_ratio=0.8,
    )
    llm = BrokenLLM()
    llm.last_usage = {"prompt_tokens": 900}
    harness = AgentHarness(settings, llm, sessions=SessionStore())

    for i in range(4):
        await harness.send(f"第{i}句")
        await asyncio.sleep(0)

    await harness.flush_summaries()

    conv = harness.conversation("private:20001")
    assert conv.summary == ""       # 没生成
    assert len(conv.turns) == 8     # 对话还在，没被吞掉
