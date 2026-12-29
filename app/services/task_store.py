"""伙伴委托的 SQLite 存储。每次事务独立连接，不跨线程共享连接或持有对话锁。"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator

from paths import DATA_DIR

DB_RELATIVE = Path("tasks/tasks.sqlite3")
DB_PATH = DATA_DIR / DB_RELATIVE

# 只在末尾追加迁移。用 execute 逐条执行，避免 executescript 隐式提交。
_MIGRATIONS = (
    (
        """CREATE TABLE tasks (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, goal TEXT NOT NULL, criteria TEXT NOT NULL,
            due_at REAL, follow_up_at REAL, rule_id TEXT, source_ref TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('pending','running','waiting','paused','completed','cancelled')),
            version INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL
        )""",
        "CREATE INDEX tasks_owner ON tasks(owner, updated_at DESC)",
        """CREATE TABLE steps (
            task_id TEXT REFERENCES tasks(id), position INTEGER NOT NULL,
            title TEXT NOT NULL, depends_on TEXT NOT NULL, executor TEXT NOT NULL,
            tool TEXT NOT NULL, target TEXT NOT NULL, input_ref TEXT NOT NULL,
            criteria TEXT NOT NULL, result_ref TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending', PRIMARY KEY(task_id, position)
        )""",
        """CREATE TABLE grants (
            id TEXT PRIMARY KEY, task_id TEXT NOT NULL, step INTEGER NOT NULL,
            tool TEXT NOT NULL, target TEXT NOT NULL, expires_at REAL NOT NULL,
            uses_left INTEGER NOT NULL CHECK(uses_left >= 0), issued_at REAL NOT NULL,
            revoked_at REAL, FOREIGN KEY(task_id, step) REFERENCES steps(task_id, position)
        )""",
        """CREATE UNIQUE INDEX current_grant ON grants(task_id, step) WHERE revoked_at IS NULL""",
        """CREATE TABLE runs (
            id TEXT PRIMARY KEY, task_id TEXT NOT NULL, step INTEGER NOT NULL,
            origin TEXT NOT NULL, rule_id TEXT, scheduled_at REAL, attempt INTEGER NOT NULL,
            retry_of TEXT UNIQUE REFERENCES runs(id), grant_id TEXT REFERENCES grants(id),
            tool TEXT NOT NULL, target TEXT NOT NULL, input_ref TEXT NOT NULL,
            started_at REAL NOT NULL, ended_at REAL, status TEXT NOT NULL,
            outcome TEXT, result_ref TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            FOREIGN KEY(task_id, step) REFERENCES steps(task_id, position),
            UNIQUE(rule_id, scheduled_at)
        )""",
        "CREATE INDEX task_runs ON runs(task_id, started_at)",
        """CREATE UNIQUE INDEX active_run ON runs(task_id) WHERE status IN ('running','needs_review')""",
        """CREATE TABLE events (
            id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
            run_id TEXT REFERENCES runs(id), at REAL NOT NULL, actor TEXT NOT NULL,
            action TEXT NOT NULL, old_status TEXT NOT NULL, new_status TEXT NOT NULL,
            reason TEXT NOT NULL, evidence_ref TEXT NOT NULL, version INTEGER NOT NULL
        )""",
        "CREATE INDEX task_events ON events(task_id, id)",
    ),
    (
        "ALTER TABLE runs ADD COLUMN stop_requested_at REAL",
        """CREATE TABLE game_run_items (
            run_id TEXT NOT NULL REFERENCES runs(id), game_id TEXT NOT NULL, name TEXT NOT NULL,
            position INTEGER NOT NULL, status TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '', report_ref TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(run_id,game_id), UNIQUE(run_id,position)
        )""",
    ),
    (
        "ALTER TABLE tasks ADD COLUMN utc_offset TEXT NOT NULL DEFAULT '+08:00'",
        "ALTER TABLE tasks ADD COLUMN cadence TEXT NOT NULL DEFAULT 'none'",
        "ALTER TABLE tasks ADD COLUMN reminder_time TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE tasks ADD COLUMN reminder_until REAL",
        """CREATE TABLE task_drafts (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, created_at REAL NOT NULL, body TEXT NOT NULL
        )""",
        "CREATE INDEX draft_owner ON task_drafts(owner,created_at)",
        "CREATE TABLE task_outputs (run_id TEXT PRIMARY KEY REFERENCES runs(id), content TEXT NOT NULL)",
    ),
    (
        # M3 的确认页只承诺保存时间。升级不替用户打开旧计划。
        "ALTER TABLE tasks ADD COLUMN followup_enabled INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE tasks ADD COLUMN muted_until REAL",
        "ALTER TABLE tasks ADD COLUMN rebooked INTEGER NOT NULL DEFAULT 0",
        "CREATE INDEX tasks_followup ON tasks(follow_up_at) WHERE followup_enabled=1",
        """CREATE TABLE task_followups (
            task_id TEXT NOT NULL REFERENCES tasks(id), scheduled_at REAL NOT NULL,
            claimed_at REAL NOT NULL, version INTEGER NOT NULL, channel TEXT NOT NULL,
            PRIMARY KEY(task_id, scheduled_at)
        )""",
        "CREATE INDEX followup_day ON task_followups(task_id,claimed_at)",
    ),
    (
        """CREATE TABLE task_settings (
            id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
            revision INTEGER NOT NULL
        )""",
        "INSERT INTO task_settings VALUES(1,1,1)",
    ),
    (
        # 处理状态与脚本结果分开保存。游戏日取自战报，不能用文件所在的自然日推断。
        "ALTER TABLE game_run_items ADD COLUMN business_date TEXT",
        "ALTER TABLE game_run_items ADD COLUMN handled_at REAL",
        "ALTER TABLE game_run_items ADD COLUMN resolved_by TEXT REFERENCES runs(id)",
        """CREATE INDEX unresolved_games ON game_run_items(game_id,business_date)
           WHERE status='failed' AND resolved_by IS NULL""",
    ),
)


def enabled(db: sqlite3.Connection) -> bool:
    return bool(db.execute("SELECT enabled FROM task_settings WHERE id=1").fetchone()[0])


def require_enabled(db: sqlite3.Connection) -> None:
    if not enabled(db):
        raise PermissionError("伙伴委托已关闭，可在任务中心重新开启")


def disarm(db: sqlite3.Connection, *, restored: bool = False) -> None:
    """撤销未使用的许可，作废旧卡片。保留约定时刻，重新开启也不补发。"""
    now = time.time()
    # 快照里的版本可能比浏览器当前持有的版本更旧，不能只在快照版本上加一。
    floor = int(now * 1_000_000) if restored else 0
    db.execute("UPDATE task_settings SET enabled=0,revision=max(revision+1,?)", (floor,))
    db.execute("UPDATE grants SET revoked_at=? WHERE revoked_at IS NULL", (now,))
    db.execute("""UPDATE tasks SET followup_enabled=0,rebooked=0,muted_until=NULL,
                  version=max(version+1,?)""", (floor,))
    db.execute("""INSERT INTO events(task_id,at,actor,action,old_status,new_status,reason,evidence_ref,version)
                  SELECT id,?,'system',?,status,status,'原授权失效，需重新确认跟进','',version
                  FROM tasks WHERE status NOT IN ('completed','cancelled')""",
               (now, "restore" if restored else "disable"))
    if restored:
        db.execute("UPDATE task_drafts SET id=lower(hex(randomblob(16)))")


class TaskStore:
    def __init__(self, path: Path = DB_PATH):
        self.path = Path(path)
        self._local = threading.local()
        self._access = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if not 0 <= version <= len(_MIGRATIONS):
                raise RuntimeError(f"不支持的伙伴任务数据库版本 {version}")
            for index in range(version, len(_MIGRATIONS)):
                for statement in _MIGRATIONS[index]:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {index + 1}")

    def settings(self) -> dict:
        with self.transaction(write=False) as db:
            row = db.execute("SELECT enabled,revision FROM task_settings WHERE id=1").fetchone()
            return {"enabled": bool(row["enabled"]), "revision": row["revision"]}

    def set_enabled(self, value: bool, revision: int) -> dict:
        if type(value) is not bool or type(revision) is not int:
            raise ValueError("请指定开关状态和版本")
        with self.transaction() as db:
            current = self.settings()
            if revision != current["revision"]:
                raise ValueError("开关已更新，请刷新后再试")
            if current["enabled"] != value:
                if value:
                    db.execute("UPDATE task_settings SET enabled=1,revision=revision+1")
                else:
                    disarm(db)
            return self.settings()

    @contextmanager
    def maintenance(self):
        """恢复时阻止宿主的其他请求进入，执行中的结果必须留在原库。"""
        with self._access:
            with self.transaction(write=False) as db:
                if db.execute("SELECT 1 FROM runs WHERE status='running' LIMIT 1").fetchone():
                    raise RuntimeError("有委托正在执行，请等待收尾后再恢复")
            yield

    @contextmanager
    def transaction(self, *, write: bool = True) -> Iterator[sqlite3.Connection]:
        # 组合建单、一次性授权和领取时共享外层事务。任何内层失败都必须整体回滚。
        current = getattr(self._local, "connection", None)
        if current is not None:
            try:
                yield current
            except BaseException:
                self._local.failed = True
                raise
            return
        # 先取得写锁再校验版本、查重和扣次数。异常退出由连接上下文回滚。
        with self._access, closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            if not write:
                db.execute("PRAGMA query_only = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self._local.connection = db
            self._local.failed = False
            try:
                yield db
                if self._local.failed:
                    raise RuntimeError("内部任务操作失败，已回滚事务")
            finally:
                self._local.connection = None
