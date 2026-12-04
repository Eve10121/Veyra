"""纯文本清洗工具（从历史 segments.py 抽离，与渠道无关）。"""

from __future__ import annotations

import re

_MD_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"```[a-zA-Z0-9_+-]*\n?"), ""),
    (re.compile(r"`([^`]*)`"), r"\1"),
    (re.compile(r"\*\*([^*]+)\*\*"), r"\1"),
    (re.compile(r"__([^_]+)__"), r"\1"),
    (re.compile(r"(?m)^#{1,6}\s*"), ""),
    (re.compile(r"(?m)^\s*[-*+]\s+"), "· "),
    (re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)"), r"\1 \2"),
)


def strip_markdown(text: str) -> str:
    """去掉常见 Markdown 记号，返回更适合对话气泡显示的纯文本。"""
    result = text
    for pattern, repl in _MD_RULES:
        result = pattern.sub(repl, result)
    return result.strip()
