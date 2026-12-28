"""待办扩展和简报共用的清单读取逻辑。"""

from __future__ import annotations

import json
from pathlib import Path


def read_items(data_dir: Path) -> list[dict] | None:
    """文件尚未创建时返回 None。只有新路径缺失才读旧版，损坏时禁止当作空清单写回。"""
    for folder in (data_dir, data_dir.parent):
        try:
            raw = (folder / "todos.json").read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            continue
        items = json.loads(raw)
        if not isinstance(items, list) or any(
            not isinstance(item, dict)
            or not isinstance(item.get("text"), str)
            or not item["text"].strip()
            for item in items
        ):
            raise ValueError("待办清单格式错误")
        return items
    return None
