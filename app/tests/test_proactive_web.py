"""网页版主动开口的决策逻辑（不碰模型、不碰投递）。

断言的都是 `proactive_web.tick()` 这个纯函数：该不该开口、开口说哪一类。
状态文件用 VEYRA_TEST_TMP 下的临时目录，不写真实 `data\\config`。
"""

from __future__ import annotations

import os
import shutil
import time
from datetime import datetime
from pathlib import Path

from services import proactive_web
from tests.support import test_tmp_root


def _isolate(name: str):
    """把状态文件指到临时目录；返回还原函数。"""
    base = test_tmp_root() / f"proactive_{name}"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    real = proactive_web.FILE
    proactive_web.FILE = base / "proactive.json"

    def undo():
        proactive_web.FILE = real
        shutil.rmtree(base, ignore_errors=True)

    return undo


def test_default_is_off():
    """默认全关：什么都没设过的时候一条都不该发。"""
    undo = _isolate("默认")
    try:
        assert proactive_web.load()["enabled"] is False
        assert proactive_web.tick("web:main", time.time()) is None
    finally:
        undo()


def test_morning_and_night_windows():
    """早上 8:30 之后说早安、22:30 之后说晚安，各只一次。"""
    undo = _isolate("早报")
    try:
        proactive_web.set_session("web:main", True)
        now = time.time()
        assert proactive_web.tick("web:main", now, now=datetime(2026, 11, 22, 9, 0)) == "morning"
        proactive_web.mark("web:main", "morning", now=datetime(2026, 11, 22, 9, 0))
        # 今天已经主动过一次 → 当天不再发
        assert proactive_web.tick("web:main", now, now=datetime(2026, 11, 22, 22, 40)) is None
    finally:
        undo()


def test_night_after_twenty_two_thirty():
    undo = _isolate("晚安")
    try:
        proactive_web.set_session("web:main", True)
        now = time.time()
        assert proactive_web.tick("web:main", now, now=datetime(2026, 11, 22, 22, 40)) == "night"
        # 白天不会说晚安
        assert proactive_web.tick("web:main", now, now=datetime(2026, 11, 22, 15, 0)) is None
    finally:
        undo()


def test_idle_after_hours():
    """闲置够久才搭话；刚聊过不打扰。"""
    undo = _isolate("闲置")
    try:
        proactive_web.set_session("web:main", True)
        now = datetime(2026, 11, 22, 15, 0)
        fresh = proactive_web.tick("web:main", time.time() - 60, now=now)
        assert fresh is None, "刚说过话不该打扰"
        stale = proactive_web.tick("web:main", time.time() - 5 * 3600, now=now)
        assert stale == "idle"
    finally:
        undo()


def test_daily_cap_and_session_switch():
    """每日上限、会话开关、安静模式都能拦住。"""
    undo = _isolate("上限")
    try:
        proactive_web.set_session("web:persona-a", True)
        now = datetime(2026, 11, 22, 15, 0)
        old = time.time() - 6 * 3600
        assert proactive_web.tick("web:persona-a", old, now=now) == "idle"
        proactive_web.mark("web:persona-a", "idle", now=now)
        assert proactive_web.tick("web:persona-a", old, now=now) is None, "今天已经说过一次了"

        # 换个会话：它自己没说过，但总账已经满了（默认 daily_max=1）
        proactive_web.set_session("web:main", True)
        assert proactive_web.tick("web:main", old, now=now) is None

        # 关掉会话开关 → 一定不发
        proactive_web.update({"daily_max": 5})
        proactive_web.set_session("web:main", False)
        assert proactive_web.tick("web:main", old, now=now) is None

        # 安静模式优先于一切
        proactive_web.set_session("web:main", True)
        assert proactive_web.tick("web:main", old, now=now, quiet_left=30) is None
    finally:
        undo()


def test_outside_window_never_speaks():
    """凌晨 3 点不管闲多久都不出声。"""
    undo = _isolate("时段")
    try:
        proactive_web.set_session("web:main", True)
        assert proactive_web.tick("web:main", time.time() - 20 * 3600,
                                  now=datetime(2026, 11, 22, 3, 0)) is None
    finally:
        undo()


def test_describe_for_ui():
    undo = _isolate("概览")
    try:
        data = proactive_web.describe("web:main")
        assert data["enabled"] is False
        assert data["daily_max"] == 1
        assert data["today_count"] == 0
        proactive_web.set_session("web:main", True)
        data = proactive_web.describe("web:main")
        assert data["enabled"] is True and data["session_enabled"] is True
        # 没单独打开的会话一律算关：打开一个 ≠ 全开（2026-11-22 踩过）
        assert proactive_web.describe("web:other")["session_enabled"] is False
        proactive_web.set_session("web:other", True)
        assert proactive_web.describe("web:other")["session_enabled"] is True
        proactive_web.set_session("web:other", False)
        assert proactive_web.describe("web:other")["session_enabled"] is False
    finally:
        undo()
