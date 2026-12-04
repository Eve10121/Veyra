"""联网搜索：调 DeepSeek 的 Search 接口。

不是聊天模型自带的能力——模型本身不知道今天发生了什么，
所以要单独给它一个"查一次"的工具，把搜到的东西塞回上下文。
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from .config import Settings

logger = logging.getLogger("agent_core.search")

SEARCH_URL = "/tools/search"
FETCH_URL = "/tools/fetch"


class SearchError(RuntimeError):
    """搜索失败，message 可以直接给用户看。"""


class SearchClient:
    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self._client = client
        self._owns = client is None

    def endpoint(self) -> str:
        """搜索服务地址：搜索专用 → 摘要那套 → 聊天那套。

        2026-11-24：聊天换成 opencode 网关后，它的 base_url 下**没有** `/tools/search`
        （实测 `/v1/tools/search`、`/tools/search` 全 404），而她一直拿聊天的
        base_url/key 去搜，于是每次都「接口报错」。DeepSeek 官方那套是有的
        （`/v1/tools/search` 返回 200），所以这里允许单独指、并按回退顺序取。
        """
        return (
            str(getattr(self.settings, "search_base_url", "") or "")
            or str(getattr(self.settings, "summary_base_url", "") or "")
            or str(self.settings.base_url or "")
        ).rstrip("/")

    def token(self) -> str:
        return (
            str(getattr(self.settings, "search_api_key", "") or "")
            or str(getattr(self.settings, "summary_api_key", "") or "")
            or str(self.settings.api_key or "")
        )

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=10.0),
                headers={
                    "Authorization": f"Bearer {self.token()}",
                    "Content-Type": "application/json",
                },
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns:
            await self._client.aclose()
            self._client = None

    def url_for(self, tail: str) -> str:
        """base + 版本前缀 + 尾部路径。

        有的服务 base 本身就以 `/v1` 结尾（DeepSeek 官方、opencode 网关都是），
        有的不带（`https://api.deepseek.com`）。以前尾部写死 `/v1/tools/search`，
        碰到带 `/v1` 的 base 就成了 `/v1/v1/...` → 404（2026-11-24 的实际故障）。
        """
        base = self.endpoint()
        prefix = "" if base.endswith("/v1") else "/v1"
        return base + prefix + tail

    async def _post(self, path: str, body: dict[str, Any]) -> dict:
        client = await self._http()
        url = self.url_for(path)
        try:
            response = await client.post(url, json=body)
        except httpx.HTTPError as exc:
            raise SearchError(f"连不上搜索服务：{exc}") from exc

        if response.status_code == 402:
            raise SearchError("账户余额不足，搜不了")
        if response.status_code == 429:
            raise SearchError("搜索太频繁了，等一下再试")
        if response.status_code >= 400:
            detail = ""
            try:
                detail = str((response.json().get("error") or {}).get("message") or "")
            except ValueError:
                pass
            raise SearchError(f"搜索失败（HTTP {response.status_code}）{detail}")
        try:
            return response.json()
        except ValueError as exc:
            raise SearchError("搜索返回的不是 JSON") from exc

    async def search(self, query: str, *, count: int | None = None) -> list[dict]:
        text = (query or "").strip()
        if not text:
            raise SearchError("搜索词是空的")
        data = await self._post(
            SEARCH_URL,
            {
                "query": text[:128],
                "count": count or self.settings.search_count,
                "need_content": False,
            },
        )
        results = data.get("results") or []
        out: list[dict] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            url = str(item.get("url") or "").strip()
            if not title or not url:
                continue
            out.append(
                {
                    "title": title,
                    "url": url,
                    "summary": str(item.get("summary") or item.get("snippet") or "").strip(),
                    "site": str(item.get("site_name") or "").strip(),
                    "date": str(item.get("date") or "")[:10],
                    "score": item.get("rerank_score"),
                }
            )
        return out

    async def fetch(self, url: str) -> dict:
        page = await self._post(FETCH_URL, {"url": url})
        return {
            "title": str(page.get("title") or ""),
            "content": str(page.get("content") or ""),
        }


_CJK = re.compile(r"[\u4e00-\u9fff]")
# 网页 UI 碎片，看着像话其实没信息
_NOISE = ("你看到的", "网友报告", "点击", "查看更多", "展开", "登录", "广告")


def _pick_line(text: str, *, min_cjk: int = 6, limit: int = 80) -> str:
    """从网页摘要里挑一行像人话的。

    搜索结果经常是正文碎片（`01:`、`...`、UI 按钮），直接截断存下来等于没存。
    优先挑带数字/单位的那行（天气、价格、比分这类最有用）。
    """
    units = ("℃", "度", "%", "元", "美元", "USD", "级", "分", "米", "km")
    loose: list[str] = []
    facts: list[str] = []
    for raw in str(text or "").replace("\r", "").split("\n"):
        line = " ".join(raw.split())
        if not line:
            continue
        if line.startswith(("...", "…", "·", "-", "#")):
            continue
        if line.endswith(("：", ":")):
            continue
        if any(word in line for word in _NOISE):
            continue
        has_number = any(ch.isdigit() for ch in line)
        looks_like_value = has_number and len(line) <= 40 and any(u in line for u in units)
        if len(_CJK.findall(line)) < min_cjk and not looks_like_value:
            continue
        loose.append(line[:limit])
        if looks_like_value:
            facts.append(line[:limit])
    if facts:
        return facts[0]
    return loose[0] if loose else ""


def digest_of(results: list[dict], *, per: int = 80, limit: int = 200) -> str:
    """把搜索结果压成一句话，存进资料本用。"""
    parts: list[str] = []
    for item in results[:2]:
        line = _pick_line(item.get("summary") or "")
        if not line:
            # 摘要里挑不出像话的，就退回标题——总比存一堆乱码强
            line = " ".join(str(item.get("title") or "").split())[:per]
        if line:
            parts.append(line)
    return "；".join(parts)[:limit]


def format_page(title: str, content: str, *, limit: int = 2000) -> str:
    text = " ".join((content or "").split())
    if not text:
        return "页面打开了，但没抓到正文（可能要登录，或者内容是动态加载的）。"
    head = f"《{title}》\n" if title else ""
    return f"{head}正文节选：\n{text[:limit]}"


def format_results(
    results: list[dict], *, limit: int = 3, snippet: int = 300
) -> str:
    """把搜索结果排成人能读的样子。limit 跟 SEARCH_COUNT 对齐，别搜 5 条只给 3 条。"""
    if not results:
        return "搜了，但没搜到相关的东西。"
    lines = ["搜到这些（按相关度排序）："]
    for index, item in enumerate(results[: max(1, limit)], 1):
        meta = "｜".join(part for part in (item.get("site"), item.get("date")) if part)
        lines.append(f"{index}. {item['title']}" + (f"（{meta}）" if meta else ""))
        summary = (item.get("summary") or "").strip()
        if summary:
            lines.append(f"   {summary[:snippet]}")
        lines.append(f"   {item['url']}")
    lines.append("回答时用自己的话说，不要把链接堆给对方；除非对方要出处。")
    return "\n".join(lines)
