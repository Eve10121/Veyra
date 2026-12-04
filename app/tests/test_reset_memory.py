from __future__ import annotations

from agent_core.session import Conversation, SessionStore

from tests.test_persistence import scratch


def test_reset_clears_summary_in_memory():
    store = SessionStore()
    conv = store.get("private:1")
    conv.add_user("聊过猫")
    conv.summary = "她记得：你们聊过猫"
    conv.save()

    store.reset("private:1")

    assert len(conv) == 0
    assert conv.summary == ""


def test_reset_deletes_file_so_summary_does_not_come_back():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp)
    conv = store.get("private:1")
    conv.add_user("聊过猫")
    conv.summary = "她记得：你们聊过猫"
    conv.save()
    assert list(tmp.glob("*.json"))

    store.reset("private:1")
    assert list(tmp.glob("*.json")) == []

    # 换一个进程重新加载，也读不到旧摘要
    again = SessionStore(persist_dir=tmp)
    restored = again.get("private:1")
    assert len(restored) == 0
    assert restored.summary == ""


def test_clear_keeps_on_change_callback():
    conv = Conversation("k")
    hits: list[int] = []
    conv.on_change = lambda c: hits.append(1)
    conv.turns.append({"role": "user", "content": "hi"})
    conv.summary = "摘要"
    conv.clear()
    assert hits == [1]
