"""伙伴委托的约定时刻。调度扫描只给出候选，投递前在同一写事务里核对和领取。"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from services.task_manager import _event, _has_unfinished
from services.task_store import TaskStore, enabled

logger = logging.getLogger("task_followups")


def zone(offset):
    if not isinstance(offset, str) or not re.fullmatch(r"[+-](?:(?:0\d|1[0-3]):[0-5]\d|14:00)", offset):
        raise ValueError("请使用 UTC 偏移量，例如 +08:00")
    return timezone((1 if offset[0] == "+" else -1) * timedelta(hours=int(offset[1:3]), minutes=int(offset[4:])))


def _midnight(task, now):
    local = datetime.fromtimestamp(now, zone(task["utc_offset"]))
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def _daily(task, day):
    if task["cadence"] != "daily":
        return None
    hour, minute = map(int, task["reminder_time"].split(":"))
    stamp = day.replace(hour=hour, minute=minute).timestamp()
    return None if task["reminder_until"] and stamp >= task["reminder_until"] else stamp


def _advance(db, task, stamp):
    db.execute("""UPDATE tasks SET follow_up_at=?,followup_enabled=?,rebooked=0,
                  cadence=CASE WHEN ? IS NULL THEN 'none' ELSE cadence END WHERE id=?""",
               (stamp, int(stamp is not None), stamp, task["id"]))


def mute_today(db, task, now):
    midnight = _midnight(task, now) + timedelta(days=1)
    if task["follow_up_at"] < midnight.timestamp():
        _advance(db, task, _daily(task, midnight))
    db.execute("UPDATE tasks SET muted_until=? WHERE id=?", (midnight.timestamp(), task["id"]))
    _event(db, task, now, "user", "mute_today", reason="今天不再跟进")


def _effective(task, now, window):
    """错过多天只考虑本地今天的常规时刻。单次改期仅替代它所在那一天。"""
    if task["reminder_until"] and now >= task["reminder_until"]:
        return None
    day = _midnight(task, now)
    stamp = task["follow_up_at"]
    if stamp < day.timestamp():
        stamp = _daily(task, day)
    if stamp and (stamp < (task["muted_until"] or 0) or now - stamp > window):
        return _daily(task, day + timedelta(days=1))
    return stamp


@dataclass(frozen=True)
class Slot:
    task_id: str
    owner: str
    version: int
    stamp: float


@dataclass(frozen=True)
class Batch:
    store: TaskStore
    slots: tuple[Slot, ...]
    window: float
    clock: Callable[[], float]

    def claim(self, owner, channel, available):
        """简报可能耗时，等待期间发生过改期、取消、切换人格或勿扰均放弃旧候选。"""
        claimed = []
        with self.store.transaction() as db:
            if not enabled(db):
                return []
            now = self.clock()
            for slot in self.slots:
                if slot.owner != owner:
                    continue
                task = db.execute("""SELECT * FROM tasks WHERE id=? AND owner=? AND version=?
                                     AND source_ref='personal' AND followup_enabled=1 AND follow_up_at=?
                                     AND status IN ('pending','waiting')""",
                                  (slot.task_id, owner, slot.version, slot.stamp)).fetchone()
                if (not task or now < slot.stamp or _effective(task, now, self.window) != slot.stamp
                        or _has_unfinished(db, slot.task_id)):
                    continue
                step = db.execute("""SELECT position,title FROM steps WHERE task_id=? AND status!='succeeded'
                                     ORDER BY position LIMIT 1""", (slot.task_id,)).fetchone()
                if not step:
                    continue
                day = _midnight(task, now)
                tomorrow = day + timedelta(days=1)
                seen = db.execute("""SELECT 1 FROM task_followups WHERE task_id=? AND
                                     (scheduled_at=? OR (?=0 AND claimed_at>=? AND claimed_at<?)) LIMIT 1""",
                                  (slot.task_id, slot.stamp, task["rebooked"], day.timestamp(),
                                   tomorrow.timestamp())).fetchone()
                if not available():
                    continue
                _advance(db, task, _daily(task, tomorrow))
                if seen:
                    _event(db, task, now, "scheduler", "skip_followup", reason="已跟进")
                    continue
                # 先提交领取凭据再碰聊天和通知。异常退出时宁可漏掉这次，也不重播。
                db.execute("INSERT INTO task_followups(task_id,scheduled_at,claimed_at,version,channel) VALUES(?,?,?,?,?)",
                           (slot.task_id, slot.stamp, now, slot.version, channel))
                _event(db, task, now, "scheduler", "followup", reason="随简报跟进" if channel == "briefing" else "按约跟进")
                progress = f"已完成 {step['position'] - 1} 步。" if step["position"] > 1 else "，"
                title = f"「{step['title']}」" if step["title"] != task["goal"] else ""
                claimed.append((slot.task_id, f"「{task['goal']}」{progress}{title}进展怎么样了？"))
        return claimed


def scan(store, window, clock=time.time):
    """不补发跨日或超过宽限期的提醒。截止只清跟进，不改变步骤或完成状态。"""
    now = clock()
    slots = []
    with store.transaction(write=False) as db:
        if not enabled(db):
            return Batch(store, (), window, clock)
        due = db.execute("""SELECT * FROM tasks WHERE followup_enabled=1 AND follow_up_at<=?
                            AND source_ref='personal' ORDER BY follow_up_at,id""", (now,)).fetchall()
    for task in due:
        stamp = _effective(task, now, window)
        version = task["version"]
        if stamp != task["follow_up_at"]:
            with store.transaction() as db:
                if not db.execute("SELECT 1 FROM tasks WHERE id=? AND version=?", (task["id"], version)).fetchone():
                    continue
                _advance(db, task, stamp)
                reason = "已到提醒截止时间" if task["reminder_until"] and now >= task["reminder_until"] else "错过约定时段"
                _event(db, task, now, "scheduler", "skip_followup", reason=reason)
                version += 1
        if stamp and stamp <= now and task["status"] in ("pending", "waiting"):
            slots.append(Slot(task["id"], task["owner"], version, stamp))
    return Batch(store, tuple(slots), window, clock)


def fact_filter(store, owner):
    """已交给委托管理的约定不再从档案另行催促。旧档案没有 ID，保守匹配完整目标。"""
    if store is None:
        return None

    def normalize(text):
        return re.sub(r"[\W_]+", "", str(text or "").casefold())

    try:
        with store.transaction(write=False) as db:
            goals = {r["id"]: normalize(r["goal"]) for r in db.execute(
                "SELECT id,goal FROM tasks WHERE owner=? AND source_ref='personal'", (owner,))}
    except sqlite3.Error:
        logger.warning("无法核对委托，暂不从档案和待办追加提醒", exc_info=True)
        return lambda item: True
    if not goals:
        return None

    def matches(item):
        if item.get("task_id"):
            return str(item["task_id"]) in goals
        text = normalize(item.get("text"))
        # 清单里的短待办可能只是相关事项，要求整条相同。
        return any(goal and (goal == text or item.get("slot") and len(goal) >= 4 and goal in text)
                   for goal in goals.values())

    return matches
