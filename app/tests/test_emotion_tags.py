"""情绪标记（2026-11-29 全局启用）：规则文本、排位、清洗、兜底。

背景：这套 `[[emotion:…]]` 规则以前只拼在 `build_agent` 的系统提示里，而
`chat_web._apply_persona()` 每轮都换掉人设 —— 等于从没到过模型（日志里 13 次表情
全部来自关键词兜底）。现在全局启用，并且固定排在系统提示最后一段。
"""

from __future__ import annotations

from types import SimpleNamespace

import agent_setup
from agent_core.engine.persona import Persona
from agent_core.engine.tools import Capabilities
from services import session_repair


def _fake_settings():
    return SimpleNamespace(
        system_prompt="人设正文",
        multi_message_max=3,
        owner_qqs=(),
        owner_name="",
        owner_title="",
    )


def test_rule_mentions_all_five_tags():
    rules = agent_setup.emotion_rules()
    for tag in ("happy", "shy", "sad", "angry", "excited"):
        assert tag in rules, tag
    assert "[[emotion:" in rules


def test_rules_are_wrapped_to_the_very_end():
    """内核的拼图块是追加在人设后面的，情绪规则必须包在它们之后。"""
    persona = agent_setup.wrap_system_prompt(Persona(_fake_settings()), agent_setup.emotion_rules())
    caps = Capabilities(has_search=True, multi_message=True, time_tool=True, vision_enabled=True)
    text = persona.system_prompt(caps)
    assert text.endswith(agent_setup.emotion_rules().strip())
    assert text.index("【关于上网】") < text.index("【情绪标记】")


def test_split_emotion_strips_and_understands_sad():
    emotion, cleaned = session_repair.split_emotion("有点想哭。[[emotion:sad]]")
    assert emotion == "sad"
    assert cleaned == "有点想哭。"
    # 不认识的值：剥掉但不触发
    emotion, cleaned = session_repair.split_emotion("嗯。[[emotion:neutral]]")
    assert emotion == ""
    assert cleaned == "嗯。"


def test_guess_emotion_has_sad_fallback():
    assert session_repair.guess_emotion("今天有点难过，不太想说话") == "sad"


def test_strip_emotion_cleans_history_text():
    """历史里存的是模型原文（带标记），渲染前要洗干净。"""
    assert session_repair.strip_emotion("在的，你说。[[emotion:happy]]") == "在的，你说。"
    assert session_repair.strip_emotion("没有标记的句子") == "没有标记的句子"
    cleaned = session_repair.strip_emotion("开头 [[emotion:shy]] 中间")
    assert "emotion" not in cleaned
