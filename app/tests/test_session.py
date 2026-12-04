from __future__ import annotations

from agent_core.session import Conversation, SessionStore


def test_build_messages_starts_with_system():
    conv = Conversation("k")
    conv.add_user("你好")
    conv.add_assistant("你好呀")
    messages = conv.build_messages("人设")
    assert messages[0] == {"role": "system", "content": "人设"}
    assert [m["role"] for m in messages[1:]] == ["user", "assistant"]


def test_no_system_prompt():
    conv = Conversation("k")
    conv.add_user("hi")
    assert conv.build_messages("") == [{"role": "user", "content": "hi"}]


def test_max_turns_limits_history():
    conv = Conversation("k")
    for i in range(10):
        conv.add_user(f"问题{i}")
        conv.add_assistant(f"回答{i}")
    messages = conv.build_messages("sys", max_turns=2)
    body = messages[1:]
    assert len(body) == 4
    assert body[0]["content"] == "问题8"
    assert body[-1]["content"] == "回答9"


def test_char_budget_drops_oldest():
    conv = Conversation("k")
    conv.add_user("a" * 100)
    conv.add_assistant("b" * 100)
    conv.add_user("c" * 100)
    messages = conv.build_messages("sys", max_turns=10, char_budget=250)
    # 只能放下最后一条提问；孤立的 assistant 答案被丢弃
    assert len(messages) == 2
    assert messages[1]["content"] == "c" * 100


def test_starts_with_user_after_trim():
    conv = Conversation("k")
    conv.add_assistant("孤立的回答")
    conv.add_user("问题")
    messages = conv.build_messages("sys", max_turns=10, char_budget=10)
    assert [m["role"] for m in messages] == ["system", "user"]


def test_max_turns_zero_keeps_only_system():
    conv = Conversation("k")
    conv.add_user("hi")
    assert conv.build_messages("sys", max_turns=0) == [{"role": "system", "content": "sys"}]


def test_reset_clears():
    store = SessionStore()
    conv = store.get("x")
    conv.add_user("hi")
    store.reset("x")
    assert len(conv) == 0


def test_store_reuses_same_conversation():
    store = SessionStore()
    assert store.get("x") is store.get("x")
    assert len(store) == 1


def test_prune_idle_sessions():
    store = SessionStore(idle_timeout=10)
    old = store.get("old")
    old.last_active -= 100
    store.get("fresh")
    removed = store.prune()
    assert removed == 1
    assert len(store) == 1
    assert store.get("old") is not old  # 已被清掉，重新创建


def test_max_sessions_evicts_oldest():
    store = SessionStore(max_sessions=2, idle_timeout=10**6)
    old = store.get("old")
    store.get("mid")
    store.get("new")
    store.prune()
    assert len(store) == 2
    assert store.get("old") is not old


def test_empty_store_is_falsy():
    """这不是 bug，是提醒：任何 `x or default` 的写法都会踩坑。"""
    assert not SessionStore()
