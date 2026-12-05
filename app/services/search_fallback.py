"""兜底搜索：不依赖模型网关的自带后端（2026-11-28）。

为什么需要它
------------
Veyra 的 `web_search` 原本直接 POST 到**模型网关**的 `/tools/search`——那是 DeepSeek 的私有约定。
换个第三方网关（opencode.ai 之类）就 404，她于是「搜索失败 → 干脆不搜 → 凭记忆写论文」。
2026-11-28 用户就是这么拿到一篇没有出处的「论文」的。

这个模块把搜索从模型上剥下来：网关不给搜索，就用**公开的搜索结果页**自己抓。
两条后端，先 Bing RSS（结构稳定、是 XML），失败再 DuckDuckGo HTML（解析脆一点）。

输出字段与 `agent_core.websearch.SearchClient` 保持一致：
    {"title", "url", "summary", "site", "date", "score"}
这样上层（agent 的工具层）不用改就能吃。
"""

from __future__ import annotations

import html as html_module
import logging
import re
import urllib.parse
from xml.etree import ElementTree

import httpx

logger = logging.getLogger("services.search_fallback")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BING_RSS = "https://www.bing.com/search?format=rss&count={count}&q={query}"
DDG_HTML = "https://html.duckduckgo.com/html/?q={query}"
MAX_TITLE = 160
MAX_SUMMARY = 240


def _clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def _strip_tags(value: str) -> str:
    return html_module.unescape(re.sub(r"<[^>]+>", "", str(value or "")))


def parse_bing_rss(xml_text: str, count: int = 5) -> list[dict]:
    """Bing 的 `format=rss` 输出：`<item><title><link><description>`。"""
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError:
        return []
    items: list[dict] = []
    for item in root.iter("item"):
        title = _clip(_strip_tags(item.findtext("title") or ""), MAX_TITLE)
        url = (item.findtext("link") or "").strip()
        if not title or not url.startswith("http"):
            continue
        summary = _clip(_strip_tags(item.findtext("description") or ""), MAX_SUMMARY)
        items.append(
            {
                "title": title,
                "url": url,
                "summary": summary,
                "site": urllib.parse.urlsplit(url).netloc,
                "date": "",
                "score": None,
            }
        )
        if len(items) >= count:
            break
    return items


_RESULT_LINK = re.compile(
    r'<a[^>]+class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S
)
_RESULT_SNIPPET = re.compile(
    r'<a[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>', re.S
)


def _clean_ddg_url(url: str) -> str:
    url = html_module.unescape(url)
    if url.startswith("//"):
        url = "https:" + url
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    if (host == "duckduckgo.com" or host.endswith(".duckduckgo.com")) and parsed.path.startswith("/l/"):
        target = urllib.parse.parse_qs(parsed.query).get("uddg")
        if target:
            return urllib.parse.unquote(target[0])
    return url


def parse_ddg_html(page: str, count: int = 5) -> list[dict]:
    """DuckDuckGo 的 HTML 版结果页（重定向链接要解 uddg 参数）。"""
    links = _RESULT_LINK.findall(page or "")
    snippets = _RESULT_SNIPPET.findall(page or "")
    items: list[dict] = []
    for index, (href, title_html) in enumerate(links):
        url = _clean_ddg_url(href)
        title = _clip(_strip_tags(title_html), MAX_TITLE)
        if not title or not url.startswith("http"):
            continue
        summary = _clip(_strip_tags(snippets[index]), MAX_SUMMARY) if index < len(snippets) else ""
        items.append(
            {
                "title": title,
                "url": url,
                "summary": summary,
                "site": urllib.parse.urlsplit(url).netloc,
                "date": "",
                "score": None,
            }
        )
        if len(items) >= count:
            break
    return items


async def _fetch(client: httpx.AsyncClient, url: str) -> str:
    response = await client.get(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
    response.raise_for_status()
    return response.text


async def search(
    query: str,
    *,
    count: int = 5,
    timeout: float = 15.0,
    client: httpx.AsyncClient | None = None,
) -> list[dict]:
    """按 Bing RSS → DuckDuckGo 的顺序试；都失败返回空列表（由调用方决定怎么报错）。"""
    text = str(query or "").strip()
    if not text:
        return []
    count = max(1, int(count or 5))
    owns = client is None
    if client is None:
        client = httpx.AsyncClient(timeout=timeout, follow_redirects=True)

    try:
        try:
            page = await _fetch(client, BING_RSS.format(count=count, query=urllib.parse.quote(text)))
            rows = parse_bing_rss(page, count)
            if rows:
                logger.info("兜底搜索命中 %d 条（Bing RSS）：%s", len(rows), text[:30])
                return rows
        except Exception as exc:  # noqa: BLE001 - 换下一个后端
            logger.info("Bing RSS 没成功（%s），换 DuckDuckGo", exc)

        try:
            page = await _fetch(client, DDG_HTML.format(query=urllib.parse.quote(text)))
            rows = parse_ddg_html(page, count)
            if rows:
                logger.info("兜底搜索命中 %d 条（DuckDuckGo）：%s", len(rows), text[:30])
                return rows
        except Exception as exc:  # noqa: BLE001
            logger.info("DuckDuckGo 也没成功：%s", exc)
        return []
    finally:
        if owns:
            await client.aclose()


__all__ = ["search", "parse_bing_rss", "parse_ddg_html", "BING_RSS", "DDG_HTML"]
