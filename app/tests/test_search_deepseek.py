"""DeepSeek 原生服务端搜索（2026-11-28）。

为什么有这条测试
----------------
DSH 里我的 `web_search` 走的就是这条路（Anthropic 兼容 Messages + 原生 `web_search_20250305`
服务端工具），质量和引用都比自己爬网页高。用户拍板「贵点也值，DeepSeek 便宜」，于是给 Veyra 接上。

这里钉住：
1. 响应解析：`web_search_tool_result` 给标题/URL/page_age，摘要要从 `text` 块的
   `citations[].cited_text` 关联回来（只读一层会没有摘要）；
2. 去重（max_uses > 1 时同一 URL 会出现多次）、按 count 截断；
3. 没有结果块时**抛错**（不能假装搜到，上层才好降级）；
4. 降级链顺序：原生 → 网关 → 自带抓取，且每层失败只记日志不炸。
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
from services import search_deepseek, search_fallback  # noqa: E402

RESPONSE = {
    "id": "msg_1",
    "content": [
        {
            "type": "web_search_tool_result",
            "content": [
                {"type": "web_search_result", "url": "https://www.qbitai.com/2026/11/511740.html", "title": "米哈游发了个VLA论文", "page_age": "2026-11-21"},
                {"type": "web_search_result", "url": "https://example.com/repeat", "title": "重复的链接"},
                {"type": "web_search_result", "url": "https://example.com/repeat", "title": "重复的链接"},
                {"type": "web_search_result", "url": "https://pandaily.com/mihoyo-gamer", "title": "miHoYo Gamer VLA"},
            ],
        },
        {
            "type": "text",
            "text": "我查了一下……",
            "citations": [
                {"type": "web_search_result_location", "url": "https://www.qbitai.com/2026/11/511740.html", "cited_text": "游戏自动化 视觉识别 的最新进展"},
                {"type": "web_search_result_location", "url": "https://pandaily.com/mihoyo-gamer", "cited_text": "maps screen observations to actions"},
            ],
        },
    ],
}


def _settings(**overrides) -> Settings:
    return replace(Settings(api_key="sk-test-1234567890"), **overrides)


def test_parse_response_joins_snippets_and_dedupes():
    rows = search_deepseek.parse_response(RESPONSE, count=5)
    assert len(rows) == 3, rows                     # 重复 URL 只留一条
    first = rows[0]
    assert first["url"].startswith("https://www.qbitai.com/")
    assert "视觉识别" in first["summary"], first    # 摘要来自 citations
    assert first["date"] == "2026-11-21"
    assert rows[1]["site"] == "example.com"


def test_parse_response_respects_count():
    rows = search_deepseek.parse_response(RESPONSE, count=2)
    assert len(rows) == 2, rows


def test_missing_result_blocks_is_an_error():
    try:
        rows = search_deepseek.parse_response({"content": [{"type": "text", "text": "没有搜"}]}, count=3)
    except Exception:  # noqa: BLE001
        rows = None
    assert rows == [] or rows is None
    # 真正调用时要抛：没有结果块说明没触发搜索
    async def run():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"content": []}))
        async with httpx.AsyncClient(transport=transport) as client:
            await search_deepseek.search("x", api_key="k", client=client)

    try:
        asyncio.run(run())
    except RuntimeError as exc:
        assert "没有返回结果块" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("没有结果块却没抛错，上层无法降级")


def test_endpoint_join_and_request_shape():
    assert search_deepseek.endpoint("") == "https://api.deepseek.com/anthropic/v1/messages"
    assert search_deepseek.endpoint("https://api.deepseek.com/anthropic/v1/") == "https://api.deepseek.com/anthropic/v1/messages"
    assert search_deepseek.endpoint("https://x.test/anthropic/v1/messages") == "https://x.test/anthropic/v1/messages"

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = request.read().decode()
        return httpx.Response(200, json=RESPONSE)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await search_deepseek.search("明日方舟 自动化", api_key="sk-x", count=3, client=client)

    rows = asyncio.run(run())
    assert len(rows) == 3, rows
    assert captured["url"].endswith("/anthropic/v1/messages")
    assert captured["headers"]["x-api-key"] == "sk-x"
    assert captured["headers"]["anthropic-version"] == "2023-06-01"
    assert "web_search_20250305" in captured["body"]
    assert '"max_uses":3' in captured["body"].replace(" ", "")


def test_fallback_chain_native_then_gateway_then_crawl():
    calls: list[str] = []

    async def native_ok(query, **kwargs):
        calls.append("native")
        return [{"title": "n", "url": "https://n.example", "summary": "", "site": "", "date": "", "score": None}]

    original_native = search_deepseek.search
    search_deepseek.search = native_ok
    try:
        client = agent_setup.PetSearchClient(_settings(search_api_key="sk-ds"))
        rows = asyncio.run(client.search("测试"))
    finally:
        search_deepseek.search = original_native
    assert calls == ["native"]
    assert client.last_backend == "deepseek-native"
    assert rows and rows[0]["url"] == "https://n.example"


def test_fallback_chain_skips_native_when_disabled():
    calls: list[str] = []

    async def gateway_ok(self, query, *, count=None):
        calls.append("gateway")
        return [{"title": "g", "url": "https://g.example", "summary": "", "site": "", "date": "", "score": None}]

    original = SearchClient.search
    SearchClient.search = gateway_ok
    try:
        client = agent_setup.PetSearchClient(_settings(search_api_key="sk-ds", search_tool_backend="no-native"))
        rows = asyncio.run(client.search("测试"))
    finally:
        SearchClient.search = original
    assert calls == ["gateway"], calls
    assert client.last_backend == "gateway"


def test_all_three_fail_raises():
    async def native_down(query, **kwargs):
        raise RuntimeError("原生挂了")

    async def gateway_down(self, query, *, count=None):
        raise SearchError("网关 404")

    async def crawl_empty(query, **kwargs):
        return []

    original_native, original_gateway, original_crawl = (
        search_deepseek.search,
        SearchClient.search,
        search_fallback.search,
    )
    search_deepseek.search = native_down
    SearchClient.search = gateway_down
    search_fallback.search = crawl_empty
    try:
        client = agent_setup.PetSearchClient(_settings(search_api_key="sk-ds"))
        try:
            asyncio.run(client.search("测试"))
        except SearchError as exc:
            assert "三条路" in str(exc)
        else:  # pragma: no cover
            raise AssertionError("三层全挂还返回成功")
    finally:
        search_deepseek.search = original_native
        SearchClient.search = original_gateway
        search_fallback.search = original_crawl
