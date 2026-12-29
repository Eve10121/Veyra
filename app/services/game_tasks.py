"""日常队列与伙伴委托之间的适配层。单次执行和逐款证据按持久 run_id 关联。"""

from __future__ import annotations

import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from uuid import uuid4

from services import game_reports, scheduler
from services.task_manager import Conflict, Step, TaskManager, _close_run, _event, _run
from services.task_store import TaskStore

logger = logging.getLogger("game_tasks")
notification_owner: ContextVar[str] = ContextVar("game_notification_owner", default="")


@dataclass(frozen=True)
class Retry:
    task_id: str
    run_id: str
    version: int


@dataclass(frozen=True)
class PlanGame:
    task_id: str
    version: int


def _items(db, run_id: str) -> list[dict]:
    return [dict(row) for row in db.execute(
        "SELECT * FROM game_run_items WHERE run_id=? ORDER BY position", (run_id,)
    )]


def _linked_result(run_id, status, summary, call=None):
    try:
        scheduler.queue_result(run_id, status, summary, call)
    except (OSError, ValueError, TypeError):
        logger.exception("回填定时记录失败，队列结果已保存 %s", run_id)


class GameTasks(TaskManager):
    @property
    def owner(self):
        return self._owner

    def _failed_run(self, db, task_id, run_id, version):
        task = self._checked(db, task_id, version)
        if not task["source_ref"].startswith("game_queue:"):
            raise Conflict("请从原委托继续此步骤")
        run = _run(db, task_id, run_id)
        if task["status"] in ("cancelled", "completed", "paused") or run["status"] not in ("partial", "failed"):
            raise Conflict("这次执行没有可处理的失败项")
        latest = db.execute("SELECT id FROM runs WHERE task_id=? ORDER BY rowid DESC LIMIT 1",
                            (task_id,)).fetchone()
        if latest["id"] != run_id:
            raise Conflict("已有后续执行，请刷新")
        return task

    def handle_game(self, task_id: str, run_id: str, *, version: int, game_id: str, handled: bool) -> None:
        """只改变失败项是否需要处理，不改原战报、每日完成标记或定时规则。"""
        if type(handled) is not bool or not isinstance(game_id, str) or not game_id:
            raise ValueError("请指定游戏和处理状态")
        with self._store.transaction() as db:
            task = self._failed_run(db, task_id, run_id, version)
            now = self._clock()
            changed = db.execute(
                """UPDATE game_run_items SET handled_at=? WHERE run_id=? AND game_id=?
                   AND status='failed' AND resolved_by IS NULL AND (handled_at IS NULL)=?""",
                (now if handled else None, run_id, game_id, handled),
            ).rowcount
            if not changed:
                raise Conflict("失败项已变化，请刷新后重试")
            _event(db, task, now, "user", "handle_game" if handled else "undo_handle_game",
                   run_id=run_id, evidence=game_id)

    def _retry_items(self, db, retry: Retry) -> list[str]:
        self._failed_run(db, retry.task_id, retry.run_id, retry.version)
        failed = [item["game_id"] for item in _items(db, retry.run_id)
                  if item["status"] == "failed" and item["handled_at"] is None and not item["resolved_by"]]
        if not failed:
            raise Conflict("没有已核实的失败项")
        return failed

    def retry_games(self, retry: Retry) -> list[str]:
        with self._store.transaction(write=False) as db:
            return self._retry_items(db, retry)

    def check_running(self, task_id: str, run_id: str) -> None:
        with self._store.transaction(write=False) as db:
            self._task(db, task_id)
            if _run(db, task_id, run_id)["status"] != "running":
                raise Conflict("这次队列已经结束")

    def review_game(self, task_id: str, run_id: str, *, version: int, game_id: str, succeeded: bool) -> None:
        """逐款核对缺失的结果，保留已落盘的事实。核对本身不会触发派发。"""
        if type(succeeded) is not bool or not isinstance(game_id, str) or not game_id:
            raise ValueError("请明确需要核对的游戏及结果")
        with self._store.transaction() as db:
            task = self._checked(db, task_id, version)
            run = _run(db, task_id, run_id)
            result = "succeeded" if succeeded else "failed"
            evidence = "用户核对已完成" if succeeded else "用户核对未完成"
            if run["status"] != "needs_review" or not db.execute(
                """UPDATE game_run_items SET status=?,summary=? WHERE run_id=? AND game_id=?
                   AND status='needs_review'""", (result, evidence, run_id, game_id)
            ).rowcount:
                raise Conflict("没有这款待核对的游戏")
            games = _items(db, run_id)
            _event(db, task, self._clock(), "user", "review_game", run_id=run_id, evidence=f"{game_id} {evidence}")
            if any(g["status"] == "needs_review" for g in games):
                return
            status, summary = _outcome(games)
            db.execute("""UPDATE runs SET outcome=?,summary=?,error=?,result_ref=? WHERE id=?""",
                       (status, summary, "" if status == "succeeded" else summary, f"game_run:{run_id}", run_id))
            _close_run(db, self._task(db, task_id), _run(db, task_id, run_id), self._clock(), "user")
        if run["origin"] in ("schedule", "trial"):
            _linked_result(run_id, status, summary)

    def begin_queue(
        self, games: dict[str, str], *, source: str, retry: Retry | None = None,
        rejection: str = "", skipped: bool = False,
    ) -> GameExecution | None:
        """一次明确的启动只授权本轮实际目标。失败重试的范围只能从上一轮战报缩小。"""
        call = scheduler.current_call.get()
        if call:
            if call.owner != self.owner:
                raise PermissionError("定时任务的人格与当前会话不匹配")
            source = "schedule" if call.scheduled_at is not None else "trial"
            if call.run_id:
                raise Conflict("本次定时触发已处理过队列")
        rule = call.rule_id if call else None
        slot = call.scheduled_at if call else None
        title = "日常队列" + ("（" + " / ".join(games.values()) + "）" if games else "")
        with self._store.transaction() as db:
            if slot is not None:
                old = db.execute(
                    """SELECT r.*,t.owner FROM runs r JOIN tasks t ON t.id=r.task_id
                       WHERE r.rule_id=? AND r.scheduled_at=?""", (rule, slot)
                ).fetchone()
                if old:
                    if old["owner"] == self.owner:
                        call.run_id, call.result, call.summary = old["id"], old["status"], old["summary"]
                    raise Conflict("该时刻的日常队列已登记，无需重复")
            if rejection:
                # 拒绝与无需重复都不申请工具授权，也不能被当成可重试的游戏失败。
                tid = self.create(title, "未派发游戏脚本", [Step("检查启动条件", "记录原因")],
                                  confirmed=True, source_ref="game_queue:" + source)
                run_id = uuid4().hex
                now = self._clock()
                outcome = "skipped" if skipped else "rejected"
                db.execute(
                    """INSERT INTO runs(id,task_id,step,origin,rule_id,scheduled_at,attempt,tool,target,input_ref,
                        started_at,ended_at,status,outcome,summary,error)
                       VALUES(?,?,1,?,?,?,1,'game_queue_run',?,'',?,?,?,?,?,?)""",
                    (run_id, tid, source, rule, slot, ",".join(games), now, now, outcome, outcome, rejection,
                     "" if skipped else rejection),
                )
                db.execute("UPDATE steps SET status=? WHERE task_id=?", (outcome, tid))
                _event(db, self._task(db, tid), now, "queue", outcome, status="completed" if skipped else "cancelled",
                       run_id=run_id, reason=rejection)
                if call:
                    call.run_id, call.result, call.summary = run_id, outcome, rejection
                return None

            if not games:
                raise ValueError("没有待执行游戏")
            if call and not call.allow_work_tools:
                raise PermissionError("该定时任务未获工作工具授权")
            target = ",".join(games)
            if retry:
                failed = self._retry_items(db, retry)
                if not set(games).issubset(failed):
                    raise PermissionError("只能重试已核实的失败游戏")
                tid, version = retry.task_id, retry.version
                db.execute("UPDATE steps SET target=? WHERE task_id=? AND position=1", (target, tid))
            else:
                step = Step("游戏日常", "逐款战报全部成功", "agent", "game_queue_run", target)
                tid = self.create(title, step.criteria, [step], confirmed=True,
                                  source_ref="game_queue:" + source, rule_id=rule)
                version = 1
            self.grant(tid, 1, version=version, expires_at=self._clock() + 60)
            claim = self.claim_run(
                tid, 1, version=version + 1, rule_id=rule if slot is not None else None, scheduled_at=slot,
                retry_of=retry.run_id if retry else None, reason="用户确认仅重试失败项" if retry else "",
            )
            if not claim.created or claim.run["target"] != target:
                raise Conflict("本次执行已领取或范围发生变化")
            run_id = claim.run["id"]
            if not retry:
                db.execute("UPDATE runs SET origin=? WHERE id=?", (source, run_id))
            db.executemany(
                "INSERT INTO game_run_items(run_id,game_id,name,position,status) VALUES(?,?,?,?,'pending')",
                [(run_id, gid, name, i) for i, (gid, name) in enumerate(games.items(), 1)],
            )
        if call:
            call.run_id = run_id
        return GameExecution(self, tid, run_id, call)

    def queue_list(self) -> list[dict]:
        with self._store.transaction(write=False) as db:
            rows = db.execute(
                """SELECT t.id,t.goal,t.version,t.updated_at,r.id AS run_id,r.origin,r.status,r.summary,
                          r.stop_requested_at, r.started_at,
                          (SELECT name FROM game_run_items WHERE run_id=r.id AND status='running') AS current_game,
                          CASE WHEN r.status IN ('failed','partial') THEN (
                              SELECT CASE
                                  WHEN count(*)=0 OR count(coalesce(resolved_by,handled_at))<count(*) THEN NULL
                                  WHEN count(resolved_by)=count(*) THEN 'rerun'
                                  WHEN count(resolved_by)=0 THEN 'manual'
                                  ELSE 'mixed' END
                              FROM game_run_items WHERE run_id=r.id AND status='failed'
                          ) END AS resolution
                   FROM tasks t JOIN runs r ON r.rowid=(SELECT rowid FROM runs WHERE task_id=t.id ORDER BY rowid DESC LIMIT 1)
                   WHERE t.owner=? AND t.source_ref LIKE 'game_queue:%'
                   ORDER BY t.updated_at DESC,t.rowid DESC""", (self.owner,)
            )
            return [dict(row) for row in rows]

    def queue_detail(self, task_id: str, reports_dir: Path | None = None) -> dict:
        with self._store.transaction(write=False) as db:
            task = self._task(db, task_id)
            if not task["source_ref"].startswith("game_queue:") and task["source_ref"] != "personal":
                raise LookupError("没有此队列")
            runs = [dict(r) for r in db.execute("SELECT * FROM runs WHERE task_id=? ORDER BY rowid DESC", (task_id,))]
            for run in runs:
                run["games"] = _items(db, run["id"])
                for game in run["games"]:
                    if game["resolved_by"]:
                        row = db.execute(
                            """SELECT r.id AS run_id,r.origin,r.started_at,g.summary,g.report_ref
                               FROM game_run_items g JOIN runs r ON r.id=g.run_id JOIN tasks t ON t.id=r.task_id
                               WHERE g.run_id=? AND g.game_id=? AND t.owner=? AND g.business_date=?
                                 AND g.status='succeeded'""",
                            (game["resolved_by"], game["game_id"], self.owner, game["business_date"]),
                        ).fetchone()
                        if row:
                            game["rerun"] = dict(row)
        for run in runs:
            for game in run["games"]:
                if game["report_ref"]:
                    game["report"] = game_reports.read_linked(
                        game["report_ref"], self.owner, run["id"], game["game_id"], base_dir=reports_dir
                    )
                rerun = game.get("rerun")
                if rerun:
                    report = game_reports.read_linked(
                        rerun["report_ref"], self.owner, rerun["run_id"], game["game_id"], base_dir=reports_dir
                    )
                    rerun["report"] = report if report and report["ok"] and (
                        report.get("business_date") == game["business_date"]
                    ) else None
        return {"id": task_id, "goal": task["goal"], "version": task["version"], "runs": runs}


@dataclass(frozen=True)
class GameExecution:
    manager: GameTasks
    task_id: str
    run_id: str
    call: scheduler.ScheduledCall | None = None

    @property
    def owner(self):
        return self.manager.owner

    def start_item(self, gid: str) -> None:
        with self.manager._store.transaction() as db:
            if not db.execute(
                "UPDATE game_run_items SET status='running' WHERE run_id=? AND game_id=? AND status='pending'",
                (self.run_id, gid),
            ).rowcount:
                raise Conflict("游戏不在本次待执行范围")

    def save_item(self, gid: str, path: Path) -> None:
        ref = f"{path.parent.name}/{path.name}"
        report = game_reports.read_linked(ref, self.owner, self.run_id, gid, base_dir=path.parent.parent)
        if not report:
            raise ValueError("战报无法核实")
        with self.manager._store.transaction() as db:
            _save_item(db, self.run_id, gid, report, ref)

    def request_stop(self) -> None:
        with self.manager._store.transaction() as db:
            now = self.manager._clock()
            if db.execute(
                "UPDATE runs SET stop_requested_at=? WHERE id=? AND status='running' AND stop_requested_at IS NULL",
                (now, self.run_id),
            ).rowcount:
                _event(db, self.manager._task(db, self.task_id), now, "user", "stop_requested",
                       run_id=self.run_id, reason="已请求停止，等待队列收尾")

    def finish(self, *, stopped: bool = False, error: str = "", not_started: bool = False,
               recovering: bool = False) -> str:
        with self.manager._store.transaction() as db:
            task = self.manager._task(db, self.task_id)
            run = _run(db, self.task_id, self.run_id)
            if run["status"] != "running":
                return run["status"]
            games = _items(db, self.run_id)
            total = len(games)
            done = sum(g["status"] == "succeeded" for g in games)
            failed = sum(g["status"] == "failed" for g in games)
            if not_started:
                status, summary = "failed", error or "未能启动队列"
                db.execute("UPDATE game_run_items SET status='not_started' WHERE run_id=?", (self.run_id,))
            elif stopped or (run["stop_requested_at"] and (not recovering or done + failed == total)):
                status, summary = "stopped", f"已停止，成功 {done}/{total} 款"
                db.execute("""UPDATE game_run_items SET status='stopped'
                              WHERE run_id=? AND status IN ('pending','running')""", (self.run_id,))
            elif done + failed < total:
                status = "needs_review"
                summary = error or "执行中断，有游戏缺少可核实的战报"
                db.execute("""UPDATE game_run_items SET status='needs_review'
                              WHERE run_id=? AND status IN ('pending','running')""", (self.run_id,))
            else:
                status, summary = _outcome(games)
            if status == "needs_review":
                db.execute("UPDATE runs SET summary=?,error=? WHERE id=?", (summary, summary, self.run_id))
                _close_run(db, task, run, self.manager._clock(), "recovery")
            else:
                self.manager.record_outcome(
                    self.task_id, self.run_id, status, result_ref=f"game_run:{self.run_id}",
                    summary=summary, error="" if status == "succeeded" else error or summary,
                )
                self.manager.finish_run(self.task_id, self.run_id)
        # 恢复时由 recover_queues 在全部核对后统一同步，暂存库绝不能写回宿主的调度记录。
        if not recovering and (self.call or run["origin"] in ("schedule", "trial")):
            _linked_result(self.run_id, status, summary, self.call)
        return status


def _outcome(games: list[dict]) -> tuple[str, str]:
    done = sum(g["status"] == "succeeded" for g in games)
    if games and done == len(games):
        return "succeeded", f"全部完成，共 {done} 款"
    return ("partial" if done else "failed"), f"成功 {done} 款，失败 {len(games) - done} 款"


def _linked_day(report):
    try:
        return date.fromisoformat(report["business_date"]).isoformat()
    except (KeyError, TypeError, ValueError):
        return ""


def _link_rerun(db, run_id, gid, day):
    """只用后续同一伙伴、同款、同游戏日的首份成功战报。执行顺序与队列历史一致。"""
    earlier = db.execute(
        """SELECT f.run_id,old.task_id FROM game_run_items f
           JOIN runs old ON old.id=f.run_id JOIN tasks t ON t.id=old.task_id
           JOIN runs newer ON newer.id=? JOIN tasks nt ON nt.id=newer.task_id
           WHERE f.game_id=? AND f.business_date=? AND f.status='failed' AND f.resolved_by IS NULL
             AND t.owner=nt.owner AND t.source_ref LIKE 'game_queue:%' AND old.rowid<newer.rowid""",
        (run_id, gid, day),
    ).fetchall()
    for item in earlier:
        db.execute("UPDATE game_run_items SET resolved_by=? WHERE run_id=? AND game_id=?",
                   (run_id, item["run_id"], gid))
        task = db.execute("SELECT * FROM tasks WHERE id=?", (item["task_id"],)).fetchone()
        _event(db, task, time.time(), "queue", "link_rerun", run_id=item["run_id"],
               evidence=f"game_run:{run_id}:{gid}")


def _save_item(db, run_id, gid, report, ref):
    day = _linked_day(report)
    changed = db.execute(
        """UPDATE game_run_items SET status=?,summary=?,error=?,report_ref=?,business_date=?
           WHERE run_id=? AND game_id=? AND status IN ('pending','running')""",
        ("succeeded" if report["ok"] else "failed", str(report.get("summary") or "")[:400],
         str(report.get("error") or "")[:400], ref, day, run_id, gid),
    ).rowcount
    if changed and day and report["ok"]:
        _link_rerun(db, run_id, gid, day)


def _backfill_report_days(store, root):
    """旧库未记录游戏日。仅在升级后按执行顺序读取尚可核实的战报，过期时保留手动处理。"""
    with store.transaction() as db:
        rows = db.execute(
            """SELECT g.run_id,g.game_id,g.report_ref,g.status,t.owner
               FROM game_run_items g JOIN runs r ON r.id=g.run_id JOIN tasks t ON t.id=r.task_id
               WHERE g.business_date IS NULL AND g.report_ref!='' ORDER BY r.rowid"""
        ).fetchall()
        for row in rows:
            rid, gid = row["run_id"], row["game_id"]
            report = game_reports.read_linked(row["report_ref"], row["owner"], rid, gid, base_dir=root)
            day = _linked_day(report) if report and report["ok"] == (row["status"] == "succeeded") else ""
            db.execute("UPDATE game_run_items SET business_date=? WHERE run_id=? AND game_id=?", (day, rid, gid))
            if day and report["ok"]:
                _link_rerun(db, rid, gid, day)


def recover_queues(store: TaskStore, reports_dir: Path | None = None, *, sync_scheduler: bool = True) -> int:
    """在通用恢复前补齐已落盘但来不及登记的战报，不触发游戏或聊天。"""
    root = reports_dir or game_reports.REPORTS_DIR
    _backfill_report_days(store, root)
    with store.transaction(write=False) as db:
        runs = db.execute(
            """SELECT r.*,t.owner FROM runs r JOIN tasks t ON t.id=r.task_id
               WHERE r.status='running' AND EXISTS(SELECT 1 FROM game_run_items WHERE run_id=r.id)"""
        ).fetchall()
    for run in runs:
        mgr = GameTasks(store, run["owner"])
        with store.transaction() as db:
            for path in root.glob(f"*/*-{run['id']}.json"):
                ref = f"{path.parent.name}/{path.name}"
                for game in _items(db, run["id"]):
                    if game["report_ref"]:
                        continue
                    report = game_reports.read_linked(ref, mgr.owner, run["id"], game["game_id"], base_dir=root)
                    if report:
                        _save_item(db, run["id"], game["game_id"], report, ref)
                        break
        GameExecution(mgr, run["task_id"], run["id"]).finish(recovering=True)
    if sync_scheduler:
        _reconcile_scheduler(store)
    return len(runs)


def _reconcile_scheduler(store: TaskStore) -> None:
    """应对 SQLite 已收尾、写回调度 JSON 前宿主退出的情况。"""
    try:
        pending = {r["run_id"] for r in scheduler.load_runs()
                   if r.get("result_status") == "running" and isinstance(r.get("run_id"), str)}
        pending.update(t["last_run_id"] for t in scheduler.load_tasks() if t["last_result_status"] == "running")
    except (OSError, ValueError, TypeError):
        logger.exception("未能读取定时记录，保留队列原始结果")
        return
    if not pending:
        return
    with store.transaction(write=False) as db:
        results = [db.execute(
            """SELECT id,status,summary FROM runs WHERE id=? AND origin IN ('schedule','trial')
               AND tool='game_queue_run' AND status!='running'""", (rid,)
        ).fetchone() for rid in pending]
    for result in results:
        if result:
            _linked_result(result["id"], result["status"], result["summary"])
