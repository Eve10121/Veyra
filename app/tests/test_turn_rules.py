"""每轮行为规矩的归属（2026-11-29）。

背景：`TURN_RULES`（查东西的规矩 / 做完怎么收尾）原来只拼在 `build_agent` 的系统提示里，
而 `chat_web._apply_persona()` 每轮都把人设整段换掉，于是这套规则**从没到过模型**。
现在由 `_apply_persona` 每轮追加；这里钉住「谁该带、谁不该带」。

角色扮演会话（人格A / 人格B）故意不带：那两段人设主导才是对的
（见 docs/NEW-SESSION-PROMPT.md 的会话用途说明）。
"""

from __future__ import annotations

import agent_setup


def test_main_session_gets_turn_rules():
    rules = agent_setup.turn_rules_for("web:main", "web:main")
    assert "【查东西的规矩】" in rules
    assert "【做完了怎么收尾】" in rules
    # 表情标记那段已删：它从没生效过，桌宠表情靠 guess_emotion 兜底
    assert "emotion" not in rules


def test_roleplay_sessions_do_not_get_meta_rules():
    for key in ("web:persona-a", "web:1000000002", "web:1712345678"):
        assert agent_setup.turn_rules_for(key, "web:main") == "", key


def test_compose_system_prompt_puts_rules_last():
    text = agent_setup.compose_system_prompt("人设正文", "")
    assert text.startswith("人设正文")
    assert text.rstrip().endswith(agent_setup.TURN_RULES.strip())
    # 空人设也能拼出一条可用的系统提示
    assert agent_setup.compose_system_prompt("", "") == agent_setup.TURN_RULES.strip()
