r"""记忆资产：导入进来的记忆要「常驻」，不能被会话 TTL 清掉。

会话文件（`data\memory\sessions\*.json`）受 `session_ttl_hours` 管：太久没聊会被
SessionStore 当成过期删除。导入的旧记忆（QQ 时代）不该这样消失，所以：

    data\memory\imported\<key>.json   ← 权威副本，不参与 TTL
    data\memory\sessions\<hash>.json  ← 工作副本，TTL 照旧

启动时检查：imported 里有、sessions 里没有（或过期被删）→ 用 imported 重新落一份，
`updated_at` 刷成现在。这样「她记得」不会被时间冲掉，而普通闲聊仍按 TTL 回收。
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path

from paths import MEMORY_DIR, SESSION_DIR

logger = logging.getLogger("memory_assets")

IMPORTED_DIR = MEMORY_DIR / "imported"
ARCHIVE_DIR = MEMORY_DIR / "archive"


def forget(key: str) -> list[str]:
    """删掉这个会话的记忆资产：归档、导入副本、清空标记。返回删掉的文件名。"""
    targets = [
        Path(ARCHIVE_DIR) / f"{_safe(key)}.json",
        Path(IMPORTED_DIR) / f"{_safe(key)}.json",
        Path(IMPORTED_DIR) / f"{_safe(key)}.cleared",
    ]
    removed: list[str] = []
    for path in targets:
        try:
            if path.is_file():
                path.unlink()
                removed.append(path.name)
        except OSError:
            logger.warning("删不掉记忆资产：%s", path, exc_info=True)
    return removed


def session_filename(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".json"


def _safe(key: str) -> str:
    return key.replace(":", "_").replace("/", "_").replace("\\", "_")


def mark_cleared(key: str) -> bool:
    """用户「清空」时打一个标记：常驻副本留着，但重启不再自动恢复。

    之前是直接删副本——那是真数据，删错了没法恢复；标记只影响「要不要恢复」，
    重新导入（import_qq_memory.py）会清掉标记。
    """
    try:
        (Path(IMPORTED_DIR) / f"{_safe(key)}.cleared").write_text(
            "cleared\n", encoding="utf-8"
        )
        return True
    except OSError:
        return False


def is_cleared(key: str) -> bool:
    return (Path(IMPORTED_DIR) / f"{_safe(key)}.cleared").is_file()


def clear_marker(key: str) -> None:
    try:
        (Path(IMPORTED_DIR) / f"{_safe(key)}.cleared").unlink()
    except OSError:
        pass


def restore_imported(to_dir: Path | None = None, imported_dir: Path | None = None) -> list[str]:
    """把 imported/ 里缺失的会话补回 sessions/，返回补了哪些 key。"""
    sessions = Path(to_dir or SESSION_DIR)
    source = Path(imported_dir or IMPORTED_DIR)
    if not source.is_dir():
        return []
    restored: list[str] = []
    sessions.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning("导入记忆损坏，跳过：%s", path.name)
            continue
        key = str(data.get("key") or "")
        if not key:
            continue
        target = sessions / session_filename(key)
        if target.exists():
            continue
        if is_cleared(key):
            logger.info("会话 %s 被用户清空过，不自动恢复", key)
            continue
        data["updated_at"] = time.time()  # TTL 重新起算
        target.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        restored.append(key)
    if restored:
        logger.info("已从 imported/ 恢复记忆：%s", "、".join(restored))
    return restored
