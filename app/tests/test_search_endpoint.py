"""搜索接口的地址/密钥回退顺序（2026-11-24）。

背景：搜索一直复用聊天的 `base_url` / `api_key`。聊天换成 opencode 网关后，
那个网关下没有 `/tools/search`（实测 404），于是她每次都「接口报错」。
现在允许单独配 `search_base_url` / `search_api_key`，并按「搜索 → 摘要 → 聊天」回退。
"""

from __future__ import annotations

from dataclasses import replace

from agent_core.config import Settings
from agent_core.websearch import SearchClient


def _settings(**overrides) -> Settings:
    return replace(Settings(api_key="chat-key"), **overrides)


def test_dedicated_search_endpoint_wins():
    """单独配了搜索接口就用它（连密钥也独立）。"""
    settings = _settings(
        search_base_url="https://search.example.com/v1",
        search_api_key="search-key",
        summary_base_url="https://api.deepseek.com/v1",
        summary_api_key="summary-key",
    )
    client = SearchClient(settings)
    assert client.endpoint() == "https://search.example.com/v1"
    assert client.token() == "search-key"


def test_falls_back_to_summary_then_chat():
    """没单独配就退到摘要那套；摘要也没配才用聊天那套。"""
    summary = _settings(
        summary_base_url="https://api.deepseek.com/v1",
        summary_api_key="summary-key",
    )
    client = SearchClient(summary)
    assert client.endpoint() == "https://api.deepseek.com/v1"
    assert client.token() == "summary-key"

    plain = _settings()
    chat = SearchClient(plain)
    assert chat.endpoint() == plain.base_url.rstrip("/")
    assert chat.token() == plain.api_key


def test_endpoint_has_no_trailing_slash():
    """结尾斜杠要去掉，否则拼出来是 `//v1/tools/search`。"""
    settings = _settings(search_base_url="https://api.deepseek.com/v1/")
    assert SearchClient(settings).endpoint() == "https://api.deepseek.com/v1"


def test_url_does_not_double_v1():
    """base 自带 /v1 时不能再加一次（这才是 2026-11-24 那次 404 的真原因）。"""
    with_v1 = SearchClient(_settings(search_base_url="https://api.deepseek.com/v1"))
    assert with_v1.url_for("/tools/search") == "https://api.deepseek.com/v1/tools/search"

    without_v1 = SearchClient(_settings(search_base_url="https://api.deepseek.com"))
    assert without_v1.url_for("/tools/search") == "https://api.deepseek.com/v1/tools/search"

    # 换成没有搜索接口的网关时，路径至少是干净的（不是 /v1/v1/...），404 才是真 404
    opencode = SearchClient(_settings(search_base_url="https://opencode.ai/inference/go/openai/v1"))
    assert opencode.url_for("/tools/search") == "https://opencode.ai/inference/go/openai/v1/tools/search"
