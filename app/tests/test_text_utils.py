from __future__ import annotations

from agent_core.text_utils import strip_markdown


def test_strip_markdown_removes_common_syntax():
    raw = "## 标题\n- **重点** 与 `code`\n[链接](https://example.com)"
    cleaned = strip_markdown(raw)
    assert "##" not in cleaned
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert "· 重点 与 code" in cleaned
    assert "链接 https://example.com" in cleaned
