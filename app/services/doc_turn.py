"""把「带文档附件的用户消息」在聊天记录里显示成摘要（2026-11-28）。

为什么需要它
------------
发文档时，模型要看到正文，所以 `routes_chat.send` 把消息拼成：

    用户的话

    【附件：小论文模板.doc】
    ……整篇正文……

这条内容会存进会话（`turns[i]["content"]`）——模型读上下文要用它，没问题。
但**聊天记录也读同一个字段**：刷新页面后，整篇 Word 正文就摊在对话里了
（2026-11-28 用户实测：一刷新，模板全文糊在屏幕上）。

所以显示层要单独算一遍：把每个附件块折叠成 `📄 文件名（N 字）`，
正文留给模型、摘要留给眼睛。
"""

from __future__ import annotations

import re

ATTACH_HEAD = "【附件："
_BLOCK = re.compile(r"【附件：([^】\n]+)】\n?([\s\S]*?)(?=\n*【附件：|\Z)")


def has_doc_block(content: str) -> bool:
    return ATTACH_HEAD in str(content or "")


def split_content(content: str) -> tuple[str, list[tuple[str, str]]]:
    """拆成 (用户自己说的话, [(文件名, 正文), ...])。"""
    text = str(content or "")
    matches = list(_BLOCK.finditer(text))
    if not matches:
        return text.strip(), []
    prefix = text[: matches[0].start()].strip()
    blocks = [(match.group(1).strip(), match.group(2).strip()) for match in matches]
    return prefix, blocks


def display_for(content: str) -> str:
    """聊天记录里该显示成什么样：原话 + 每份附件一行摘要。"""
    text = str(content or "")
    if not has_doc_block(text):
        return text
    prefix, blocks = split_content(text)
    if not blocks:
        return text
    chips = [f"📄 {name}（{len(body)} 字）" for name, body in blocks]
    return "\n".join(part for part in [prefix, *chips] if part).strip() or "[附件]"


__all__ = ["ATTACH_HEAD", "display_for", "has_doc_block", "split_content"]
