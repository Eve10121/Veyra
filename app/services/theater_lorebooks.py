r"""剧场世界书（Lorebook / World Info）持久化。

设计原则：
- 与角色卡 / 会话同构：每本世界书一个文件 `data/theater/lorebooks/<id>.json`，
  软删除用 `deleted = true`，`updated_at` 供 PC ↔ 手机 Last-Write-Wins 同步。
- 无损存盘：导入 SillyTavern（酒馆）原始 World Info JSON 时，词条原样保留在 `entries`
  （数组），整份原始 JSON 另外存进 `raw`，未知字段一个都不丢。
- 归一化（disable→enabled、position 映射、次级关键词等）放在前端纯 JS 引擎
  `lorebook-engine.js` 里做，PC 与离线手机共用同一套判定；这里只做存储与结构校验。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from paths import THEATER_DIR

# 测试中可 monkeypatch theater_lorebooks.ROOT 以完全隔离在临时目录
ROOT: Path = THEATER_DIR

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
MAX_BOOK_JSON_BYTES = 20 * 1024 * 1024
MAX_ENTRIES = 5000
MAX_BOOKS = 500

# 我们自己写出来的世界书一定带这几个键；酒馆原始 JSON 没有，用它们区分「导入」与「保存」
_OWN_KEYS = ("scope", "token_budget", "scan_depth", "character_ids", "recursive_scanning")


def _root() -> Path:
    return Path(ROOT)


def _books_dir() -> Path:
    return _root() / "lorebooks"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _clean_id(raw: Any, prefix: str = "lb") -> str:
    text = str(raw or "").strip()
    if text:
        if not _SAFE_ID_RE.match(text):
            raise ValueError(f"非法的 ID 格式：{text!r}")
        return text
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(raw, encoding="utf-8")
    os.replace(tmp, path)


def _read_json_file(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _entry_sort_key(key: Any) -> tuple[int, str]:
    text = str(key)
    try:
        return (0, f"{int(text):012d}")
    except ValueError:
        return (1, text)


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def _clean_entries(raw_entries: Any) -> list[dict[str, Any]]:
    """酒馆导出的 entries 可能是数组，也可能是 {"0": {...}} 字典；两种都收。"""
    if isinstance(raw_entries, dict):
        items = [raw_entries[key] for key in sorted(raw_entries.keys(), key=_entry_sort_key)]
    elif isinstance(raw_entries, list):
        items = list(raw_entries)
    else:
        return []
    out: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        entry.setdefault("uid", index)
        out.append(entry)
        if len(out) >= MAX_ENTRIES:
            break
    return out


def _looks_like_st_raw(payload: dict[str, Any]) -> bool:
    """酒馆世界书原始 JSON：顶层 entries 是字典，或没有任何我们自己的书级字段。"""
    if isinstance(payload.get("entries"), dict):
        return True
    if not isinstance(payload.get("entries"), list):
        return False
    return not any(key in payload for key in _OWN_KEYS)


def _normalize_character_ids(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if not text or text in out:
            continue
        out.append(text[:80])
        if len(out) >= 200:
            break
    return out


def begin_import(payload: dict[str, Any]) -> dict[str, Any]:
    """把「可能来自酒馆的原始 JSON」拆成 (书字段, 原始 raw)。"""
    if not _looks_like_st_raw(payload):
        return {"book": payload, "raw": payload.get("raw") if isinstance(payload.get("raw"), dict) else {}}
    book = {
        "id": payload.get("id"),
        "name": payload.get("name") or payload.get("bookName") or "导入的世界书",
        "enabled": payload.get("enabled", True),
        "entries": _clean_entries(payload.get("entries")),
    }
    # 少数酒馆世界书把扫描参数挂在 extensions / 顶层
    for key in ("scan_depth", "token_budget", "recursive_scanning"):
        if key in payload:
            book[key] = payload[key]
    return {"book": book, "raw": dict(payload)}


# ── 读写 ────────────────────────────────────────────────────────────────────


def list_lorebooks(*, include_deleted: bool = False) -> list[dict[str, Any]]:
    folder = _books_dir()
    if not folder.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for file in sorted(folder.glob("*.json")):
        obj = _read_json_file(file)
        if not obj or not obj.get("id"):
            continue
        if obj.get("deleted") and not include_deleted:
            continue
        items.append(obj)
    items.sort(key=lambda x: int(x.get("updated_at") or 0), reverse=True)
    return items


def get_lorebook(book_id: str) -> dict[str, Any] | None:
    bid = _clean_id(book_id)
    return _read_json_file(_books_dir() / f"{bid}.json")


def save_lorebook(payload: dict[str, Any]) -> dict[str, Any]:
    """新建 / 覆盖保存 / 导入酒馆世界书（同一个入口）。"""
    if not isinstance(payload, dict):
        raise ValueError("世界书数据必须是对象")

    imported = begin_import(payload)
    book = imported["book"]
    raw = imported["raw"]

    encoded = json.dumps(book, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_BOOK_JSON_BYTES:
        raise ValueError("世界书体积超过 20 MB 上限")

    bid = _clean_id(book.get("id"), "lb")
    path = _books_dir() / f"{bid}.json"
    existing = _read_json_file(path) or {}
    if not existing and len(list_lorebooks(include_deleted=True)) >= MAX_BOOKS:
        raise ValueError(f"世界书数量已达上限（{MAX_BOOKS} 本），先删掉几本再导入")

    name = str(book.get("name") or existing.get("name") or "未命名世界书").strip()[:120]
    if not name:
        name = "未命名世界书"

    scope = str(book.get("scope") or existing.get("scope") or "global").strip()
    if scope not in {"global", "character"}:
        scope = "global"

    character_ids = (
        _normalize_character_ids(book.get("character_ids"))
        if "character_ids" in book
        else _normalize_character_ids(existing.get("character_ids"))
    )

    if "entries" in book:
        entries = _clean_entries(book.get("entries"))
    else:
        entries = existing.get("entries") if isinstance(existing.get("entries"), list) else []

    enabled = bool(book.get("enabled", existing.get("enabled", True)))

    record: dict[str, Any] = {
        "id": bid,
        "name": name,
        "scope": scope,
        "character_ids": character_ids,
        # 角色卡内嵌 character_book 提取出来的世界书记住来源卡（防止重复提取/重复注入）
        "source_card_id": str(book.get("source_card_id") or existing.get("source_card_id") or "").strip()[:80],
        "enabled": enabled,
        "scan_depth": _clamp_int(
            book.get("scan_depth", existing.get("scan_depth", 4)), 4, 0, 64
        ),
        # token_budget：0 = 不限制（酒馆约定）；上限放到 100 万，且不能被 `or 2048` 吞掉 0
        "token_budget": _clamp_int(
            book.get("token_budget", existing.get("token_budget", 2048)), 2048, 0, 1_000_000
        ),
        "recursive_scanning": bool(
            book.get("recursive_scanning", existing.get("recursive_scanning", True))
        ),
        "entries": entries,
        "raw": raw if isinstance(raw, dict) else {},
        "created_at": int(existing.get("created_at") or book.get("created_at") or _now_ms()),
        "updated_at": _now_ms(),
        "deleted": False,
    }
    _atomic_write_json(path, record)
    return record


def delete_lorebook(book_id: str) -> bool:
    bid = _clean_id(book_id)
    path = _books_dir() / f"{bid}.json"
    existing = _read_json_file(path)
    if not existing:
        return False
    existing["deleted"] = True
    existing["updated_at"] = _now_ms()
    _atomic_write_json(path, existing)
    return True


# ── 同步（Last-Write-Wins，和角色卡/会话同一套语义）─────────────────────────


def apply_sync_record(record: dict[str, Any]) -> bool:
    """客户端推上来的记录：本地更新就直接落盘；否则返回 False 让调用方跳过。"""
    if not isinstance(record, dict):
        return False
    bid = _clean_id(record.get("id"), "lb")
    in_ts = int(record.get("updated_at") or _now_ms())
    path = _books_dir() / f"{bid}.json"
    existing = _read_json_file(path)
    if existing and int(existing.get("updated_at") or 0) > in_ts:
        return False

    entries = _clean_entries(record.get("entries"))
    raw = record.get("raw") if isinstance(record.get("raw"), dict) else (
        existing.get("raw") if existing and isinstance(existing.get("raw"), dict) else {}
    )
    out = {
        "id": bid,
        "name": str(record.get("name") or (existing or {}).get("name") or "未命名世界书").strip()[:120],
        "scope": "character" if str(record.get("scope") or (existing or {}).get("scope") or "global") == "character" else "global",
        "character_ids": _normalize_character_ids(
            record.get("character_ids") if "character_ids" in record else (existing or {}).get("character_ids")
        ),
        "source_card_id": str(
            record.get("source_card_id") or (existing or {}).get("source_card_id") or ""
        ).strip()[:80],
        "enabled": bool(record.get("enabled", (existing or {}).get("enabled", True))),
        "scan_depth": _clamp_int(record.get("scan_depth", (existing or {}).get("scan_depth", 4)), 4, 0, 64),
        "token_budget": _clamp_int(
            record.get("token_budget", (existing or {}).get("token_budget", 2048)), 2048, 0, 1_000_000
        ),
        "recursive_scanning": bool(
            record.get("recursive_scanning", (existing or {}).get("recursive_scanning", True))
        ),
        "entries": entries,
        "raw": raw,
        "created_at": int(record.get("created_at") or (existing or {}).get("created_at") or in_ts),
        "updated_at": in_ts,
        "deleted": bool(record.get("deleted")),
    }
    _atomic_write_json(path, out)
    return True
