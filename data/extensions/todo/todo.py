"""待办清单：JSON 存在扩展自己的目录，编号按列表顺序。"""

from __future__ import annotations

import json
import time

MAX_ITEMS = 200


def _load(ctx) -> list[dict]:
    try:
        data = json.loads(ctx.path("todos.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict) and item.get("text")]


def _save(ctx, items: list[dict]) -> None:
    ctx.path("todos.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def add(ctx, text: str = "") -> str:
    text = str(text or "").strip()
    if not text:
        return "要记什么事？"
    items = _load(ctx)
    if len(items) >= MAX_ITEMS:
        return f"待办已经 {len(items)} 条了，先清一清吧。"
    items.append({"text": text, "created": time.time()})
    _save(ctx, items)
    return f"记下了（第 {len(items)} 条）：{text}"


def items(ctx) -> str:
    pending = _load(ctx)
    if not pending:
        return "待办是空的，挺轻松。"
    lines = [f"{index}. {item['text']}" for index, item in enumerate(pending, 1)]
    return "现在有这些待办：\n" + "\n".join(lines)


def done(ctx, number: str = "") -> str:
    pending = _load(ctx)
    try:
        index = int(str(number).strip().lstrip("#")) - 1
    except (TypeError, ValueError):
        return f"编号看不懂：{number!r}，用 list_todos 里的序号。"
    if not 0 <= index < len(pending):
        return f"没有第 {number} 条待办。"
    removed = pending.pop(index)
    _save(ctx, pending)
    return f"勾掉了：{removed['text']}。还剩 {len(pending)} 条。"
