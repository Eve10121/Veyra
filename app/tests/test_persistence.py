from __future__ import annotations

import itertools
import json
import os
import tempfile
import time
from pathlib import Path

from agent_core.session import Conversation, SessionStore
from tests.support import test_tmp_root

_counter = itertools.count()
_RUN_ID = f"{os.getpid()}-{int(time.time() * 1000)}"


def scratch() -> Path:
    """每个用例一个独立目录，不做删除（Windows 沙箱下清理常被拒绝）。"""
    base = test_tmp_root() / "agent_core-tests"
    path = base / _RUN_ID / f"case{next(_counter)}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def test_persist_roundtrip():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp)
    conv = store.get("private:20001")
    conv.add_user("你好")
    conv.add_assistant("你好呀")

    again = SessionStore(persist_dir=tmp)
    restored = again.get("private:20001")
    assert [t["content"] for t in restored.turns] == ["你好", "你好呀"]
    assert [t["role"] for t in restored.turns] == ["user", "assistant"]


def test_different_keys_are_isolated():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp)
    store.get("group:1:user:2").add_user("我是A")
    store.get("group:1:user:3").add_user("我是B")

    again = SessionStore(persist_dir=tmp)
    assert len(again.get("group:1:user:2")) == 1
    assert again.get("group:1:user:2").turns[0]["content"] == "我是A"
    assert again.get("group:1:user:3").turns[0]["content"] == "我是B"


def test_reset_clears_memory_and_file():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp)
    conv = store.get("private:1")
    conv.add_user("记住我")
    assert len(list(tmp.glob("*.json"))) == 1

    store.reset("private:1")
    assert len(conv) == 0

    again = SessionStore(persist_dir=tmp)
    assert len(again.get("private:1")) == 0


def test_ttl_expiry():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp, ttl_seconds=0.01)
    store.get("private:1").add_user("昨天的对话")
    time.sleep(0.05)

    again = SessionStore(persist_dir=tmp, ttl_seconds=0.01)
    assert len(again.get("private:1")) == 0


def test_ttl_zero_means_never_expire():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp, ttl_seconds=0)
    store.get("private:1").add_user("很久以前")
    time.sleep(0.02)
    again = SessionStore(persist_dir=tmp, ttl_seconds=0)
    assert len(again.get("private:1")) == 1


def test_corrupted_file_is_ignored():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp)
    store.get("private:1").add_user("正常")
    path = next(tmp.glob("*.json"))
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("正常", ""), encoding="utf-8")
    path.write_text("{这不是 json", encoding="utf-8")

    again = SessionStore(persist_dir=tmp)
    assert len(again.get("private:1")) == 0


def test_no_persist_dir_writes_nothing():
    tmp = scratch()
    store = SessionStore(persist_dir=None)
    store.get("private:1").add_user("只在内存")
    assert list(tmp.glob("*.json")) == []
    assert len(store) == 1


def test_prune_keeps_file_for_later():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp, idle_timeout=0)
    conv = store.get("private:1")
    conv.add_user("先放一放")

    store.prune(now=conv.last_active + 999)
    assert len(store) == 0  # 内存里清掉了

    again = SessionStore(persist_dir=tmp)
    assert len(again.get("private:1")) == 1  # 磁盘上还在


def test_drop_removes_file():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp)
    store.get("private:1").add_user("待会删")
    assert len(list(tmp.glob("*.json"))) == 1
    store.drop("private:1")
    assert list(tmp.glob("*.json")) == []


def test_loaded_conversation_still_builds_messages():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp)
    conv = store.get("private:1")
    conv.add_user("第一个问题")
    conv.add_assistant("第一个回答")

    again = SessionStore(persist_dir=tmp)
    messages = again.get("private:1").build_messages("人设", max_turns=10)
    assert messages[0] == {"role": "system", "content": "人设"}
    assert messages[-1]["content"] == "第一个回答"


def test_invalid_turns_are_dropped():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp)
    payload = {
        "key": "private:1",
        "updated_at": time.time(),
        "turns": [
            {"role": "user", "content": "好的"},
            {"role": "system", "content": "不该出现的角色"},
            {"role": "assistant", "content": 123},
            "乱七八糟",
        ],
    }
    store._path_for("private:1").write_text(json.dumps(payload), encoding="utf-8")

    conv = store.get("private:1")
    assert [t["content"] for t in conv.turns] == ["好的"]


def test_save_failure_does_not_raise():
    conv = Conversation("k")
    conv.on_change = lambda _c: (_ for _ in ()).throw(OSError("磁盘满了"))
    conv.add_user("hi")  # 不应该抛异常
    assert len(conv) == 1


def test_history_is_capped_so_files_stay_small():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp, max_turns=2)
    conv = store.get("private:1")
    for i in range(20):
        conv.add_user(f"问题{i}")
        conv.add_assistant(f"回答{i}")

    # 2 轮窗口 + 10 条缓冲（缓冲是留给摘要压缩的）
    assert len(conv) <= 14
    assert conv.turns[-1]["content"] == "回答19"

    again = SessionStore(persist_dir=tmp, max_turns=2)
    restored = again.get("private:1")
    assert len(restored) <= 14
    assert restored.turns[-1]["content"] == "回答19"
