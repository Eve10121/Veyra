"""记忆打捞：约定 / 进行中快到期时该不该主动提一句（2026-11-29）。

断言的是 `proactive_web.fact_tick()` 这个纯函数：不碰模型、不碰真实档案
（`_facts_for` 在测试里换成固定列表），状态文件用 VEYRA_TEST_TMP 下的临时目录。
"""

from __future__ import annotations

import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from services import proactive_web
from tests.support import test_tmp_root

NOW = datetime(2026, 11, 16, 15, 0)   # 周一下午，在 09:00–22:00 窗口内


def _isolate(name: str):
    """把状态文件指到临时目录；返回还原函数。"""
    base = test_tmp_root() / f"proactive_fact_{name}"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    real = proactive_web.FILE
    proactive_web.FILE = base / "proactive.json"

    def undo():
        proactive_web.FILE = real
        shutil.rmtree(base, ignore_errors=True)

    return undo


def _with_facts(rows: list[dict]):
    """把档案来源换成固定列表；返回还原函数。"""
    real = proactive_web._facts_for

    def fake(key: str) -> list[dict]:
        return [dict(row) for row in rows]

    proactive_web._facts_for = fake

    def undo():
        proactive_web._facts_for = real

    return undo


def _fact(slot: str, text: str, days_ago: float, **extra) -> dict:
    seen = (NOW - timedelta(days=days_ago)).timestamp()
    row = {"slot": slot, "text": text, "at": seen, "seen_at": seen}
    row.update(extra)
    return row


def test_off_by_default():
    """默认全关：档案里有快到期的事实也不开口。"""
    undo_file = _isolate("默认")
    undo_facts = _with_facts([_fact("约定", "周末一起看电影", 40)])
    try:
        assert proactive_web.load()["enabled"] is False
        assert proactive_web.fact_tick("web:main", now=NOW) is None
    finally:
        undo_facts()
        undo_file()


def test_due_only_near_ttl():
    """约定 45 天、进行中 30 天：只剩最后 9 / 7 天才算「快到期」。"""
    undo_file = _isolate("阈值")
    try:
        # 约定 37 天前 → 剩 8 天 → 到期
        undo_facts = _with_facts([_fact("约定", "说好周末看电影", 37)])
        proactive_web.set_session("web:main", True)
        assert proactive_web.fact_tick("web:main", now=NOW)["text"] == "说好周末看电影"
        undo_facts()

        # 约定 30 天前 → 剩 15 天 → 还没到
        undo_facts = _with_facts([_fact("约定", "说好周末看电影", 30)])
        assert proactive_web.fact_tick("web:main", now=NOW) is None
        undo_facts()

        # 进行中 24 天前 → 剩 6 天 → 到期
        undo_facts = _with_facts([_fact("进行中", "在赶实验报告", 24)])
        assert proactive_web.fact_tick("web:main", now=NOW)["slot"] == "进行中"
        undo_facts()

        # 进行中 20 天前 → 剩 10 天 → 还没到
        undo_facts = _with_facts([_fact("进行中", "在赶实验报告", 20)])
        assert proactive_web.fact_tick("web:main", now=NOW) is None
        undo_facts()
    finally:
        undo_file()


def test_ignores_other_slots_retired_and_pinned():
    """只打捞「约定 / 进行中」；已退休的不提，钉住的是用户备忘也不主动念叨。"""
    undo_file = _isolate("过滤")
    try:
        proactive_web.set_session("web:main", True)
        rows = [
            _fact("偏好", "怕冷", 40),
            _fact("关系", "叫你老板", 40),
            _fact("约定", "已经过期的那条", 44, retired=True),
            _fact("进行中", "钉住的那条", 29, pinned=True),
        ]
        undo_facts = _with_facts(rows)
        assert proactive_web.fact_tick("web:main", now=NOW) is None
        undo_facts()
    finally:
        undo_file()


def test_quiet_mode_and_window_block_it():
    """安静模式和 09:00–22:00 窗口都拦得住。"""
    undo_file = _isolate("安静")
    undo_facts = _with_facts([_fact("约定", "说好周末看电影", 40)])
    try:
        proactive_web.set_session("web:main", True)
        assert proactive_web.fact_tick("web:main", now=datetime(2026, 11, 16, 3, 0)) is None
        assert proactive_web.fact_tick("web:main", now=NOW, quiet_left=30) is None
        assert proactive_web.fact_tick("web:main", now=NOW) is not None
    finally:
        undo_facts()
        undo_file()


def test_daily_and_weekly_caps():
    """每天最多 1 条、同一 ISO 周最多 3 条（跟早安/晚安的额度分开算）。"""
    undo_file = _isolate("配额")
    try:
        proactive_web.set_session("web:main", True)
        undo_facts = _with_facts([_fact("约定", f"第{day}件事", 40) for day in range(1, 5)])

        day1 = datetime(2026, 11, 16, 15, 0)
        fact = proactive_web.fact_tick("web:main", now=day1)
        assert fact is not None
        proactive_web.mark_fact("web:main", fact, now=day1)
        # 同一天再来一条 → 当日额度用完
        assert proactive_web.fact_tick("web:main", now=datetime(2026, 11, 16, 18, 0)) is None

        # 周二 / 周三各一条 → 本周已用 3 条
        for day in (17, 18):
            now = datetime(2026, 11, day, 15, 0)
            fact = proactive_web.fact_tick("web:main", now=now)
            assert fact is not None, f"11-{day} 应该还能说一条"
            proactive_web.mark_fact("web:main", fact, now=now)

        # 周四仍在同一 ISO 周 → 被周上限拦住
        assert proactive_web.fact_tick("web:main", now=datetime(2026, 11, 19, 15, 0)) is None
        undo_facts()
    finally:
        undo_file()


def test_same_fact_not_repeated_within_two_weeks():
    """同一条事实 14 天内不重复提；换一条就可以。"""
    undo_file = _isolate("冷却")
    try:
        proactive_web.set_session("web:main", True)
        undo_facts = _with_facts([_fact("约定", "说好周末看电影", 40)])
        fact = proactive_web.fact_tick("web:main", now=NOW)
        assert fact is not None
        proactive_web.mark_fact("web:main", fact, now=NOW)
        # 第二天还是同一条 → 冷却
        assert proactive_web.fact_tick("web:main", now=datetime(2026, 11, 17, 15, 0)) is None
        undo_facts()

        # 换一条不同的事实 → 可以提
        undo_facts = _with_facts([_fact("进行中", "在赶实验报告", 25)])
        assert proactive_web.fact_tick("web:main", now=datetime(2026, 11, 17, 15, 0)) is not None
        undo_facts()
    finally:
        undo_file()


def test_prompt_mentions_the_fact():
    """触发语里要带上那条事实，并且不像客服提醒。"""
    text = proactive_web.compose_prompt(
        "fact", fact={"slot": "约定", "text": "说好周末看电影", "left_days": 3}
    )
    assert "说好周末看电影" in text
    assert "约定" in text
    assert "早安" not in text and "晚安" not in text
