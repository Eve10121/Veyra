"""提醒扩展：工具写提醒，事件到点主动开口。

数据存在这个扩展自己的目录里（`data/extensions/reminder/data/reminders.json`），
不碰别处。`ctx.say()` 会让 agent 以她的人设起一轮对话。
"""

from __future__ import annotations

import json
import time

MAX_MINUTES = 7 * 24 * 60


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


def pending(ctx) -> str:
    items = _load(ctx)
    if not items:
        return "现在没有排着的提醒。"
    lines = []
    for item in items:
        when = time.strftime("%m-%d %H:%M", time.localtime(float(item["due"])))
        lines.append(f"- {when}：{item.get('what')}")
    return "还排着这些：\n" + "\n".join(lines)


def tick(ctx) -> None:
    now = time.time()
    items = _load(ctx)
    due = [item for item in items if float(item["due"]) <= now]
    if not due:
        return
    left = [item for item in items if float(item["due"]) > now]
    _save(ctx, left)
    texts = "；".join(str(item.get("what") or "").strip() for item in due)
    ctx.say(f"到点了：{texts}")
