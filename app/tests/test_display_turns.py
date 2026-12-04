"""只显示的轮次（display_only）：桌面任务补在对话里的记录。

- 进历史、进页面、能删；
- **不进模型上下文**（build_messages 整条跳过），免得上一单拖着下一单；
- 落盘/读回之后标记还在。
"""

from __future__ import annotations

from agent_core.session import Conversation


def _conv() -> Conversation:
    conv = Conversation(key="web:main")
    conv.add_user("你好")
    conv.add_assistant("在的")
    return conv


def test_display_turn_is_not_sent_to_model():
    conv = _conv()
    conv.add_display("user", "帮我打开浏览器")
    conv.add_display("assistant", "打开了，页面停在首页")
    messages = conv.build_messages("你是 Veyra")
    roles = [item["role"] for item in messages]
    assert roles == ["system", "user", "assistant"]
    joined = "\n".join(item["content"] for item in messages)
    assert "打开浏览器" not in joined


def test_display_turn_shows_up_in_history_order():
    conv = _conv()
    conv.add_display("user", "帮我打开浏览器")
    conv.add_display("assistant", "打开了")
    assert len(conv.turns) == 4
    assert conv.turns[-2]["display_only"] is True
    assert conv.turns[-2]["role"] == "user"
    assert conv.turns[-1]["role"] == "assistant"


def test_display_flag_survives_roundtrip():
    conv = _conv()
    conv.add_display("user", "帮我打开浏览器")
    again = Conversation.from_dict(conv.to_dict())
    assert again.turns[-1].get("display_only") is True
    assert again.build_messages("x")[-1]["content"] == "在的"


def test_normal_turns_have_no_flag():
    conv = _conv()
    assert all("display_only" not in turn for turn in conv.turns)


def test_display_turn_can_carry_images():
    conv = _conv()
    conv.add_display("assistant", "截图如上", images=[{"id": "abc123"}])
    assert conv.turns[-1]["images"] == [{"id": "abc123"}]
    again = Conversation.from_dict(conv.to_dict())
    assert again.turns[-1]["images"] == [{"id": "abc123"}]
    assert again.turns[-1]["display_only"] is True
