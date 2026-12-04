"""用 DeepSeek 的原生服务端搜索（Anthropic 兼容 Messages + web_search_20250305）。

为什么这么做
------------
DSH 里我的 `web_search` 就是这么实现的（包 `@deepseek-ai/dsh-web-search-deepseek`）：
不是自己爬网页，而是让 DeepSeek 的模型带着 Anthropic 原生搜索工具跑一轮，
服务端搜完返回带引用的结构化结果。质量比自己抓 Bing/DDG 高得多。

2026-11-28 用户拍板：贵一点也值，DeepSeek 便宜。于是给 Veyra 也接上。

链路（`PetSearchClient` 里按顺序试）：
    1. 这个模块（DeepSeek 原生搜索，质量最高，按次计费）
    2. 模型网关的 /tools/search（DeepSeek 私有 API，按次）
    3. services/search_fallback.py（Bing RSS → DuckDuckGo，免费）

请求长这样（照抄 DSH 那份实现）：
    POST https://api.deepseek.com/anthropic/v1/messages
    x-api-key: <DeepSeek key>
    anthropic-version: 2023-06-01
    {
      "model": "deepseek-v4-flash",
      "max_tokens": 4096,
      "thinking": {"type": "disabled"},
      "messages": [{"role": "user", "content": [{"type": "text", "text": "Perform a web search for the query: ..."}]}],
      "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}]
    }

响应里 `web_search_tool_result` 块给标题/URL/page_age；摘要来自 text 块里的
`citations[].cited_text`（按 url 关联）。两层都要读，只读一层会没有摘要。
"""

from __future__ import annotations

import logging

import httpx

logger = logging.getLogger("services.search_deepseek")

DEFAULT_BASE_URL = "https://api.deepseek.com/anthropic/v1"
DEFAULT_MODEL = "deepseek-v4-flash"
API_VERSION = "2023-06-01"
MAX_TOKENS = 4096
MAX_SUMMARY = 240


def endpoint(base_url: str = "") -> str:
    base = (base_url or DEFAULT_BASE_URL).rstrip("/")
    if base.endswith("/messages"):
        return base
    return base + "/messages"


def _clip(text: str, limit: int = MAX_SUMMARY) -> str:
    body = " ".join(str(text or "").split())
    return body[:limit] + ("…" if len(body) > limit else "")


def _snippets(blocks: list[dict]) -> dict[str, str]:
    """摘要来自 text 块的 citations（`web_search_result` 本身不带正文）。"""
    found: dict[str, str] = {}
    for block in blocks:
        if block.get("type") != "text":
            continue
        for cite in block.get("citations") or []:
            if not isinstance(cite, dict):
                continue
            url = str(cite.get("url") or "")
            text = str(cite.get("cited_text") or "")
            if url and text and url not in found:
                found[url] = text
    return found


def parse_response(payload: dict, count: int = 5) -> list[dict]:
    """把 Anthropic Messages 响应变成搜索结果列表（去重 + 摘要关联）。"""
    blocks = [block for block in (payload.get("content") or []) if isinstance(block, dict)]
    result_blocks = [b for b in blocks if b.get("type") == "web_search_tool_result"]
    if not result_blocks:
        return []
    snippets = _snippets(blocks)
    rows: list[dict] = []
    seen: set[str] = set()
    for block in result_blocks:
        for item in block.get("content") or []:
            if not isinstance(item, dict):
                continue
            if item.get("type") != "web_search_result":
                continue
            url = str(item.get("url") or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            title = _clip(str(item.get("title") or "") or url, 160)
            page_age = str(item.get("page_age") or "")
            rows.append(
                {
                    "title": title,
                    "url": url,
                    "summary": _clip(snippets.get(url, "")),
                    "site": httpx.URL(url).host or "",
                    "date": page_age[:10],
                    "score": None,
                }
            )
            if len(rows) >= count:
                return rows
    return rows


async def search(
    query: str,
    *,
    api_key: str,
    base_url: str = "",
    model: str = "",
    count: int = 5,
    timeout: float = 45.0,
    client: httpx.AsyncClient | None = None,
) -> list[dict]:
    """调 DeepSeek 原生搜索。失败抛 RuntimeError（由上层决定要不要降级）。"""
    text = str(query or "").strip()
    if not text:
        return []
    if not api_key:
        raise RuntimeError("没配 DeepSeek key（search_api_key），原生搜索用不了")

    body = {
        "model": model or DEFAULT_MODEL,
        "max_tokens": MAX_TOKENS,
        "thinking": {"type": "disabled"},
        "messages": [
            {
                "role": "user",
                "content": [{"type": "text", "text": f"Perform a web search for the query: {text[:512]}"}],
            }
        ],
        "tools": [
            {
                "type": "web_search_20250305",
                "name": "web_search",
                "max_uses": max(1, min(8, int(count or 5))),
            }
        ],
    }
    headers = {
        "content-type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": API_VERSION,
        "user-agent": "veyra-docgen-search/0.1",
    }

    owns = client is None
    if client is None:
        client = httpx.AsyncClient(timeout=timeout)
    try:
        response = await client.post(endpoint(base_url), json=body, headers=headers)
        if response.status_code >= 400:
            detail = ""
            try:
                payload = response.json()
                detail = str((payload.get("error") or {}).get("message") or payload.get("message") or "")
            except ValueError:
                detail = response.text[:160]
            raise RuntimeError(f"原生搜索失败（HTTP {response.status_code}）{detail}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError(f"原生搜索返回的不是 JSON：{exc}") from exc
        rows = parse_response(payload, count)
        if not rows:
            raise RuntimeError("原生搜索没有返回结果块（可能没触发 web_search）")
        return rows
    finally:
        if owns:
            await client.aclose()


__all__ = ["search", "parse_response", "endpoint", "DEFAULT_BASE_URL", "DEFAULT_MODEL"]
