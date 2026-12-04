"""「怎么发消息」的规则到底在哪一层（2026-11-24 查清）。

用户的疑问：同一个她，有的会话分几条发、有的挤在一个气泡里。

结论（三件事，都被下面用例钉住）：

1. 系统提示里的「【怎么发消息】」来自**内核** `agent/persona.py`（只读），
   它的规则是「**一行就是一条消息**」；
2. `agent_setup.compose_system_prompt()` 拼进去的规矩**每轮会被
   `chat_web._apply_persona` 用「人设原文」覆盖掉**——所以别把发消息规则加在那里
   （曾经加过一条「每句之间空一行」，实测对她的输出毫无影响）；
3. 网页端拆气泡必须按同一条规则来（`ui-utils.js` 的 `splitBubbles`：按单换行拆、最多 4 条），
   否则她按换行写、界面挤成一个气泡。
"""

from __future__ import annotations

from agent_core.engine.persona import Persona
from agent_core.engine.tools import Capabilities
from agent_core.config import Settings


def _persona(**overrides) -> Persona:
    return Persona(Settings(api_key="sk-test", **overrides))


def test_kernel_message_block_is_the_source_of_truth():
    """内核那段「一行就是一条消息」才是她真正看到的规则。"""
    block = _persona(multi_message=True, multi_message_max=4).message_block(
        Capabilities(multi_message=True)
    )
    assert "【怎么发消息】" in block
    assert "一行就是一条消息" in block


def test_multi_message_off_hides_the_block():
    """关掉多消息时内核不给她这段提示（那就不该按行拆）。"""
    block = _persona(multi_message=False).message_block(Capabilities(multi_message=False))
    assert block == ""


def test_compose_does_not_carry_a_conflicting_rule():
    """`compose_system_prompt` 里不能再写一套发消息规则（每轮会被覆盖，白费）。"""
    from agent_setup import compose_system_prompt

    text = compose_system_prompt("【角色名字】示例角色\n人设正文", "")
    assert "每句之间空一行" not in text, "这条规则每轮都会被 _apply_persona 覆盖掉，别加"
    assert "【查东西的规矩】" in text, "查东西那套仍然由这里拼（人设文件里没有）"
