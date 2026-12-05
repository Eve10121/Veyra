"""顶栏默认名字：老格式【角色名字】和 markdown 档案里的「姓名：」都要能读出来。"""

from __future__ import annotations

from chat_web import bot_name


class _Settings:
    def __init__(self, text: str) -> None:
        self.system_prompt = text


def test_old_bracket_format():
    assert bot_name(_Settings("【角色名字】示例助手\n【核心性格】温顺")) == "示例助手"


def test_markdown_archive_format():
    text = "# Veyra 人设档案\n\n- 姓名：Veyra\n- 身份：智能游戏自动化助手 AI\n"
    assert bot_name(_Settings(text)) == "Veyra"


def test_markdown_ascii_colon_and_indent():
    assert bot_name(_Settings("  * 姓名: 小鱼\n- 其他")) == "小鱼"


def test_markdown_alias_prefix():
    text = "* 代号 / 姓名：Veyra（叫 Veyra、小 V 或专属昵称都行，无异议响应）\n* 身份：桌面伙伴\n"
    assert bot_name(_Settings(text)) == "Veyra"


def test_fallback_when_missing():
    assert bot_name(_Settings("没有人设")) == "Veyra"
    assert bot_name(_Settings("")) == "Veyra"
