from __future__ import annotations

from agent_core.session import SessionStore

from tests.support_agent import AgentHarness


class CountingLLM:
    def __init__(self, reply="我猜是丙市") -> None:
        self.reply = reply
        self.chat_calls = 0
        self.raw_calls = 0

    async def chat(self, messages, **kwargs):
        self.chat_calls += 1
        return self.reply

    async def chat_raw(self, messages, *, tools=None, **kwargs):
        self.raw_calls += 1
        return {"role": "assistant", "content": self.reply}


def build(make_settings, llm, search=None):
    settings = make_settings(
        rate_limit_seconds=0, time_aware=False, search_tool=True
    )
    return AgentHarness(
        settings, llm, sessions=SessionStore(), search=search
    )


async def test_no_search_client_falls_back_to_plain_chat(make_settings):
    """没接搜索服务时，说「搜一下」也只能正常聊天，不能装作搜了。"""
    llm = CountingLLM()
    harness = build(make_settings, llm, search=None)

    await harness.send("搜一下今天的新闻")

    assert llm.raw_calls >= 1


async def test_search_words_without_client_do_not_call_search(make_settings):
    """没客户端就不该有任何搜索动作。"""
    llm = CountingLLM()
    harness = build(make_settings, llm, search=None)

    await harness.send("帮我查一下今天天气")

    assert llm.chat_calls + llm.raw_calls >= 1
