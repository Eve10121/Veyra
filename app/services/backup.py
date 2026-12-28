r"""数据备份：把「丢了就没了」的那几块打成 zip，放在 `data\backups\`。

备份什么（2026-11-22 定的范围）：

- `data\memory\`     —— 会话、归档、档案、长期笔记（她的记忆，最重要）
- `data\persona\`    —— 人设
- `data\config\`     —— 界面 / 扩展 / 模型 / 语音配置
- `data\tasks\tasks.sqlite3` —— 伙伴委托、成果与执行历史的 SQLite 一致性快照
- `data\extensions\` —— 扩展自己的状态（MAA 的 debug 日志和截图除外）

**不**备份什么，以及为什么：

- `data\cache\` / `data\logs\` / `data\media\`：缓存和聊天图片，能重建或体积大；
- `config\secret.json`（API Key）和 `config\server.token`：备份可能被丢到网盘或拷给别人，
  不带密钥更安全；换台机器恢复后重填一次 Key 即可；
- `extensions\*\data\core\debug\**`、`*.log`、`__pycache__`：MAA 的调试垃圾就有 39 MB。

恢复的规矩：

- 先给当前状态打一份 `before-restore`（不受最小间隔限制），恢复是可逆的；
- zip 里的成员必须在上面那几个目录里，带 `..` 或绝对路径一律拒绝（zip slip）；
- **不自动重启服务**：配置和记忆是启动时读的，页面会提示「重启后生效」。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

from paths import DATA_DIR
from services import task_backup
from services.task_store import DB_RELATIVE

ROOT = DATA_DIR / "backups"
_archive_lock = threading.RLock()

# 进备份的顶层目录（相对 data\）
BACKUP_DIRS = ("memory", "persona", "config", "extensions", "theater")

# 在 config\ 里永远不带的两个：密钥和访问令牌
SKIP_NAMES = {"secret.json", "server.token"}

# 这些后缀/片段不算"状态"，是日志与缓存
SKIP_SUFFIXES = (".log",)
SKIP_PARTS = {"__pycache__", ".pytest_cache"}

# 扩展的调试目录（MAA 往这里写截图和 asst.log，一份就几十 MB）
SKIP_PREFIXES = (("extensions", "maa", "data", "core", "debug"),)

DEFAULT_KEEP = 10
AUTO_MAX_AGE_DAYS = 7.0

# backup-YYYYmmdd-HHMMSS-<reason>[-N]；reason 自己可能带 "-"（如 before-restore）
_STEM = re.compile(r"^backup-\d{8}-\d{6}-(?P<reason>.+?)(?:-\d+)?$")


def _root() -> Path:
    """备份目录；测试里可以改 `backup.ROOT`。"""
    return Path(ROOT)


def _should_skip(rel: Path) -> bool:
    """相对 data\\ 的路径要不要跳过。"""
    parts = rel.parts
    if not parts or parts[0] not in BACKUP_DIRS:
        return True
    if any(part in SKIP_PARTS for part in parts):
        return True
    name = rel.name
    if parts[0] in {"config", "theater"} and name in SKIP_NAMES:
        return True
    if ".bak-" in name:
        return True
    if name.lower().endswith(SKIP_SUFFIXES):
        return True
    for prefix in SKIP_PREFIXES:
        if tuple(parts[: len(prefix)]) == prefix:
            return True
    return False


def _iter_files() -> list[Path]:
    """要进备份的文件的绝对路径（按 data\\ 下的相对路径排好序）。"""
    root = Path(DATA_DIR)
    picked: list[Path] = []
    for top in BACKUP_DIRS:
        base = root / top
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_PARTS)
            for filename in sorted(filenames):
                full = Path(dirpath) / filename
                rel = full.relative_to(root)
                if _should_skip(rel):
                    continue
                picked.append(full)
    return picked


def _entry(abs_path: Path) -> zipfile.ZipInfo:
    """写进 zip 的条目名统一用 `/`，时间戳用文件自己的 mtime。"""
    rel = abs_path.relative_to(Path(DATA_DIR))
    info = zipfile.ZipInfo(rel.as_posix())
    mtime = datetime.fromtimestamp(abs_path.stat().st_mtime)
    info.date_time = (mtime.year, mtime.month, mtime.day, mtime.hour, mtime.minute, mtime.second)
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def create(reason: str = "manual", *, min_interval: float = 0.0, force: bool = False) -> dict | None:
    """打一份备份。

    `min_interval`（秒）内已经有一份就别重复打（返回 None）—— 聊天里频繁触发的场景用得上；
    `force=True` 无视这个间隔（恢复前那份安全备份用它）。
    """
    with _archive_lock:
        return _create(reason, min_interval=min_interval, force=force)


def _create(reason, *, min_interval, force):
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    items = list_items(limit=1)
    if not force and min_interval > 0 and items:
        newest = items[0]
        if time.time() - newest["ts"] < min_interval:
            return None

    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe_reason = "".join(ch for ch in str(reason) if ch.isalnum() or ch in "-_") or "manual"
    target = root / f"backup-{stamp}-{safe_reason}.zip"
    # 同一秒里连打两份（手动 + 恢复前的安全备份）时不许互相覆盖
    suffix = 2
    while target.exists():
        target = root / f"backup-{stamp}-{safe_reason}-{suffix}.zip"
        suffix += 1

    files = _iter_files()
    # 不遍历 tasks 目录。在线库、日志及其他临时文件都不能直接入包。
    with tempfile.TemporaryDirectory(dir=root) as work:
        staged = Path(work) / target.name
        with zipfile.ZipFile(staged, "w", zipfile.ZIP_DEFLATED) as zf:
            source = Path(DATA_DIR) / DB_RELATIVE
            if source.is_file():
                snapshot = Path(work) / "snapshot.sqlite3"
                task_backup.copy_database(source, snapshot)
                zf.write(snapshot, DB_RELATIVE.as_posix())
            for path in files:
                try:
                    data = path.read_bytes()
                    if path.name == "mcp_servers.json" and path.parent.name == "config":
                        from services import mcp_hub

                        data = mcp_hub.redact_config_for_backup(data.decode("utf-8")).encode("utf-8")
                    zf.writestr(_entry(path), data)
                except (OSError, ValueError):
                    continue
            file_count = len(zf.filelist)
        staged.replace(target)

    size = target.stat().st_size
    prune()
    return {
        "id": target.stem,
        "name": target.name,
        "path": str(target),
        "ts": target.stat().st_mtime,
        "when": datetime.fromtimestamp(target.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "mb": round(size / (1024 * 1024), 2),
        "files": file_count,
        "reason": safe_reason,
    }


def list_items(limit: int = DEFAULT_KEEP) -> list[dict]:
    """按时间倒序列出备份（新的在前）。"""
    root = _root()
    if not root.is_dir():
        return []
    rows: list[dict] = []
    for path in root.glob("backup-*.zip"):
        try:
            stat = path.stat()
        except OSError:
            continue
        stem = path.stem
        # backup-20261122-151233-manual / -manual-2 / -before-restore（reason 自己也可能带 -）
        found = _STEM.match(stem)
        reason = found.group("reason") if found else "manual"
        rows.append(
            {
                "id": stem,
                "name": path.name,
                "path": str(path),
                "ts": stat.st_mtime,
                "when": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "mb": round(stat.st_size / (1024 * 1024), 2),
                "reason": reason,
            }
        )
    rows.sort(key=lambda row: row["ts"], reverse=True)
    return rows[:limit]


def prune(keep: int = DEFAULT_KEEP) -> int:
    """只留最近 keep 份（`before-restore` 也一起参与淘汰）。返回删掉几份。"""
    root = _root()
    if not root.is_dir():
        return 0
    paths = sorted(root.glob("backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for path in paths[keep:]:
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def ensure_recent(max_age_days: float = AUTO_MAX_AGE_DAYS, reason: str = "auto") -> dict | None:
    """启动时调：最近一份太旧（或根本没有）就打一份，不然返回 None。"""
    items = list_items(limit=1)
    if items and (time.time() - items[0]["ts"]) < max_age_days * 86400:
        return None
    return create(reason)


def _safe_target(root: Path, name: str) -> Path:
    """zip 成员 → 落盘路径；越界（绝对路径 / `..` / 不在白名单）直接拒绝。"""
    if not name or name.endswith("/"):
        raise ValueError(f"备份里有目录条目：{name}")
    rel = Path(name.replace("\\", "/"))
    parts = rel.parts
    if rel.is_absolute() or any(part in ("..", "") for part in parts):
        raise ValueError(f"备份里有可疑路径：{name}")
    if not parts or (parts[0] not in BACKUP_DIRS and rel != DB_RELATIVE):
        raise ValueError(f"备份里出现了不在白名单的路径：{name}")
    if parts[0] in {"config", "theater"} and rel.name.lower() in SKIP_NAMES:
        raise ValueError("备份不能覆盖本机凭据")
    # 备用校验：解析后的路径必须仍在 data 之下
    resolved = (root / rel).resolve()
    if root.resolve() not in resolved.parents and resolved != root.resolve():
        raise ValueError(f"备份路径越界：{name}")
    return resolved


def _review_schedules(data: bytes) -> bytes:
    """旧工作权限不能带到恢复后的机器。普通周期简报从下一次开始。"""
    from services import scheduler

    config = json.loads(data)
    if not isinstance(config, dict) or not isinstance(config.get("tasks"), list):
        raise ValueError("备份中的定时任务格式有误")
    for rule in config["tasks"]:
        if not isinstance(rule, dict):
            raise ValueError("备份中的定时任务格式有误")
        schedule = rule.get("schedule") or rule
        if not isinstance(schedule, dict):
            raise ValueError("备份中的定时周期格式有误")
        if rule.get("allow_work_tools") or str(schedule.get("kind")).strip().lower() == "once":
            rule["enabled"] = False
        # 必须保存实际下一次时刻。写零会让每次读取都把周期推到未来。
        next_run = scheduler.compute_next_run(schedule) if rule.get("enabled", True) else 0
        rule.update(allow_work_tools=False, next_run_at=next_run)
    return json.dumps(config, ensure_ascii=False, indent=2).encode("utf-8")


def _clear_top(folder: Path) -> None:
    # 凭据不进包，恢复时也不能随旧配置一起被删除。
    if folder.name in {"config", "theater"} and folder.is_dir():
        for child in folder.iterdir():
            if child.name.lower() in SKIP_NAMES:
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
    else:
        shutil.rmtree(folder, ignore_errors=True)


def restore(backup_id: str) -> dict:
    """校验通过后先留安全副本。旧包没有委托快照时保留本机任务库。"""
    with _archive_lock:
        target = path_for(backup_id)
        if not target:
            raise FileNotFoundError(backup_id)
        try:
            with zipfile.ZipFile(target) as zf, tempfile.TemporaryDirectory(dir=_root()) as work:
                return _restore(backup_id, zf, Path(work))
        except zipfile.BadZipFile as exc:
            raise ValueError("备份压缩包已损坏") from exc


def _restore(backup_id, zf, work):
    data_root = Path(DATA_DIR).resolve()
    targets = {}
    snapshot = None
    schedules = None
    if zf.testzip() is not None:
        raise ValueError("备份压缩包校验失败")
    for info in zf.infolist():
        dest = _safe_target(data_root, info.filename)
        rel = dest.relative_to(data_root)
        if rel in targets:
            raise ValueError("备份包含重复文件")
        targets[rel] = info
        if rel == DB_RELATIVE:
            snapshot = work / "snapshot.sqlite3"
            with zf.open(info) as src, snapshot.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            task_backup.prepare(snapshot, data_root / "games" / "reports")
        elif rel == Path("config/schedules.json"):
            schedules = _review_schedules(zf.read(info))

    safety = create("before-restore", force=True)
    cleared: set[str] = set()
    for rel, info in targets.items():
        if rel == DB_RELATIVE:
            continue
        top = rel.parts[0]
        if top not in cleared:
            _clear_top(data_root / top)
            cleared.add(top)
        dest = data_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(schedules if rel == Path("config/schedules.json") else zf.read(info))
    if snapshot:
        task_backup.copy_database(snapshot, data_root / DB_RELATIVE)
        cleared.add("tasks")

    return {
        "ok": True,
        "id": backup_id,
        "restored": len(targets),
        "tasks_restored": bool(snapshot),
        "schedules_review": schedules is not None,
        "dirs": sorted(cleared),
        "safety": safety,
        "need_restart": True,
    }


_SAFE_ID = re.compile(r"^backup-\d{8}-\d{6}-[A-Za-z0-9_-]+$")


def path_for(backup_id: str) -> Path | None:
    """按 id 找 zip（下载路由用）；id 不合法或文件不在都给 None。"""
    text = str(backup_id or "").strip()
    if not _SAFE_ID.match(text):
        return None
    target = _root() / f"{text}.zip"
    return target if target.is_file() else None


def describe() -> dict:
    """给页面用的一份概览。"""
    items = list_items()
    return {
        "dir": str(_root()),
        "items": items,
        "count": len(items),
        "auto_age_days": AUTO_MAX_AGE_DAYS,
        "newest": items[0] if items else None,
        "backup_dirs": list(BACKUP_DIRS),
        "task_snapshot": DB_RELATIVE.as_posix(),
    }
