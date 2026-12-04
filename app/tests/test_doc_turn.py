"""文档附件在聊天记录里的显示（2026-11-28）。

为什么有这条测试
----------------
发文档时 `routes_chat.send` 会把正文拼进用户消息，**模型要靠它读内容**，
所以会话里存的就是全文。但聊天记录也读同一个字段 —— 不折叠的话，
刷新页面会把整篇 Word 正文摊在对话里（用户实测：一刷新，模板全文糊满屏）。

`services/doc_turn.py` 负责把「用户的话 + 【附件：名】正文…」折叠回：
「用户的话 + 📄 名（N 字）」。这里钉住三条：
1. 没有附件的普通消息，一个字都不能变；
2. 一段正文 → 一行摘要，摘要带字数；
3. 多份附件各自一行，顺序不乱。
"""

from __future__ import annotations

import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from services import doc_turn  # noqa: E402


def test_plain_message_is_untouched():
    assert doc_turn.display_for("帮我看看这个") == "帮我看看这个"
    assert doc_turn.has_doc_block("帮我看看这个") is False


def test_doc_body_becomes_one_chip_line():
    content = "按模板写一篇\n\n【附件：小论文模板.doc】\n第一段正文\n第二段正文"
    shown = doc_turn.display_for(content)
    assert shown.startswith("按模板写一篇"), shown
    assert "小论文模板.doc" in shown
    assert "第一段正文" not in shown, shown
    assert "（" in shown and "字）" in shown


def test_multiple_attachments_each_get_a_line():
    content = (
        "参考这两份\n\n"
        "【附件：模板.doc】\n模板正文内容\n\n"
        "【附件：要求.pdf】\n要求正文内容"
    )
    shown = doc_turn.display_for(content)
    lines = shown.splitlines()
    assert lines[0] == "参考这两份"
    assert "模板.doc" in lines[1]
    assert "要求.pdf" in lines[2]
    assert "模板正文内容" not in shown
    assert "要求正文内容" not in shown


def test_split_content_keeps_the_users_own_words():
    prefix, blocks = doc_turn.split_content("原话\n\n【附件：a.txt】\n正文")
    assert prefix == "原话"
    assert blocks == [("a.txt", "正文")]
