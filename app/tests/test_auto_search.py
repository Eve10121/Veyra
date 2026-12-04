from __future__ import annotations

from tests.support_agent import AgentHarness


class Result(dict):
    pass


class FakeSearch:
    """记录搜索词，返回固定结果。"""

    def __init__(self, results=None, error=None) -> None:
        self.queries: list[str] = []
        self.results = results if results is not None else [
            {
                "title": "今天天气",
                "url": "https://example.com/weather",
                "summary": "北京今天晴，最高 20 度",
                "site": "示例站",
                "date": "2026-10-22",
            }
        ]
        self.error = error

    async def search(self, query, **kwargs):
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.results

    async def fetch(self, url):
        return {"title": "页面", "content": "正文内容"}


class ChatOnlyLLM:
    def __init__(self, reply="今天晴，二十度") -> None:
        self.reply = reply
        self.chat_calls = 0
        self.raw_calls = 0
        self.seen: list = []

    async def chat(self, messages, **kwargs):
        self.chat_calls += 1
        self.seen.append(list(messages))
        return self.reply

    async def chat_raw(self, messages, *, tools=None, **kwargs):
        self.raw_calls += 1
        self.seen.append(list(messages))
        return {"role": "assistant", "content": "我查一下"}


def build(make_settings, llm, search):
    settings = make_settings(
        rate_limit_seconds=0,
        time_aware=False,
        search_tool=True,
        search_count=5,
    )
    return AgentHarness(settings, llm, search=search)


# —— 自动搜索 ——


async def test_explicit_ask_searches_without_model(make_settings):
    """说「帮我查一下」时，系统直接搜，不等模型决定。"""
    search = FakeSearch()
    llm = ChatOnlyLLM()
    harness = build(make_settings, llm, search)

    await harness.send("帮我查一下今天天气")

    assert search.queries == ["今天天气"]
    assert llm.raw_calls == 0, "不该再走工具循环"
    assert llm.chat_calls == 1


async def test_search_results_reach_the_model(make_settings):
    search = FakeSearch()
    llm = ChatOnlyLLM()
    harness = build(make_settings, llm, search)

    await harness.send("搜一下北京天气")

    joined = " ".join(str(m.get("content")) for m in llm.seen[-1])
    assert "北京今天晴" in joined
    assert "不要再调用 web_search" in joined


async def test_search_query_strips_filler(make_settings):
    search = FakeSearch()
    harness = build(make_settings, ChatOnlyLLM(), search)

    assert harness.agent.pre.search_query("帮我查一下今天天气") == "今天天气"
    assert harness.agent.pre.search_query("搜一下 openai 新模型") == "openai 新模型"


async def test_empty_results_are_reported(make_settings):
    search = FakeSearch(results=[])
    llm = ChatOnlyLLM()
    harness = build(make_settings, llm, search)

    await harness.send("查一下不存在的东西")

    joined = " ".join(str(m.get("content")) for m in llm.seen[-1])
    assert "一条都没搜到" in joined


async def test_search_error_is_reported(make_settings):
    from agent_core.websearch import SearchError

    search = FakeSearch(error=SearchError("账户余额不足，搜不了"))
    llm = ChatOnlyLLM()
    harness = build(make_settings, llm, search)

    await harness.send("搜一下今天的新闻")

    joined = " ".join(str(m.get("content")) for m in llm.seen[-1])
    assert "没搜成" in joined
    assert "余额不足" in joined


async def test_plain_chat_does_not_search(make_settings):
    search = FakeSearch()
    harness = build(make_settings, ChatOnlyLLM(), search)

    await harness.send("今天吃什么")

    assert search.queries == []


async def test_search_is_recorded_in_history(make_settings):
    search = FakeSearch()
    harness = build(make_settings, ChatOnlyLLM(), search)

    await harness.send("搜一下北京天气")

    conv = harness.conversation()
    assert any(a["tool"] == "web_search" for a in conv.actions)


# —— 条数对齐 ——


def test_format_results_respects_limit():
    from agent_core.websearch import format_results

    items = [
        {"title": f"标题{i}", "url": f"https://x/{i}", "summary": "摘要"} for i in range(6)
    ]
    text = format_results(items, limit=5)
    assert "标题4" in text
    assert "标题5" not in text


def test_search_query_strips_pronoun(make_settings):
    """「你查一下某省甲市的天气」→ 搜索词不该带「你」。"""
    harness = build(make_settings, ChatOnlyLLM(), FakeSearch())

    assert harness.agent.pre.search_query("你查一下某省甲市的天气") == "某省甲市的天气"
    assert harness.agent.pre.search_query("请你查下明天的油价") == "明天的油价"
    assert harness.agent.pre.search_query("能不能帮我搜一下台风路径") == "台风路径"


# —— 资料本压缩 ——


def test_digest_prefers_value_line():
    from agent_core.websearch import digest_of

    results = [
        {
            "title": "【甲市天气】",
            "summary": "01:\n... 甲市\n大多数网友报告的天气状况是:多云,你看到的天空是：\n18.8 ℃\n17℃",
        }
    ]
    digest = digest_of(results)
    assert "18.8" in digest


def test_digest_skips_ui_noise():
    from agent_core.websearch import digest_of

    results = [
        {
            "title": "某页面",
            "summary": "你看到的天空是：\n点击查看更多\n这家公司今天发布了新模型，参数提升一倍。",
        }
    ]
    digest = digest_of(results)
    assert "点击" not in digest
    assert "发布" in digest


def test_digest_falls_back_to_title():
    from agent_core.websearch import digest_of

    results = [{"title": "比特币价格", "summary": ""}]
    assert digest_of(results) == "比特币价格"


def test_web_search_feeds_as_many_as_configured(make_settings):
    from agent_core.websearch import format_results

    items = [
        {"title": f"标题{i}", "url": f"https://x/{i}", "summary": "摘要"} for i in range(6)
    ]
    assert format_results(items, limit=6).count("标题") == 6
