r"""本地知识库只读模型工具：`kb_search` 与 `kb_read`。

注册为内置 ExtensionRuntime（`risk="safe"`、`chat_safe=True`），
纯聊天模式与工作模式均可使用；当当前人格下没有启用的知识库时，
`ExtToolRegistry._visible` 自动隐藏这两个工具。
"""

from __future__ import annotations

import logging
from typing import Any

from services import kb_index
from services import memory_profile
from services.extensions import ExtensionRuntime, ExtensionTool

logger = logging.getLogger("kb_tools")

KB_TOOL_NAMES = frozenset({"kb_search", "kb_read"})

ENV_PROMPT = (
    "当工具列表中有 `kb_search` 与 `kb_read` 时，代表用户挂载了本地知识库或笔记目录。"
    "回答涉及用户笔记、资料库、本地文档的问题时，优先调用 `kb_search` 检索，"
    "回答时注明出处文件名（以及章节标题）；若命中的片段被截断需要看上下文，再调用 `kb_read`。"
    "如果没搜到相关内容，如实告知用户，不要编造。"
)


def _format_search_results(query: str, hits: list[dict[str, Any]]) -> str:
    if not hits:
        return f"在本地知识库里没有搜到与「{query}」相关的内容，请如实说明，不要编造。"
    lines = [f"在本地知识库里找到 {len(hits)} 条相关内容："]
    for idx, hit in enumerate(hits, start=1):
        kb_name = hit.get("kb_name") or hit.get("kb_id") or ""
        rel_path = hit.get("rel_path") or ""
        heading = str(hit.get("heading") or "").strip()
        chunk_idx = int(hit.get("chunk_index") or 0)
        loc = f"{kb_name} / {rel_path}" + (f" § {heading}" if heading else "")
        snippet = str(hit.get("content") or "").strip()
        if len(snippet) > 420:
            snippet = snippet[:420].rstrip() + "…"
        snippet = snippet.replace("\n", "\n   ")
        lines.append(f"{idx}. [{loc}]（chunk #{chunk_idx}，kb={hit.get('kb_id', '')}）\n   {snippet}")
    return "\n".join(lines)


def _format_read_result(res: dict[str, Any]) -> str:
    if not res.get("ok"):
        return f"读取知识库失败：{res.get('error') or '未知原因'}"
    header = f"[{res.get('kb_name', '')} / {res.get('rel_path', '')}]（共 {res.get('total_chunks', 0)} 片）"
    return f"{header}\n{res.get('text', '')}"


def _parse_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def active_runtimes(settings=None) -> list[ExtensionRuntime]:
    """构造内置知识库只读工具 Runtime，供 `build_agent` 挂入 `ExtToolRegistry`。"""

    async def _kb_search(query: str = "", kb: str = "", limit: Any = 5) -> str:
        cleaned = str(query or "").strip()
        if not cleaned:
            return "请提供要检索的关键词或问题（query）。"
        scope = memory_profile.active_key()
        lim = max(1, min(10, _parse_int(limit, 5)))
        hits = await kb_index.search_kb_async(
            cleaned,
            kb_id=str(kb or "").strip(),
            scope=scope,
            limit=lim,
            settings=settings,
        )
        return _format_search_results(cleaned, hits)

    async def _kb_read(kb: str = "", path: str = "", around_chunk: Any = 0) -> str:
        kb_ref = str(kb or "").strip()
        rel_path = str(path or "").strip()
        if not kb_ref or not rel_path:
            return "请同时提供知识库 ID/名称（kb）与文件相对路径（path）。"
        scope = memory_profile.active_key()
        res = kb_index.read_kb_chunks(
            kb_ref,
            rel_path,
            around_chunk=_parse_int(around_chunk, 0),
            scope=scope,
        )
        return _format_read_result(res)

    tools = [
        ExtensionTool(
            ext="knowledge_base",
            name="kb_search",
            description="在用户挂载的本地只读知识库/笔记文件夹中检索相关段落，返回带出处文件名、章节标题与切片编号的摘要。",
            parameters={
                "query": "要检索的关键词、短语或自然语言问题",
                "kb": "可选：限定在某个知识库 ID 或名称内检索，留空则检索当前人格可见的全部知识库",
                "limit": "可选：最多返回条数（1-10，默认 5）",
            },
            required=["query"],
            handler=_kb_search,
            risk="safe",
        ),
        ExtensionTool(
            ext="knowledge_base",
            name="kb_read",
            description="按知识库与相对路径读取指定切片附近的连续正文（最多 3 片、约 2500 字），用于查看 kb_search 被截断的前后文。",
            parameters={
                "kb": "知识库 ID 或名称（来自 kb_search 返回结果）",
                "path": "文件相对路径（来自 kb_search 返回结果，只允许已索引文件）",
                "around_chunk": "可选：目标切片编号（整数，默认 0）",
            },
            required=["kb", "path"],
            handler=_kb_read,
            risk="safe",
        ),
    ]

    return [
        ExtensionRuntime(
            name="knowledge_base",
            version="builtin",
            description="本地只读知识库检索（kb_search / kb_read）",
            env_prompt=ENV_PROMPT,
            chat_safe=True,
            hide_tools=[],
            tools=tools,
        )
    ]


__all__ = ["ENV_PROMPT", "KB_TOOL_NAMES", "active_runtimes"]
