"""「用户这句」要在收到时就落盘，不能等整轮结束（2026-11-21 的 bug）。

内核是整轮结束才 `add_user` + `add_assistant`（agent\\agent.py:220-221）。
跑游戏日常一轮 4~15 分钟，中途重开软件/刷新页面，用户那句话在磁盘上还不存在，
历史接口也就没有它——页面重开后只剩她的回复，看着像"我说的话没了"。
（实测：17:47:50 说「再帮我清个体力」，17:55:56 才落盘。）

修法：chat_web 收到消息时先自己 `add_user` 落盘，再置 `echo_pending`，
让内核稍后那次 `add_user` 空转。
"""

from __future__ import annotations

from agent_core.session import SessionStore
from tests.test_persistence import scratch


def test_user_turn_is_on_disk_before_the_reply_exists():
    tmp = scratch()
    store = SessionStore(persist_dir=tmp)
    conv = store.get("web:1")

    conv.add_user("再帮我清个体力")

    # 换一个 store 实例从磁盘读回来 —— 证明这一刻已经落盘，不等回复
    again = SessionStore(persist_dir=tmp).get("web:1")
    assert [t["role"] for t in again.turns] == ["user"]
    assert again.turns[-1]["content"] == "再帮我清个体力"


def test_kernel_duplicate_add_is_skipped():
    """宿主已记过，内核结束时的同内容 add_user 不能再记一条。"""
    store = SessionStore(persist_dir=scratch())
    conv = store.get("web:1")

    conv.add_user("再帮我清个体力")   # 宿主：收到就记
    conv.echo_pending = True
    conv.add_user("再帮我清个体力")   # 内核：整轮结束那次

    assert [t["role"] for t in conv.turns] == ["user"]
    assert conv.echo_pending is False, "标记用完要落回去，别残留到下一轮"


def test_different_content_still_appends():
    """内容和宿主记的对不上就照常记 —— 宁可多一条，也别丢主人说的话。"""
    store = SessionStore(persist_dir=scratch())
    conv = store.get("web:1")

    conv.add_user("第一句")
    conv.echo_pending = True
    conv.add_user("内核自己写的一句")

    assert [t["content"] for t in conv.turns] == ["第一句", "内核自己写的一句"]


def test_without_flag_each_call_appends():
    store = SessionStore(persist_dir=scratch())
    conv = store.get("web:1")
    conv.add_user("一")
    conv.add_user("二")
    assert [t["content"] for t in conv.turns] == ["一", "二"]


def test_assistant_turn_still_follows_user_turn():
    store = SessionStore(persist_dir=scratch())
    conv = store.get("web:1")
    conv.add_user("清体力")
    conv.echo_pending = True
    conv.add_user("清体力")
    conv.add_assistant("体力清完了")
    assert [t["role"] for t in conv.turns] == ["user", "assistant"]
