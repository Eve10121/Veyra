"""兜底搜索：不依赖模型网关（2026-11-28）。

为什么有这条测试
----------------
`web_search` 原本只打模型网关的 `/tools/search`。第三方网关（opencode.ai）没有这个端点，
于是 404 → 她收到「搜索失败」→ 干脆不搜 → 凭记忆写论文（用户实际踩到）。

`services/search_fallback.py` 自带两条后端：Bing RSS（XML，稳）→ DuckDuckGo HTML（解析脆一点）。
`PetSearchClient` 在网关失败时自动切过去。

这里钉住：
1. 两个解析器都能从真实形状的样本里抽出 title/url/summary；
2. DuckDuckGo 的跳转链接（`/l/?uddg=...`）要还原成真地址；
3. `search()` 在后端都失败时返回空列表而不是抛异常（上层要能决定怎么报错）；
4. `PetSearchClient` 网关失败 → 用兜底结果；两边都失败 → 抛 SearchError（不能假装成功）。
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from pathlib import Path

import httpx

APP = Path(__file__).resolve().parents[1]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import agent_setup  # noqa: E402
from agent_core.config import Settings  # noqa: E402
from agent_core.websearch import SearchClient, SearchError  # noqa: E402
from services import search_fallback  # noqa: E402

BING_SAMPLE = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
  <item>
    <title>米哈游发了个VLA论文</title>
    <link>https://www.qbitai.com/2026/11/511740.html</link>
    <description>&lt;p&gt;游戏自动化 &amp; 视觉识别的最新进展&lt;/p&gt;</description>
  </item>
  <item>
    <title>Model-based GUI automation</title>
    <link>https://link.springer.com/article/10.1007/s10270-025-01319-9</link>
    <description>GUI automation paper</description>
  </item>
  <item><title>没有链接的条目</title><description>x</description></item>
</channel></rss>"""

DDG_SAMPLE = """
<div class="result">
  <h2 class="result__title">
    <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa%3Fx%3D1&amp;rut=abc">示例 &amp; 标题</a>
  </h2>
  <a class="result__snippet">这是摘要<strong>加粗</strong></a>
</div>"""


def _settings(**overrides) -> Settings:
    return replace(Settings(api_key="sk-test-1234567890"), **overrides)


def test_bing_rss_parser_extracts_items():
    rows = search_fallback.parse_bing_rss(BING_SAMPLE, count=5)
    assert len(rows) == 2, rows                    # 第三条没 link，要丢掉
    assert rows[0]["title"].startswith("米哈游")
    assert rows[0]["url"].startswith("https://www.qbitai.com/")
    assert "视觉识别" in rows[0]["summary"]
    assert rows[0]["site"] == "www.qbitai.com"


def test_ddg_parser_decodes_redirect_and_entities():
    rows = search_fallback.parse_ddg_html(DDG_SAMPLE, count=3)
    assert len(rows) == 1, rows
    assert rows[0]["url"] == "https://example.com/a?x=1", rows[0]["url"]
    assert rows[0]["title"] == "示例 & 标题"
    assert "摘要" in rows[0]["summary"]


def test_search_returns_empty_when_backends_fail():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="nope")

    async def run() -> list[dict]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await search_fallback.search("随便搜", count=3, client=client)

    assert asyncio.run(run()) == []


def test_search_uses_bing_when_available():
    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        assert host == "bing.com" or host.endswith(".bing.com")
        return httpx.Response(200, text=BING_SAMPLE)

    async def run() -> list[dict]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await search_fallback.search("游戏自动化", count=2, client=client)

    rows = asyncio.run(run())
    assert len(rows) == 2, rows


def test_pet_client_falls_back_when_gateway_fails():
    async def gateway_down(self, query, *, count=None):
        raise SearchError("搜索失败（HTTP 404）")

    async def fallback_ok(query, *, count=5, **kwargs):
        return [{"title": "兜底结果", "url": "https://example.com/x", "summary": "", "site": "", "date": "", "score": None}]

    original_gateway = SearchClient.search
    original_fallback = search_fallback.search
    SearchClient.search = gateway_down
    search_fallback.search = fallback_ok
    try:
        client = agent_setup.PetSearchClient(_settings())
        rows = asyncio.run(client.search("明日方舟 自动化"))
    finally:
        SearchClient.search = original_gateway
        search_fallback.search = original_fallback

    assert rows and rows[0]["title"] == "兜底结果"
    assert client.last_backend == "fallback"


def test_pet_client_raises_when_everything_fails():
    async def gateway_down(self, query, *, count=None):
        raise SearchError("搜索失败（HTTP 404）")

    async def fallback_empty(query, *, count=5, **kwargs):
        return []

    original_gateway = SearchClient.search
    original_fallback = search_fallback.search
    SearchClient.search = gateway_down
    search_fallback.search = fallback_empty
    try:
        client = agent_setup.PetSearchClient(_settings())
        try:
            asyncio.run(client.search("随便"))
        except SearchError as exc:
            assert "三条路" in str(exc), str(exc)   # 原生 / 网关 / 抓取 都试过
        else:  # pragma: no cover - 走到这里说明没抛
            raise AssertionError("两条路都挂了还返回成功，会让她以为搜到了")
    finally:
        SearchClient.search = original_gateway
        search_fallback.search = original_fallback
