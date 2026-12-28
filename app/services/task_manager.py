"""伙伴委托服务。调用方从宿主取得人格，用户操作传入看到的版本，执行器只处理新领取的 run。"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from pathlib import PureWindowsPath
from sqlite3 import Connection, Row
from typing import Callable
from uuid import uuid4

from services.task_store import TaskStore, require_enabled

_TERMINAL = {"completed", "cancelled"}
_RETRYABLE = {"failed", "partial", "interrupted", "stopped"}


class Conflict(ValueError):
    """任务已改变或当前状态不允许此操作。"""


@dataclass(frozen=True)
class Step:
    title: str
    criteria: str
    executor: str = "user"
    tool: str = ""
    target: str = ""
    input_ref: str = ""
    depends_on: tuple[int, ...] = ()


@dataclass(frozen=True)
class Claim:
    run: dict
    created: bool  # False 表示重复投递，仅返回历史快照，严禁调用工具。


def _time(value: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("时间必须为有效的 Unix 时间戳")
    return float(value)


def _validate_scope(executor: str, tool: str, target: str) -> None:
    if executor == "user" and not tool and not target:
        return
    if executor == "agent" and tool == "game_queue_run":
        if all(re.fullmatch(r"[a-zA-Z0-9_-]+", game) for game in target.split(",")):
            return
    if executor == "agent" and tool == "kb_read":
        base, _, relative = target.partition(":")
        path = PureWindowsPath(relative)
        if (base.strip() and path.parts and not path.anchor and ".." not in path.parts
                and "*" not in target and "?" not in target and ":" not in relative):
            return
    raise PermissionError("只允许用户参与、指定游戏 ID 和指定知识库文件读取")


def _step(db: Connection, task_id: str, number: int) -> Row:
    if type(number) is not int or number < 1:
        raise ValueError("步骤编号从 1 开始")
    row = db.execute("SELECT * FROM steps WHERE task_id=? AND position=?", (task_id, number)).fetchone()
    if row is None:
        raise LookupError("没有此步骤")
    return row


def _run(db: Connection, task_id: str, run_id: str) -> Row:
    row = db.execute("SELECT * FROM runs WHERE task_id=? AND id=?", (task_id, run_id)).fetchone()
    if row is None:
        raise LookupError("没有此执行记录")
    return row


def _revoke(db: Connection, task_id: str, now: float) -> None:
    db.execute("UPDATE grants SET revoked_at=? WHERE task_id=? AND revoked_at IS NULL", (now, task_id))


def _has_unfinished(db: Connection, task_id: str) -> bool:
    return db.execute(
        "SELECT 1 FROM runs WHERE task_id=? AND status IN ('running','needs_review')", (task_id,)
    ).fetchone() is not None


def _event(
    db: Connection, task: Row, now: float, actor: str, action: str, *,
    status: str = "", run_id: str | None = None, reason: str = "", evidence: str = "",
) -> None:
    """同一事务内推进版本、写入审计记录、清理终态的跟进和授权。"""
    new = status or task["status"]
    version = task["version"] + 1
    db.execute("UPDATE tasks SET status=?, version=?, updated_at=? WHERE id=?", (new, version, now, task["id"]))
    if new in _TERMINAL:
        db.execute("""UPDATE tasks SET follow_up_at=NULL, cadence='none', followup_enabled=0,
                      muted_until=NULL, rebooked=0 WHERE id=?""", (task["id"],))
        _revoke(db, task["id"], now)
    db.execute(
        """INSERT INTO events(task_id,run_id,at,actor,action,old_status,new_status,reason,evidence_ref,version)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (task["id"], run_id, now, actor, action, task["status"] if version > 1 else "", new, reason, evidence, version),
    )


class TaskManager:
    """每个实例固定一个伙伴人格。授权是额外限制，执行工具仍须通过宿主原有闸门。"""

    def __init__(
        self, store: TaskStore, owner: str, *,
        tool_allowed: Callable[[str, str, str | None], bool] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        if not owner.startswith("web:") or not owner[4:].strip():
            raise PermissionError("需要伙伴人格")
        self._owner = owner
        self._store = store
        self._tool_allowed = tool_allowed
        self._clock = clock

    def _task(self, db: Connection, task_id: str) -> Row:
        row = db.execute("SELECT * FROM tasks WHERE owner=? AND id=?", (self._owner, task_id)).fetchone()
        if row is None:
            raise LookupError("没有此委托")
        return row

    def _checked(self, db: Connection, task_id: str, version: int) -> Row:
        require_enabled(db)
        task = self._task(db, task_id)
        if type(version) is not int or task["version"] != version:
            raise Conflict("委托已更新，请刷新后重试")
        return task

    def list_tasks(self) -> list[dict]:
        with self._store.transaction(write=False) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM tasks WHERE owner=? ORDER BY updated_at DESC, id", (self._owner,)
            )]

    def get(self, task_id: str) -> dict:
        with self._store.transaction(write=False) as db:
            result = dict(self._task(db, task_id))
            for table, order in (("steps", "position"), ("runs", "rowid"), ("grants", "rowid"), ("events", "id")):
                result[table] = [dict(r) for r in db.execute(
                    f"SELECT * FROM {table} WHERE task_id=? ORDER BY {order}", (task_id,)
                )]
            for step in result["steps"]:
                step["depends_on"] = json.loads(step["depends_on"])
            return result

    def create(
        self, goal: str, criteria: str, steps: list[Step], *, confirmed: bool,
        due_at: float | None = None, follow_up_at: float | None = None,
        rule_id: str | None = None, source_ref: str = "",
    ) -> str:
        if confirmed is not True:
            raise PermissionError("只有用户明确委托才可建任务")
        if not goal.strip() or not criteria.strip() or not steps:
            raise ValueError("需要目标、完成条件和至少一个步骤")
        if rule_id is not None and (not rule_id.strip() or len(steps) != 1 or steps[0].executor != "agent"):
            raise ValueError("周期委托必须对应一条规则和一个自动步骤")
        for value in (due_at, follow_up_at):
            if value is not None:
                _time(value)
        task_id = uuid4().hex
        now = self._clock()
        with self._store.transaction() as db:
            require_enabled(db)
            db.execute(
                """INSERT INTO tasks(id,owner,goal,criteria,due_at,follow_up_at,rule_id,source_ref,
                                     status,version,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,'pending',0,?,?)""",
                (task_id, self._owner, goal, criteria, due_at, follow_up_at, rule_id, source_ref, now, now),
            )
            for i, step in enumerate(steps, 1):
                if not step.title.strip() or not step.criteria.strip():
                    raise ValueError("步骤缺少名称或完成判据")
                if any(type(dep) is not int or not 1 <= dep < i for dep in step.depends_on):
                    raise ValueError("依赖只能指向本委托中更早的步骤")
                _validate_scope(step.executor, step.tool, step.target)
                db.execute(
                    """INSERT INTO steps(task_id,position,title,criteria,depends_on,executor,tool,target,input_ref)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (task_id, i, step.title, step.criteria, json.dumps(step.depends_on), step.executor,
                     step.tool, step.target, step.input_ref),
                )
            _event(db, self._task(db, task_id), now, "user", "create", evidence=source_ref)
        return task_id

    def transition(self, task_id: str, action: str, *, version: int, reason: str = "") -> None:
        transitions = {
            "pause": ({"pending", "running", "waiting"}, "paused"),
            "resume": ({"waiting", "paused"}, "pending"),
            "cancel": ({"pending", "running", "paused", "waiting"}, "cancelled"),
        }
        with self._store.transaction() as db:
            task = self._checked(db, task_id, version)
            if action not in transitions or task["status"] not in transitions[action][0]:
                raise Conflict("当前状态不能执行该操作")
            if action == "resume" and _has_unfinished(db, task_id):
                raise Conflict("请先等待执行结束或核对上次结果")
            _event(db, task, self._clock(), "user", action, status=transitions[action][1], reason=reason)

    def change_scope(
        self, task_id: str, step: int, *, version: int, tool: str, target: str, input_ref: str = "",
    ) -> None:
        with self._store.transaction() as db:
            task = self._checked(db, task_id, version)
            item = _step(db, task_id, step)
            if task["status"] in _TERMINAL or _has_unfinished(db, task_id):
                raise Conflict("当前步骤不能更改执行范围")
            if item["status"] == "succeeded" and not task["rule_id"]:
                raise Conflict("已完成的步骤不能改变范围")
            _validate_scope(item["executor"], tool, target)
            now = self._clock()
            _revoke(db, task_id, now)
            db.execute("""UPDATE steps SET tool=?,target=?,input_ref=?,status='pending',result_ref=''
                          WHERE task_id=? AND position=?""",
                       (tool, target, input_ref, task_id, step))
            _event(db, task, now, "user", "change_scope", reason=f"步骤 {step}，撤销旧授权")

    def grant(self, task_id: str, step: int, *, version: int, expires_at: float, uses: int = 1) -> str:
        """只能对用户看过的步骤版本授权，工具和对象取自该步骤。"""
        if type(uses) is not int or uses < 1:
            raise ValueError("授权次数必须是正整数")
        with self._store.transaction() as db:
            task = self._checked(db, task_id, version)
            item = _step(db, task_id, step)
            now = self._clock()
            if task["status"] in _TERMINAL or item["executor"] != "agent" or _time(expires_at) <= now:
                raise Conflict("该授权无效")
            grant_id = uuid4().hex
            db.execute("UPDATE grants SET revoked_at=? WHERE task_id=? AND step=? AND revoked_at IS NULL",
                       (now, task_id, step))
            db.execute(
                """INSERT INTO grants(id,task_id,step,tool,target,expires_at,uses_left,issued_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (grant_id, task_id, step, item["tool"], item["target"], expires_at, uses, now),
            )
            _event(db, task, now, "user", "grant", evidence=grant_id)
            return grant_id

    def revoke(self, task_id: str, grant_id: str, *, version: int) -> None:
        with self._store.transaction() as db:
            task = self._checked(db, task_id, version)
            now = self._clock()
            if not db.execute("UPDATE grants SET revoked_at=? WHERE task_id=? AND id=? AND revoked_at IS NULL",
                              (now, task_id, grant_id)).rowcount:
                raise Conflict("没有有效授权")
            _event(db, task, now, "user", "revoke", evidence=grant_id)

    def _consume_grant(self, db: Connection, task: Row, item: Row) -> str | None:
        if item["executor"] == "user":
            return None
        _validate_scope(item["executor"], item["tool"], item["target"])
        if not self._tool_allowed or not self._tool_allowed(item["tool"], item["target"], task["rule_id"]):
            raise PermissionError("当前会话或工具策略不允许执行")
        grant = db.execute(
            """SELECT id FROM grants WHERE task_id=? AND step=? AND tool=? AND target=?
               AND revoked_at IS NULL AND expires_at>? AND uses_left>0""",
            (task["id"], item["position"], item["tool"], item["target"], self._clock()),
        ).fetchone()
        if grant is None:
            raise PermissionError("缺少有效的步骤授权")
        db.execute("UPDATE grants SET uses_left=uses_left-1 WHERE id=?", (grant["id"],))
        return grant["id"]

    def claim_run(
        self, task_id: str, step: int, *, version: int, rule_id: str | None = None,
        scheduled_at: float | None = None, retry_of: str | None = None, reason: str = "",
    ) -> Claim:
        """原子领取。重复的周期投递或重试返回原记录，不能再次派发。"""
        origin = "manual"
        if rule_id is not None or scheduled_at is not None:
            if not rule_id or scheduled_at is None or retry_of is not None:
                raise ValueError("周期触发需同时提供规则和原计划时刻，不能混用重试")
            scheduled_at = _time(scheduled_at)
            origin = "schedule"
        elif retry_of is not None:
            if not retry_of or not reason.strip():
                raise ValueError("重试需指定原执行和原因")
            origin = "retry"

        with self._store.transaction() as db:
            require_enabled(db)
            task = self._task(db, task_id)
            item = _step(db, task_id, step)
            previous = duplicate = None
            if origin == "schedule":
                if task["rule_id"] != rule_id:
                    raise PermissionError("规则与委托不匹配")
                duplicate = db.execute("SELECT * FROM runs WHERE rule_id=? AND scheduled_at=?",
                                       (rule_id, scheduled_at)).fetchone()
            elif origin == "retry":
                previous = _run(db, task_id, retry_of)
                if previous["step"] != step or previous["status"] not in _RETRYABLE:
                    raise Conflict("只能重试该步骤已核实的未成功执行")
                duplicate = db.execute("SELECT * FROM runs WHERE retry_of=?", (retry_of,)).fetchone()
            if duplicate is not None:
                if duplicate["task_id"] != task_id or duplicate["step"] != step:
                    raise Conflict("该触发已关联其他委托")
                return Claim(dict(duplicate), False)

            if type(version) is not int or task["version"] != version or task["status"] in _TERMINAL | {"paused"}:
                raise Conflict("委托已变化、暂停或结束")
            if _has_unfinished(db, task_id):
                raise Conflict("已有执行正在进行或等待核对")
            if task["status"] == "waiting" and not previous:
                raise Conflict("请先处理上次执行")
            if item["status"] == "succeeded" and not task["rule_id"]:
                raise Conflict("步骤已完成")
            if previous:
                if item["status"] not in _RETRYABLE:
                    raise Conflict("步骤范围已变，不能沿用旧执行重试")
                latest = db.execute("SELECT id FROM runs WHERE task_id=? AND step=? ORDER BY rowid DESC LIMIT 1",
                                    (task_id, step)).fetchone()
                if latest["id"] != retry_of:
                    raise Conflict("请针对最近一次执行重试")
            elif item["status"] in _RETRYABLE and origin != "schedule":
                raise Conflict("请明确指定要重试的执行")
            for dep in json.loads(item["depends_on"]):
                if _step(db, task_id, dep)["status"] != "succeeded":
                    raise Conflict("前置步骤尚未完成")

            now = self._clock()
            if scheduled_at is not None and scheduled_at > now:
                raise Conflict("尚未到计划触发时刻")
            grant_id = self._consume_grant(db, task, item)

            run_id = uuid4().hex
            db.execute(
                """INSERT INTO runs(id,task_id,step,origin,rule_id,scheduled_at,attempt,retry_of,grant_id,
                                    tool,target,input_ref,started_at,status)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'running')""",
                (run_id, task_id, step, origin, rule_id, scheduled_at, previous["attempt"] + 1 if previous else 1,
                 retry_of, grant_id, item["tool"], item["target"], item["input_ref"], now),
            )
            db.execute("UPDATE steps SET status='running',result_ref='' WHERE task_id=? AND position=?", (task_id, step))
            _event(db, task, now, "scheduler" if origin == "schedule" else "user", origin,
                   status="running", run_id=run_id, reason=reason)
            return Claim(dict(_run(db, task_id, run_id)), True)

    def record_outcome(
        self, task_id: str, run_id: str, outcome: str, *, result_ref: str = "",
        summary: str = "", error: str = "",
    ) -> None:
        """执行器先落盘可核对的结果，再收尾。不得将模型回复作为完成依据。"""
        if outcome not in _RETRYABLE | {"succeeded"}:
            raise ValueError("未知执行结果")
        if outcome in ("succeeded", "partial") and not result_ref.strip():
            raise ValueError("缺少结果证据引用")
        if outcome != "succeeded" and not error.strip():
            raise ValueError("需要记录未完成原因")
        with self._store.transaction() as db:
            task = self._task(db, task_id)
            run = _run(db, task_id, run_id)
            if run["status"] != "running" or run["outcome"]:
                raise Conflict("执行结果已记录或需要人工核对")
            db.execute("UPDATE runs SET outcome=?, result_ref=?, summary=?, error=? WHERE id=?",
                       (outcome, result_ref, summary, error, run_id))
            _event(db, task, self._clock(), "executor", "record_outcome", run_id=run_id,
                   evidence=result_ref, reason=error)

    def finish_run(self, task_id: str, run_id: str) -> str:
        with self._store.transaction() as db:
            task = self._task(db, task_id)
            run = _run(db, task_id, run_id)
            if run["status"] != "running":
                return run["status"]
            if not run["outcome"]:
                raise Conflict("请先记录实际结果")
            return _close_run(db, task, run, self._clock(), "executor")

    def resolve_review(
        self, task_id: str, run_id: str, *, version: int, succeeded: bool, evidence: str,
    ) -> None:
        """用户核对后才能将结果未知的执行判为完成或中断。此操作不会触发重试。"""
        if type(succeeded) is not bool or not evidence.strip():
            raise ValueError("请明确核对结果和依据")
        with self._store.transaction() as db:
            task = self._checked(db, task_id, version)
            run = _run(db, task_id, run_id)
            if run["status"] != "needs_review":
                raise Conflict("没有待核对的执行")
            db.execute("UPDATE runs SET outcome=?,result_ref=?,error=? WHERE id=?",
                       ("succeeded" if succeeded else "interrupted", evidence,
                        "" if succeeded else "用户确认未完成", run_id))
            _close_run(db, task, _run(db, task_id, run_id), self._clock(), "user")


def _close_run(db: Connection, task: Row, run: Row, now: float, actor: str) -> str:
    outcome = run["outcome"] or "needs_review"
    error = run["error"] if run["outcome"] or run["error"] else "重启前未记录结果，请核对后再决定是否重试"
    db.execute("UPDATE runs SET status=?,ended_at=COALESCE(ended_at,?),error=? WHERE id=?",
               (outcome, now, error, run["id"]))
    db.execute("UPDATE steps SET status=?,result_ref=? WHERE task_id=? AND position=?",
               (outcome, run["result_ref"], task["id"], run["step"]))
    if task["status"] == "cancelled":
        status = "cancelled"
    elif task["status"] == "paused" and (task["rule_id"] or outcome != "succeeded"):
        status = "paused"
    elif outcome == "needs_review":
        status = "waiting"
    elif task["rule_id"]:
        status = "pending"
    elif outcome != "succeeded":
        status = "waiting"
    else:
        remaining = db.execute(
            "SELECT executor FROM steps WHERE task_id=? AND status!='succeeded' ORDER BY position LIMIT 1",
            (task["id"],),
        ).fetchone()
        if not remaining:
            status = "completed"
        elif task["status"] == "paused":
            status = "paused"
        else:
            status = "waiting" if remaining["executor"] == "user" else "pending"
    _event(db, task, now, actor, outcome, status=status, run_id=run["id"], reason=error, evidence=run["result_ref"])
    return outcome


def recover_unfinished(store: TaskStore) -> int:
    """仅在宿主启动、接受任务之前调用。只核对本地结果，不启动工具或重放动作。"""
    with store.transaction() as db:
        runs = db.execute("SELECT * FROM runs WHERE status='running'").fetchall()
        for run in runs:
            task = db.execute("SELECT * FROM tasks WHERE id=?", (run["task_id"],)).fetchone()
            _close_run(db, task, run, time.time(), "recovery")
        return len(runs)
