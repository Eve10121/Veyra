"""提醒扩展：两种东西。

1. **一次性的 X 分钟后提醒**（`add_reminder`）—— 老用法，不动。
2. **定点闹钟**（`add_alarm`）—— 「每天早上八点叫我」，支持每天 / 工作日 / 每周同一天。

数据存在扩展自己的目录（`data/reminders.json`），关窗、重启都不丢。到点由 20 秒一次的
事件触发；如果程序关着错过了，下次启动的第一轮 tick 会补发一次，然后把下次时间推到未来——
不会因为关了一整天就在启动时连珠炮。

重复闹钟存的是**时钟时间**（`at`: "08:00"）而不是一次性时间戳，所以夏令时/改时区之后
它还是你约定的那个点。
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

MAX_MINUTES = 7 * 24 * 60
REPEATS = ("daily", "weekdays", "weekly")
REPEAT_LABEL = {"daily": "每天", "weekdays": "工作日", "weekly": "每周"}


def _load(ctx) -> list[dict]:
    path = ctx.path("reminders.json")
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in items if isinstance(item, dict) and item.get("due")]


def _save(ctx, items: list[dict]) -> None:
    path = ctx.path("reminders.json")
    path.write_text(
        json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _limit(ctx) -> int:
    try:
        return max(1, int(ctx.config.get("max_pending") or 20))
    except (TypeError, ValueError):
        return 20


def _parse_at(at: str) -> tuple[int, int] | None:
    """接受 8:00 / 08:00 / 20:30。"""
    text = str(at or "").strip().replace("：", ":")
    if not text or ":" not in text:
        return None
    hour_text, _, minute_text = text.partition(":")
    try:
        hour, minute = int(hour_text), int(minute_text)
    except ValueError:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def _next_due(at: str, repeat: str, after: float) -> float | None:
    """下一次该响的时间戳。重复闹钟按本地时钟算，跳过已经过去的点。"""
    parsed = _parse_at(at)
    if parsed is None:
        return None
    hour, minute = parsed
    moment = datetime.fromtimestamp(after)
    candidate = moment.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= moment:
        candidate += timedelta(days=1)
    if repeat == "weekdays":
        while candidate.weekday() >= 5:  # 周六日跳过
            candidate += timedelta(days=1)
    elif repeat == "weekly":
        wanted = moment.weekday()
        while candidate.weekday() != wanted:
            candidate += timedelta(days=1)
    return candidate.timestamp()


def _when_text(item: dict) -> str:
    try:
        due = float(item["due"])
    except (KeyError, TypeError, ValueError):
        return "时间不明"
    repeat = str(item.get("repeat") or "")
    if repeat in REPEAT_LABEL:
        return f"{REPEAT_LABEL[repeat]} {item.get('at') or time.strftime('%H:%M', time.localtime(due))}"
    return time.strftime("%m-%d %H:%M", time.localtime(due))


def add(ctx, minutes: str = "", what: str = "") -> str:
    what = str(what or "").strip()
    if not what:
        return "要提醒什么？说清楚一点我才记得住。"
    try:
        delay = float(minutes) if str(minutes).strip() else float(
            ctx.config.get("default_minutes") or 10
        )
    except (TypeError, ValueError):
        return f"分钟数看不懂：{minutes!r}"
    if delay <= 0:
        return "时间要大于 0。"
    delay = min(delay, MAX_MINUTES)
    items = _load(ctx)
    if len(items) >= _limit(ctx):
        return f"提醒已经排到 {len(items)} 条了，先等掉几条吧。"
    due = time.time() + delay * 60
    items.append({"due": due, "what": what})
    items.sort(key=lambda item: item["due"])
    _save(ctx, items)
    when = time.strftime("%H:%M", time.localtime(due))
    return f"记下了：{when} 提醒你{what}。"


def add_alarm(ctx, at: str = "", what: str = "", repeat: str = "daily") -> str:
    what = str(what or "").strip()
    if not what:
        return "几点提醒你做什么？说清楚一点。"
    repeat = str(repeat or "daily").strip().lower()
    if repeat not in REPEATS and repeat not in ("once", ""):
        repeat = "daily"
    if repeat == "once":
        repeat = ""
    parsed = _parse_at(at)
    if parsed is None:
        return f"时间看不懂：{at!r}，要写成 8:00 或 20:30。"
    items = _load(ctx)
    if len(items) >= _limit(ctx):
        return f"提醒已经排到 {len(items)} 条了，先清掉几条吧。"
    due = _next_due(at, repeat, time.time())
    if due is None:
        return "算不出下次时间，换个写法试试。"
    clock = f"{parsed[0]:02d}:{parsed[1]:02d}"
    items.append({"due": due, "what": what, "at": clock, "repeat": repeat})
    items.sort(key=lambda item: item["due"])
    _save(ctx, items)
    label = REPEAT_LABEL.get(repeat, "")
    first = time.strftime("%m-%d %H:%M", time.localtime(due))
    if label:
        return f"记下了：{label} {clock} 提醒你{what}，第一次是 {first}。"
    return f"记下了：{first} 提醒你{what}。"


def pending(ctx) -> str:
    items = _load(ctx)
    if not items:
        return "现在没有排着的提醒。"
    lines = [f"- {_when_text(item)}：{item.get('what')}" for item in items]
    return "还排着这些：\n" + "\n".join(lines)


def cancel(ctx, match: str = "") -> str:
    """按内容匹配取消；不给就列出来让 master 说清楚。"""
    items = _load(ctx)
    if not items:
        return "现在没有排着的提醒。"
    key = str(match or "").strip()
    if not key:
        listing = "、".join(str(item.get("what") or "") for item in items)
        return f"要取消哪一条？现在有：{listing}"
    kept = [item for item in items if key not in str(item.get("what") or "")]
    removed = len(items) - len(kept)
    if not removed:
        return f"没找到包含「{key}」的提醒。"
    _save(ctx, kept)
    return f"取消了 {removed} 条。"


def tick(ctx) -> None:
    now = time.time()
    items = _load(ctx)
    due = [item for item in items if float(item.get("due") or 0) <= now]
    if not due:
        return

    left: list[dict] = []
    for item in items:
        if float(item.get("due") or 0) > now:
            left.append(item)
            continue
        repeat = str(item.get("repeat") or "")
        if repeat in REPEATS:
            # 错过好几次也只补这一次，然后把下次推到未来
            nxt = _next_due(str(item.get("at") or ""), repeat, now)
            if nxt is not None:
                item = {**item, "due": nxt}
                left.append(item)
        # 不重复的就不再放回去了
    left.sort(key=lambda row: row["due"])
    _save(ctx, left)

    texts = "；".join(str(item.get("what") or "").strip() for item in due)
    ctx.say(f"到点了：{texts}")
