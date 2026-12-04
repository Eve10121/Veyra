r"""记忆资产：会话、导入副本、归档的只读视图与关键词检索。

数据都在 `data\memory\` 下（见 docs/ARCHITECTURE.md §4.4）：

    sessions/<sha1(key)[:16]>.json   工作副本（受 TTL）
    imported/<key>.json              导入的旧记忆（不受 TTL）
    archive/<key>.json               归档的旧轮次

这里只读，不改任何记忆——清空会话仍走 `/api/reset`，导入仍走
`tools/legacy/import_qq_memory.py`。
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime
from pathlib import Path

from paths import MEMORY_DIR, SESSION_DIR

IMPORTED_DIR = MEMORY_DIR / "imported"
ARCHIVE_DIR = MEMORY_DIR / "archive"
# 与 chat_web.SESSION_KEY 一致：桌面/网页的主会话
ACTIVE_KEY = "web:main"

# 桌面操控的一次性上下文（`chat_web.DESKTOP_KEY`）：每条桌面指令前清空，
# 不是真对话，也不写进她的人格记忆。会话列表那边本来就过滤掉了
# （`chat_web.py` 的 sessions_view），记忆面板这里要保持一致，否则会冒出
# 一条只有 "[431, 21]" 的怪东西。
HIDDEN_KEYS = {"desk:scratch"}

MAX_RESULTS = 40


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _safe(key: str) -> str:
    return key.replace(":", "_").replace("/", "_").replace("\\", "_")


def _session_file(key: str) -> Path:
    return Path(SESSION_DIR) / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".json")


def _snippet(text: str, limit: int = 48) -> str:
    line = " ".join(str(text or "").split())
    return line[:limit]


def _turns_of(data: dict) -> list[dict]:
    turns = []
    for item in data.get("turns") or []:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str):
            turns.append(
                {
                    "role": role,
                    "text": content,
                    # 归档标记要带出来：面板要知道哪些已经不在上下文里了
                    "archived": bool(item.get("archived")),
                }
            )
    return turns


def _archive_entries(key: str) -> list[dict]:
    data = _read(Path(ARCHIVE_DIR) / f"{_safe(key)}.json")
    entries = data if isinstance(data, list) else (data or {}).get("entries") or []
    return [e for e in entries if isinstance(e, dict)]


def _summary_of(key: str, data: dict, active_key: str = ACTIVE_KEY) -> dict:
    turns = _turns_of(data)
    archived_turns = sum(1 for turn in turns if turn.get("archived"))
    return {
        "key": key,
        "title": str(data.get("title") or "")[:40],
        "turns": len(turns),
        # 其中有多少条已经压进摘要（只留在记录里，不再进上下文）
        "archived_turns": archived_turns,
        "live": len(turns) - archived_turns,
        "summary_chars": len(str(data.get("summary") or "")),
        # 注意：`archived` 是**归档批次**（archive 文件里有几条记录），
        # 和上面按「轮」算的 archived_turns 不是一回事，别合并成一个键。
        "archived": len(_archive_entries(key)),
        "updated_at": float(data.get("updated_at") or 0),
        # 2026-11-19：以前写死成 `key == ACTIVE_KEY`，面板里「（当前）」永远钉在
        # web:main 上，切了会话也不变。谁能算"当前"只有 Bridge 知道，所以改成传参。
        "active": key == active_key,
        # 会话模式（§75）：文件里没有这个字段的老会话按工作任务算
        "mode": (str(data.get("mode") or "").strip().lower() or "work"),
        "imported": (Path(IMPORTED_DIR) / f"{_safe(key)}.json").is_file(),
        "last": _snippet(turns[-1]["text"]) if turns else "",
    }


def overview(active_key: str | None = None) -> dict:
    """所有会话的概览（不含正文），按最近更新排序。

    `active_key` 由调用方（Bridge）给；不传就只能退回常量 `ACTIVE_KEY`，
    那样面板里的「（当前）」会永远钉在 web:main 上（2026-11-19 用户实测）。
    """
    active = str(active_key or ACTIVE_KEY)
    keys: dict[str, Path] = {}
    for path in Path(SESSION_DIR).glob("*.json"):
        data = _read(path)
        if data and data.get("key") and str(data["key"]) not in HIDDEN_KEYS:
            keys[str(data["key"])] = path
    for path in Path(IMPORTED_DIR).glob("*.json"):
        data = _read(path)
        if (
            data
            and data.get("key")
            and str(data["key"]) not in HIDDEN_KEYS
            and str(data["key"]) not in keys
        ):
            keys[str(data["key"])] = path

    items = []
    for key, path in keys.items():
        data = _read(path) or {}
        items.append(_summary_of(key, data, active))
    items.sort(key=lambda item: (item["active"], item["updated_at"]), reverse=True)

    archives = sorted(p.stem.replace("_", ":") for p in Path(ARCHIVE_DIR).glob("*.json")) if Path(ARCHIVE_DIR).is_dir() else []
    return {
        "sessions": items,
        "total_turns": sum(i["turns"] for i in items),
        "archive_keys": archives,
        "architecture": str(MEMORY_DIR),
        "active_key": active,
    }


def session_detail(key: str, limit: int = 400) -> dict | None:
    """某个会话的正文（最近 limit 条）。"""
    path = _session_file(key)
    data = _read(path)
    if not data:
        data = _read(Path(IMPORTED_DIR) / f"{_safe(key)}.json")
    if not data:
        return None
    turns = _turns_of(data)
    shown = turns[-limit:] if limit > 0 else turns
    return {
        "key": key,
        "summary": str(data.get("summary") or ""),
        "turns": shown,
        "turns_total": len(turns),
        "truncated": len(shown) < len(turns),
        # 已归档的轮数（退出上下文但仍留在记录里）与归档批次数，两个数不是一回事
        "archived_turns": sum(1 for turn in turns if turn.get("archived")),
        "archived": len(_archive_entries(key)),
        "updated_at": float(data.get("updated_at") or 0),
    }


def _when(value) -> float:
    """把时间戳字段变成 float。

    会话里存的是 unix 秒（float），但归档里存的是
    `"2026-11-04 12:33:39"` 这种字符串（`agent\\memory.archive_turns` 写的），
    以前这里直接 `float()`，只要归档里有东西，检索就会 500。
    """
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).timestamp()
        except ValueError:
            continue
    return 0.0


def search(query: str, limit: int = MAX_RESULTS) -> dict:
    """在会话正文与归档里找关键词（大小写不敏感的简单包含）。"""
    needle = (query or "").strip().lower()
    if not needle:
        return {"query": "", "results": [], "scanned_turns": 0}

    results: list[dict] = []
    scanned = 0

    def take(source: str, key: str, turn: dict, when: float = 0.0) -> None:
        nonlocal scanned
        scanned += 1
        text = turn.get("text") or turn.get("content") or ""
        if needle in str(text).lower():
            results.append(
                {
                    "source": source,
                    "key": key,
                    "role": turn.get("role") or "",
                    "text": str(text)[:400],
                    "at": when,
                }
            )

    for path in sorted(Path(SESSION_DIR).glob("*.json")):
        data = _read(path) or {}
        key = str(data.get("key") or path.stem)
        if key in HIDDEN_KEYS:
            continue  # 桌面操控的一次性上下文，不参与记忆检索
        for turn in _turns_of(data):
            if turn.get("archived"):
                continue  # 归档里有一模一样的原文，别搜出两份
            take("session", key, turn, _when(data.get("updated_at")))

    if Path(ARCHIVE_DIR).is_dir():
        for path in sorted(Path(ARCHIVE_DIR).glob("*.json")):
            data = _read(path)
            # 归档文件有两种写法：裸列表（agent\memory.archive_turns 写的）
            # 和 {"key":…, "entries":[…]}；裸列表时 key 从文件名反推
            if isinstance(data, list):
                entries = data
                key = path.stem.replace("_", ":")
            else:
                entries = (data or {}).get("entries") or []
                key = str((data or {}).get("key") or path.stem.replace("_", ":"))
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                for turn in entry.get("turns") or []:
                    if isinstance(turn, dict):
                        take("archive", key, turn, _when(entry.get("archived_at")))

    notes_dir = Path(SESSION_DIR).parent / "notes"
    if notes_dir.is_dir():
        for path in sorted(notes_dir.glob("*.md")):
            try:
                content = path.read_text(encoding="utf-8")
                mtime = path.stat().st_mtime
            except OSError:
                continue
            for block in content.replace("\r\n", "\n").split("\n\n"):
                para = " ".join(block.split()).strip()
                if para:
                    take("note", path.stem, {"role": "note", "content": para}, mtime)

    results.sort(key=lambda item: item["at"], reverse=True)
    return {
        "query": query,
        "results": results[:limit],
        "scanned_turns": scanned,
        "checked_at": time.time(),
    }
