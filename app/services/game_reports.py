r"""游戏日常运行战报与日志存储。

落盘位置：data/games/reports/YYYY-MM-DD/<game_id>-<HHMMSS>-<ms>[-<run_id>].json
自动清理超过 7 天的旧日期目录，避免长期堆积。
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from paths import DATA_DIR

logger = logging.getLogger("game_reports")

REPORTS_DIR: Path = DATA_DIR / "games" / "reports"
RETENTION_DAYS = 7
MAX_TAIL_LINES = 80

_DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _root(base_dir: Path | None = None) -> Path:
    return Path(base_dir) if base_dir is not None else REPORTS_DIR


def _clip_logs(lines: Any, limit: int = MAX_TAIL_LINES) -> list[str]:
    if isinstance(lines, str):
        raw = lines.splitlines()
    elif isinstance(lines, (list, tuple)):
        raw = [str(item) for item in lines]
    else:
        raw = []
    if len(raw) > limit:
        raw = raw[-limit:]
    return [line[:500] for line in raw]


def prune_old_reports(
    *,
    keep_days: int = RETENTION_DAYS,
    now: datetime | None = None,
    base_dir: Path | None = None,
) -> int:
    """删除早于 keep_days 天的日期目录，返回已删除目录数。"""
    root = _root(base_dir)
    if not root.is_dir():
        return 0
    ref = (now or datetime.now()).date()
    cutoff = ref - timedelta(days=max(1, int(keep_days)))
    removed = 0
    for child in root.iterdir():
        if not child.is_dir() or not _DATE_DIR_RE.match(child.name):
            continue
        try:
            day = datetime.strptime(child.name, "%Y-%m-%d").date()
        except ValueError:
            continue
        if day < cutoff:
            try:
                shutil.rmtree(child)
                removed += 1
            except OSError:
                logger.warning("清理旧游戏战报目录失败：%s", child, exc_info=True)
    return removed


def save_report(
    record: dict[str, Any],
    *,
    now: datetime | None = None,
    base_dir: Path | None = None,
) -> Path:
    """写入单次游戏执行战报并自动清理 7 天前旧目录。"""
    ts = now or datetime.now()
    root = _root(base_dir)
    day_str = ts.strftime("%Y-%m-%d")
    day_dir = root / day_str
    day_dir.mkdir(parents=True, exist_ok=True)

    game_id = str(record.get("game_id") or "unknown").strip() or "unknown"
    safe_id = _SAFE_ID_RE.sub("_", game_id)[:40] or "game"
    stamp = ts.strftime("%H%M%S") + f"-{ts.microsecond // 1000:03d}"
    run_id = str(record.get("run_id") or "")
    suffix = "-" + _SAFE_ID_RE.sub("_", run_id)[:40] if run_id else ""
    filename = f"{safe_id}-{stamp}{suffix}.json"
    path = day_dir / filename

    payload = {
        "id": path.stem,
        "run_id": run_id,
        "owner": str(record.get("owner") or ""),
        "date": day_str,
        "game_id": game_id,
        "name": str(record.get("name") or game_id),
        "business_date": str(record.get("business_date") or day_str),
        "started_at": str(record.get("started_at") or ts.strftime("%Y-%m-%d %H:%M:%S")),
        "finished_at": str(record.get("finished_at") or ts.strftime("%Y-%m-%d %H:%M:%S")),
        "duration_s": round(float(record.get("duration_s") or 0.0), 1),
        "ok": bool(record.get("ok")),
        "exit_code": int(record["exit_code"]) if record.get("exit_code") is not None else None,
        "summary": str(record.get("summary") or "").strip(),
        "tail_logs": _clip_logs(record.get("tail_logs")),
        "error": str(record.get("error") or "").strip(),
    }

    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)

    prune_old_reports(now=ts, base_dir=root)
    return path


def read_linked(ref: str, owner: str, run_id: str, game_id: str, *, base_dir: Path | None = None) -> dict | None:
    """只按持久化引用取战报，同时核对归属、执行和游戏，避免误取同名文件。"""
    day, _, filename = ref.partition("/")
    if not _DATE_DIR_RE.fullmatch(day) or not re.fullmatch(r"[a-zA-Z0-9_-]+\.json", filename):
        return None
    try:
        data = json.loads((_root(base_dir) / day / filename).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (isinstance(data, dict) and data.get("run_id") == run_id and data.get("owner") == owner
            and data.get("game_id") == game_id and type(data.get("ok")) is bool):
        return data
    return None


def list_reports(
    *,
    game_id: str = "",
    days: int = RETENTION_DAYS,
    limit: int = 50,
    now: datetime | None = None,
    base_dir: Path | None = None,
    owner: str | None = None,
) -> list[dict[str, Any]]:
    """按时间倒序返回最近 days 天内的战报。"""
    root = _root(base_dir)
    if not root.is_dir():
        return []
    ref = (now or datetime.now()).date()
    cutoff = ref - timedelta(days=max(1, int(days)))
    wanted = str(game_id or "").strip().lower()
    cap = max(1, min(int(limit or 50), 200))

    day_dirs: list[Path] = []
    for child in root.iterdir():
        if not child.is_dir() or not _DATE_DIR_RE.match(child.name):
            continue
        try:
            day = datetime.strptime(child.name, "%Y-%m-%d").date()
        except ValueError:
            continue
        if day >= cutoff:
            day_dirs.append(child)
    day_dirs.sort(key=lambda p: p.name, reverse=True)

    items: list[dict[str, Any]] = []
    for day_dir in day_dirs:
        files = sorted(day_dir.glob("*.json"), key=lambda p: p.name, reverse=True)
        for file in files:
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            if owner is not None and data.get("owner") and data["owner"] != owner:
                continue
            if wanted and str(data.get("game_id") or "").lower() != wanted:
                continue
            items.append(data)
            if len(items) >= cap:
                return items
    return items


def latest_by_game(
    *,
    days: int = RETENTION_DAYS,
    now: datetime | None = None,
    base_dir: Path | None = None,
    owner: str | None = None,
) -> dict[str, dict[str, Any]]:
    """返回每款游戏最近一条战报。"""
    latest: dict[str, dict[str, Any]] = {}
    for item in list_reports(days=days, limit=200, now=now, base_dir=base_dir, owner=owner):
        gid = str(item.get("game_id") or "").strip()
        if gid and gid not in latest:
            latest[gid] = item
    return latest
