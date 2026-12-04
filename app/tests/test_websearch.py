from __future__ import annotations

import httpx

from agent_core.websearch import SearchClient, SearchError, format_results

from tests.support import raises
from tests.support_agent import AgentHarness, FakeLLM, make_stimulus

RESULTS = {
    "results": [
        {
            "title": "DeepSeek V4 发布",
            "url": "https://example.com/a",
            "summary": "DeepSeek 发布了 V4，支持工具调用。",
            "site_name": "Example",
            "date": "2026-10-20T00:00:00+00:00",
            "rerank_score": 2.4,
        },
        {
            "title": "没有链接的条目",
            "url": "",
            "summary": "应该被过滤掉",
        },
    ]
}


def handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "tools/search" in url:
        return httpx.Response(200, json=RESULTS)
    if "tools/fetch" in url:
        return httpx.Response(200, json={"title": "页面", "content": "# 正文"})
    return httpx.Response(404)


def build_client(make_settings, http_handler=handler, **overrides):
    settings = make_settings(api_key="sk-test", **overrides)
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(http_handler),
        headers={"Authorization": "Bearer sk-test", "Content-Type": "application/json"},
    )
    return SearchClient(settings, client=http), http


async def test_search_parses_results(make_settings):
    client, http = build_client(make_settings)
    results = await client.search("DeepSeek V4")
    await http.aclose()

    assert len(results) == 1
    assert results[0]["title"] == "DeepSeek V4 发布"
    assert results[0]["date"] == "2026-10-20"


async def test_search_rejects_empty_query(make_settings):
    client, http = build_client(make_settings)
    with raises(SearchError):
        await client.search("   ")
    await http.aclose()


async def test_payment_required_is_reported(make_settings):
    def paywall(request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"error": {"message": "balance"}})

    client, http = build_client(make_settings, paywall)
    with raises(SearchError) as info:
        await client.search("x")
    await http.aclose()
    assert "余额" in str(info.value)


async def test_rate_limit_is_reported(make_settings):
    def limited(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    client, http = build_client(make_settings, limited)
    with raises(SearchError) as info:
        await client.search("x")
    await http.aclose()
    assert "频繁" in str(info.value)


def test_format_results_lists_sources():
    text = format_results(
        [
            {
                "title": "标题一",
                "url": "https://a",
                "summary": "摘要一",
                "site": "站点",
                "date": "2026-10-20",
            }
        ]
    )
    assert "标题一" in text
    assert "https://a" in text
    assert "摘要一" in text


def test_format_empty_is_honest():
    assert "没搜到" in format_results([])


def build_harness(make_settings, search=None):
    settings = make_settings(
        rate_limit_seconds=0, time_aware=False
    )
    return (
        AgentHarness(
            settings,
            FakeLLM("好"),
            search=search,
        ),
        settings,
    )


def test_search_tool_is_offered(make_settings):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    harness, _ = build_harness(make_settings, search=SearchClient(make_settings(api_key="k"), client=client))
    names = [t["function"]["name"] for t in harness.tools.schemas(make_stimulus(text="今天发生啥了"))]
    assert "web_search" in names


def test_search_tool_hidden_when_no_client(make_settings):
    harness, _ = build_harness(make_settings, search=None)
    names = [t["function"]["name"] for t in harness.tools.schemas(make_stimulus(text="今天发生啥了"))]
    assert "web_search" not in names


async def test_web_search_tool_returns_formatted(make_settings):
    client, http = build_client(make_settings)
    harness, _ = build_harness(make_settings, search=client)

    stim = make_stimulus(text="搜一下")
    note, image, send = await harness.tools.run(
        {"function": {"name": "web_search", "arguments": '{"query": "DeepSeek V4"}'}},
        stim,
    )
    await http.aclose()

    assert "DeepSeek V4 发布" in note
    assert image is None and send is False


async def test_fetch_page_tool_reads_content(make_settings):
    client, http = build_client(make_settings)
    harness, _ = build_harness(make_settings, search=client)

    stim = make_stimulus(text="看看这个")
    note, image, send = await harness.tools.run(
        {"function": {"name": "fetch_page", "arguments": '{"url": "https://example.com/a"}'}},
        stim,
    )
    await http.aclose()

    assert "正文节选" in note
    assert image is None and send is False


async def test_fetch_page_rejects_non_url(make_settings):
    client, http = build_client(make_settings)
    harness, _ = build_harness(make_settings, search=client)

    stim = make_stimulus(text="看看这个")
    note, _, _ = await harness.tools.run(
        {"function": {"name": "fetch_page", "arguments": '{"url": "不是网址"}'}},
        stim,
    )
    await http.aclose()

    assert "不是一个网页地址" in note


async def test_fetch_page_reports_error(make_settings):
    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    client, http = build_client(make_settings, broken)
    harness, _ = build_harness(make_settings, search=client)

    stim = make_stimulus(text="看看这个")
    note, _, _ = await harness.tools.run(
        {"function": {"name": "fetch_page", "arguments": '{"url": "https://example.com/x"}'}},
        stim,
    )
    await http.aclose()

    assert "没抓成" in note


def test_format_page_truncates_and_handles_empty():
    from agent_core.websearch import format_page

    text = format_page("标题", "正文 " * 2000)
    assert text.startswith("《标题》")
    assert len(text) < 2200
    assert "没抓到正文" in format_page("", "")


async def test_system_prompt_tells_her_to_search(make_settings):
    client, http = build_client(make_settings)
    harness, _ = build_harness(make_settings, search=client)

    system = harness.persona.system_prompt(harness.tools.capabilities())
    await http.aclose()

    assert "【关于上网】" in system
    assert "先调用 web_search" in system
    assert "以搜到的为准" in system


def test_search_block_absent_without_client(make_settings):
    harness, _ = build_harness(make_settings, search=None)
    assert "【关于上网】" not in harness.persona.system_prompt(harness.tools.capabilities())


async def test_web_search_tool_reports_error(make_settings):
    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    client, http = build_client(make_settings, broken)
    harness, _ = build_harness(make_settings, search=client)

    stim = make_stimulus(text="搜一下")
    note, _, _ = await harness.tools.run(
        {"function": {"name": "web_search", "arguments": '{"query": "x"}'}},
        stim,
    )
    await http.aclose()

    assert "没搜成" in note
