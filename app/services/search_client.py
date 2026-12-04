"""三层联网搜索客户端与启动自检（DeepSeek 原生 → 模型网关 → Bing/DDG 兜底）。"""

from __future__ import annotations

import asyncio
import logging

from agent_core.websearch import SearchClient, SearchError
from services import search_deepseek
from services import search_fallback
from services.prompt_rules import clean_search_query

logger = logging.getLogger("agent_setup")


class PetSearchClient(SearchClient):
    """发请求前清洗查询词，并在主接口不可用时依次走 DeepSeek 原生与自带抓取兜底。"""

    def __init__(self, settings, *, name: str = "", **kwargs) -> None:
        super().__init__(settings, **kwargs)
        self._name = name
        self.last_backend = ""  # 最近一次成功用的是哪条路（自检/日志用）

    def _native_key(self) -> str:
        return (
            str(getattr(self.settings, "search_api_key", "") or "")
            or str(getattr(self.settings, "summary_api_key", "") or "")
        )

    async def search(self, query: str, *, count: int | None = None):
        cleaned = clean_search_query(query, self._name)
        if cleaned != str(query or "").strip():
            logger.info("搜索词清洗：%r → %r", query, cleaned)

        # 第一层：DeepSeek 原生服务端搜索（质量最高，按次计费）
        if str(getattr(self.settings, "search_tool_backend", "auto") or "auto") != "no-native":
            key = self._native_key()
            if key:
                try:
                    rows = await search_deepseek.search(
                        cleaned,
                        api_key=key,
                        base_url=str(getattr(self.settings, "search_tool_base_url", "") or ""),
                        model=str(getattr(self.settings, "search_tool_model", "") or ""),
                        count=count or 5,
                    )
                    if rows:
                        self.last_backend = "deepseek-native"
                        return rows
                except Exception as exc:  # noqa: BLE001 - 换下一层
                    logger.warning("原生搜索不可用（%s），改用网关搜索", exc)

        # 第二层：模型网关 /tools/search
        try:
            rows = await super().search(cleaned, count=count)
            self.last_backend = "gateway"
            return rows
        except Exception as exc:  # noqa: BLE001 - 主接口不可用就换兜底
            logger.warning("主搜索接口不可用（%s），改用自带后端兜底", exc)

        # 第三层：自带抓取（Bing RSS → DuckDuckGo），免费保底
        rows = await search_fallback.search(cleaned, count=count or 5)
        if rows:
            self.last_backend = "fallback"
            return rows
        raise SearchError(f"搜索失败：三条路都不通（查询：{cleaned}）")


def probe_search(settings, *, timeout: float = 20.0) -> None:
    """启动时体检一次搜索（异步线程里跑，不拖慢启动）。"""
    import threading

    def run() -> None:
        client = PetSearchClient(settings)
        try:
            rows = asyncio.run(asyncio.wait_for(client.search("今天 新闻", count=1), timeout))
            where = {
                "deepseek-native": "DeepSeek 原生服务端搜索",
                "gateway": "模型网关 /tools/search",
                "fallback": "自带后端（Bing/DDG）",
            }.get(client.last_backend, client.last_backend or "未知")
            logger.info(
                "搜索自检：%s → 可用（返回 %d 条，走的是%s）",
                client.url_for("/tools/search"),
                len(rows),
                where,
            )
        except Exception as exc:  # noqa: BLE001 - 体检失败不能影响启动
            logger.warning(
                "搜索自检失败：%s → %s。两条路都不通：web_search 现在用不了，"
                "写论文/报告前要如实告诉用户「我搜不了」，不要凭记忆编。",
                client.url_for("/tools/search"),
                exc,
            )
        finally:
            try:
                asyncio.run(client.aclose())
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=run, name="search-probe", daemon=True).start()
