r"""归档标记（`archived`）：旧轮退出模型上下文，但**留在聊天记录里**。

2026-11-19 用户要求：压摘要不能把对话从页面上抹掉，只是不发给模型。
所以 `TurnSummaryMemory` 改成打标记，`Conversation` 这边要保证三件事：

- `build_messages()` 跳过它们（否则摘要白压，还白花钱）；
- 落盘/读回标记不能丢（丢了下次启动它们又回到上下文里）；
- 兜底的 `_trim` 与落盘裁剪只动归档的，**绝不删还在上下文里的轮**。
"""

from __future__ import annotations

from agent_core.session import Conversation


def _conv(pairs: int = 3) -> Conversation:
    conv = Conversation(key="web:main")
    for i in range(pairs):
        conv.add_user(f"问{i}")
        conv.add_assistant(f"答{i}")
    return conv


def test_mark_archived_exits_context_but_stays_in_history():
    conv = _conv(3)  # 6 条
    assert conv.mark_archived(list(conv.turns)[:2]) == 2

    assert len(conv.turns) == 6, "聊天记录一条都不能少"
    assert len(conv.live_turns) == 4
    assert conv.archived_count == 2

    messages = conv.build_messages("sys")
    joined = "\n".join(item["content"] for item in messages)
    assert "问0" not in joined and "答0" not in joined, "归档的轮不该再发给模型"
    assert "问1" in joined


def test_mark_archived_is_idempotent():
    conv = _conv(2)
    conv.mark_archived(list(conv.turns)[:2])
    stamp = conv.turns[0]["archived_at"]
    assert conv.mark_archived(list(conv.turns)[:2]) == 0, "同一批不该被标两次（时间戳会漂）"
    assert conv.turns[0]["archived_at"] == stamp


def test_archived_flag_survives_roundtrip():
    conv = _conv(2)
    conv.mark_archived(list(conv.turns)[:2])

    again = Conversation.from_dict(conv.to_dict())
    assert again.turns[0].get("archived") is True
    assert again.archived_count == 2
    assert again.live_turns[0]["content"] == "问1"
    # 读回之后也不能把归档的重新发出去
    body = again.build_messages("sys")[1:]
    assert [item["content"] for item in body] == ["问1", "答1"]


def test_trim_drops_archived_before_live():
    conv = Conversation(key="k")  # max_turns=0：先攒出 20 条，别被兜底提前吃掉
    for i in range(10):
        conv.add_user(f"问{i}")
        conv.add_assistant(f"答{i}")
    conv.mark_archived(list(conv.turns)[:10])
    assert len(conv.turns) == 20

    conv.max_turns = 2  # hard_limit = 2*2+10 = 14，从这里开始兜底生效
    conv.add_user("再问一句")  # 触发 _trim：先丢归档的 7 条
    assert len(conv.turns) == 14
    assert len(conv.live_turns) == 11, "上下文里的轮次一个都不能被 _trim 吃掉"
    assert conv.archived_count == 3


def test_to_dict_caps_archived_but_never_live():
    conv = _conv(5)  # 10 条
    conv.mark_archived(list(conv.turns)[:6])

    data = conv.to_dict(max_archived=2)
    archived = [turn for turn in data["turns"] if turn.get("archived")]
    live = [turn for turn in data["turns"] if not turn.get("archived")]
    assert len(archived) == 2, "落盘时只留最近的 2 条归档记录"
    assert len(live) == 4, "上下文轮次一条都不能少"
    assert live[-1]["content"] == "答4"


def test_clear_removes_archived_too():
    conv = _conv(2)
    conv.mark_archived(list(conv.turns)[:2])
    conv.clear()
    assert len(conv.turns) == 0
    assert conv.archived_count == 0
