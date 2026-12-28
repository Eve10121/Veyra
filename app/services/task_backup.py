"""伙伴任务使用 SQLite 在线备份。先在隔离副本迁移、核对、撤权，最后才写回。"""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path

from services import task_store


def copy_database(source: Path, target: Path) -> None:
    """包括已提交但还在 WAL 中的页。写回现有库时由 SQLite 原子提交。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 10

    def check_lock(status, remaining, total):
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() >= deadline:
            raise OSError("任务库正被占用，请稍后重试")

    try:
        with (closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src,
              closing(sqlite3.connect(target)) as dst):
            src.backup(dst, pages=256, progress=check_lock, sleep=0.05)
    except sqlite3.Error as exc:
        raise OSError("无法复制伙伴任务库") from exc


def prepare(path: Path, reports: Path) -> None:
    """只处理已解压的临时文件。拒绝空库、结构异常、未来版本和损坏的备份。"""
    from services import game_tasks, task_manager

    try:
        with closing(sqlite3.connect(path)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if not 1 <= version <= len(task_store._MIGRATIONS):
                raise ValueError(f"不支持的伙伴任务备份版本 {version}")
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",) or db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("伙伴任务备份未通过完整性检查")
            # 与同版本的空库核对表、索引和约束，不能只相信 user_version。
            schema = "SELECT type,name,sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"
            with closing(sqlite3.connect(":memory:")) as expected:
                for migration in task_store._MIGRATIONS[:version]:
                    for statement in migration:
                        expected.execute(statement)
                if db.execute(schema).fetchall() != expected.execute(schema).fetchall():
                    raise ValueError("伙伴任务备份结构不匹配")
        store = task_store.TaskStore(path)
        game_tasks.recover_queues(store, reports, sync_scheduler=False)
        task_manager.recover_unfinished(store)
        with store.transaction() as db:
            if not db.execute("SELECT 1 FROM task_settings WHERE id=1").fetchone():
                raise ValueError("伙伴任务备份缺少开关信息")
            task_store.disarm(db, restored=True)
    except (sqlite3.Error, RuntimeError, LookupError, PermissionError) as exc:
        raise ValueError("伙伴任务备份无法读取或核对，未恢复") from exc
