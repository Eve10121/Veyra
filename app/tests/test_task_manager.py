"""M1 委托持久化、原子领取、权限和宿主启动恢复。"""

from __future__ import annotations

import sqlite3
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest import TestCase, mock

from ext_tools import ExtToolRegistry
from services import game_tools, kb_index, kb_tools, scheduler, session_mode, task_store
from services.chat_bridge import Bridge
from services.task_manager import Conflict, Step, TaskManager, recover_unfinished
from services.task_store import TaskStore

raises = TestCase().assertRaises
OWNER = "web:main"
GAME = Step("跑方舟", "成功战报", "agent", "game_queue_run", "maa")
HUMAN = Step("模拟面试", "本人确认完成")


@contextmanager
def _env():
    with tempfile.TemporaryDirectory() as tmp:
        store = TaskStore(Path(tmp) / "tasks.sqlite3")
        yield store, TaskManager(store, OWNER, tool_allowed=lambda *_: True, clock=lambda: 1000)


def _auto(mgr, *, rule_id=None, uses=1):
    tid = mgr.create("清日常", "战报成功", [GAME], confirmed=True, rule_id=rule_id, follow_up_at=1500)
    mgr.grant(tid, 1, version=1, expires_at=2000, uses=uses)
    return tid


def test_task_store_version_and_failed_migration_are_atomic():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sub" / "tasks.sqlite3"
        with mock.patch.object(task_store, "_MIGRATIONS", (("CREATE TABLE sentinel(id)", "INVALID"),)):
            with raises(sqlite3.Error):
                TaskStore(path)
        store = TaskStore(path)
        with store.transaction() as db:
            assert not db.execute("SELECT name FROM sqlite_master WHERE name='sentinel'").fetchone()
            assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            db.execute("PRAGMA user_version=999")
        with raises(RuntimeError):
            TaskStore(path)


def test_task_explicit_consent_dependency_validation_and_scope_limits():
    with _env() as (_, mgr):
        with raises(PermissionError):
            mgr.create("从记忆猜的", "未确认", [HUMAN], confirmed=False)
        for tool, target in (("send_mail", "a"), ("delete", "file"), ("write_file", "x"),
                             ("game_queue_run", "*"), ("kb_read", "kb:../private")):
            with raises(PermissionError):
                mgr.create("越权", "拒绝", [Step("操作", "检查", "agent", tool, target)], confirmed=True)
        with raises(ValueError):
            mgr.create("错误依赖", "拒绝", [GAME, Step("循环", "确认", depends_on=(2,))], confirmed=True)
        assert mgr.list_tasks() == []


def test_task_persona_isolation_including_writes_and_history():
    with _env() as (store, mgr):
        tid = _auto(mgr)
        other = TaskManager(store, "web:other", tool_allowed=lambda *_: True)
        assert other.list_tasks() == []
        with raises(PermissionError):
            TaskManager(store, "theater:main")
        with raises(LookupError):
            other.get(tid)
        with raises(LookupError):
            other.transition(tid, "cancel", version=2)
        with raises(LookupError):
            other.grant(tid, 1, version=2, expires_at=2000)
        with raises(LookupError):
            other.claim_run(tid, 1, version=2)
        run = mgr.claim_run(tid, 1, version=2).run
        with raises(LookupError):
            other.record_outcome(tid, run["id"], "succeeded", result_ref="bogus")
        assert mgr.get(tid)["runs"][0]["outcome"] is None


def test_task_dependencies_human_wait_and_completion_survive_reopen():
    with _env() as (store, mgr):
        tid = mgr.create("面试", "确认练习完成", [HUMAN, Step("复盘", "用户确认", depends_on=(1,))],
                         confirmed=True, source_ref="todo:example", due_at=1900, follow_up_at=1500)
        with raises(Conflict):
            mgr.claim_run(tid, 2, version=1)
        run = mgr.claim_run(tid, 1, version=1).run
        with raises(ValueError):
            mgr.record_outcome(tid, run["id"], "succeeded", summary="我说做完了")
        with raises(Conflict):
            mgr.finish_run(tid, run["id"])
        mgr.record_outcome(tid, run["id"], "succeeded", result_ref="user:confirmation1")
        mgr.finish_run(tid, run["id"])
        reopened = TaskManager(TaskStore(store.path), OWNER)
        task = reopened.get(tid)
        assert task["status"] == "waiting" and task["source_ref"] == "todo:example"
        assert task["due_at"] == 1900 and task["follow_up_at"] == 1500
        assert task["steps"][1]["depends_on"] == [1]
        reopened.transition(tid, "resume", version=task["version"])
        run = reopened.claim_run(tid, 2, version=task["version"] + 1).run
        reopened.record_outcome(tid, run["id"], "succeeded", result_ref="user:confirmation2")
        assert reopened.finish_run(tid, run["id"]) == "succeeded"
        assert reopened.finish_run(tid, run["id"]) == "succeeded"
        task = reopened.get(tid)
        assert task["status"] == "completed" and task["follow_up_at"] is None
        assert task["steps"][1]["result_ref"] == "user:confirmation2"
        assert [e["version"] for e in task["events"]] == list(range(1, task["version"] + 1))
        assert task["events"][-1]["evidence_ref"] == "user:confirmation2"


def test_task_grant_expiry_revocation_scope_and_version():
    with _env() as (store, mgr):
        tid = _auto(mgr)
        expired = TaskManager(store, OWNER, clock=lambda: 2000, tool_allowed=lambda *_: True)
        with raises(PermissionError):
            expired.claim_run(tid, 1, version=2)
        with raises(PermissionError):
            TaskManager(store, OWNER, clock=lambda: 1000).claim_run(tid, 1, version=2)
        with raises(Conflict):
            mgr.change_scope(tid, 1, version=1, tool="game_queue_run", target="m7a")
        mgr.change_scope(tid, 1, version=2, tool="game_queue_run", target="m7a")
        assert mgr.get(tid)["grants"][0]["revoked_at"] == 1000
        with raises(PermissionError):
            mgr.claim_run(tid, 1, version=3)
        grant = mgr.grant(tid, 1, version=3, uses=2, expires_at=1200)
        mgr.revoke(tid, grant, version=4)
        with raises(PermissionError):
            mgr.claim_run(tid, 1, version=5)
        assert mgr.get(tid)["runs"] == []


def test_task_concurrent_schedule_one_claim_and_next_slot():
    with _env() as (_, mgr):
        tid = _auto(mgr, rule_id="daily", uses=2)
        barrier = Barrier(6)

        def claim(_):
            barrier.wait(timeout=5)
            return mgr.claim_run(tid, 1, version=2, rule_id="daily", scheduled_at=800)

        with ThreadPoolExecutor(max_workers=6) as pool:
            claims = list(pool.map(claim, range(6)))
        assert sum(c.created for c in claims) == 1
        run_id = claims[0].run["id"]
        assert all(c.run["id"] == run_id for c in claims)
        assert mgr.get(tid)["grants"][0]["uses_left"] == 1
        mgr.record_outcome(tid, run_id, "succeeded", result_ref="report:1")
        mgr.finish_run(tid, run_id)
        repeated = mgr.claim_run(tid, 1, version=2, rule_id="daily", scheduled_at=800)
        assert not repeated.created and repeated.run["status"] == "succeeded"
        task = mgr.get(tid)
        assert task["status"] == "pending"
        next_slot = mgr.claim_run(tid, 1, version=task["version"], rule_id="daily", scheduled_at=900)
        assert next_slot.created and next_slot.run["id"] != run_id
        assert mgr.get(tid)["grants"][0]["uses_left"] == 0


def test_task_manual_retry_link_partial_failure_and_consumption():
    with _env() as (_, mgr):
        tid = _auto(mgr, uses=2)
        first = mgr.claim_run(tid, 1, version=2).run
        mgr.record_outcome(tid, first["id"], "partial", result_ref="report:partial", error="有一项失败")
        mgr.finish_run(tid, first["id"])
        task = mgr.get(tid)
        assert task["status"] == "waiting" and task["runs"][0]["status"] == "partial"
        args = dict(version=task["version"], retry_of=first["id"], reason="用户请求重试")
        retry = mgr.claim_run(tid, 1, **args)
        assert retry.created and retry.run["attempt"] == 2 and retry.run["retry_of"] == first["id"]
        assert not mgr.claim_run(tid, 1, **args).created
        mgr.record_outcome(tid, retry.run["id"], "failed", error="仍未解决")
        mgr.finish_run(tid, retry.run["id"])
        with raises(PermissionError):
            mgr.claim_run(tid, 1, version=mgr.get(tid)["version"], retry_of=retry.run["id"], reason="再试")
        assert len(mgr.get(tid)["runs"]) == 2


def test_task_recovery_reconciles_evidence_and_never_replays_unknown():
    with _env() as (store, mgr):
        known, unknown = _auto(mgr), _auto(mgr, uses=2)
        verified = mgr.claim_run(known, 1, version=2).run
        mgr.record_outcome(known, verified["id"], "succeeded", result_ref="report:42", summary="确认成功")
        uncertain = mgr.claim_run(unknown, 1, version=2).run
        restarted = TaskStore(store.path)
        assert recover_unfinished(restarted) == 2
        assert recover_unfinished(restarted) == 0
        saved = mgr.get(known)
        assert saved["status"] == "completed" and saved["steps"][0]["result_ref"] == "report:42"
        assert saved["events"][-1]["actor"] == "recovery"
        task = mgr.get(unknown)
        assert task["status"] == "waiting" and task["runs"][0]["status"] == "needs_review"
        assert task["grants"][0]["uses_left"] == 1
        with raises(Conflict):
            mgr.claim_run(unknown, 1, version=task["version"], retry_of=uncertain["id"], reason="重试")
        with raises(Conflict):
            mgr.transition(unknown, "resume", version=task["version"])
        mgr.resolve_review(unknown, uncertain["id"], version=task["version"], succeeded=False, evidence="用户核对未执行")
        assert mgr.get(unknown)["runs"][0]["status"] == "interrupted"
        retry = mgr.claim_run(unknown, 1, version=mgr.get(unknown)["version"],
                              retry_of=uncertain["id"], reason="核对后重试")
        assert retry.created and retry.run["attempt"] == 2
        recover_unfinished(restarted)
        mgr.resolve_review(unknown, retry.run["id"], version=mgr.get(unknown)["version"],
                           succeeded=True, evidence="user:42")
        assert mgr.get(unknown)["status"] == "completed"


def test_task_pause_cancel_and_late_result_cannot_restart():
    with _env() as (_, mgr):
        tid = _auto(mgr, uses=2)
        mgr.transition(tid, "pause", version=2)
        with raises(Conflict):
            mgr.claim_run(tid, 1, version=3)
        mgr.transition(tid, "resume", version=3)
        run = mgr.claim_run(tid, 1, version=4).run
        mgr.transition(tid, "cancel", version=5, reason="不再需要")
        mgr.record_outcome(tid, run["id"], "stopped", error="正常停止")
        mgr.finish_run(tid, run["id"])
        task = mgr.get(tid)
        assert task["status"] == "cancelled" and task["follow_up_at"] is None
        assert task["grants"][0]["revoked_at"] and task["runs"][0]["status"] == "stopped"
        with raises(Conflict):
            mgr.transition(tid, "resume", version=task["version"])


def test_task_atomic_rollback_after_grant_debit():
    with _env() as (store, mgr):
        tid = _auto(mgr)
        with store.transaction() as db:
            db.execute("""CREATE TRIGGER fail_event BEFORE INSERT ON events
                          BEGIN SELECT RAISE(ABORT,'模拟写入失败'); END""")
        with raises(sqlite3.IntegrityError):
            mgr.claim_run(tid, 1, version=2)
        task = mgr.get(tid)
        assert not task["runs"] and task["version"] == 2
        assert task["grants"][0]["uses_left"] == 1 and task["steps"][0]["status"] == "pending"


def test_task_recovery_preserves_pause_and_cancellation():
    with _env() as (store, mgr):
        for action, expected in (("pause", "paused"), ("cancel", "cancelled")):
            tid = _auto(mgr, rule_id=action, uses=2)
            run = mgr.claim_run(tid, 1, version=2, rule_id=action, scheduled_at=800).run
            mgr.transition(tid, action, version=3)
            assert recover_unfinished(store) == 1
            task = mgr.get(tid)
            assert task["status"] == expected and task["runs"][0]["status"] == "needs_review"
            mgr.resolve_review(tid, run["id"], version=task["version"], succeeded=True, evidence="手动核对战报")
            task = mgr.get(tid)
            assert task["status"] == expected
            with raises(Conflict):
                mgr.claim_run(tid, 1, version=task["version"], rule_id=action, scheduled_at=900)


def test_task_scope_change_retains_prior_attempt_and_requires_fresh_grant():
    with _env() as (_, mgr):
        tid = _auto(mgr, rule_id="weekly", uses=5)
        first = mgr.claim_run(tid, 1, version=2, rule_id="weekly", scheduled_at=800).run
        mgr.record_outcome(tid, first["id"], "failed", error="脚本未安装")
        mgr.finish_run(tid, first["id"])
        mgr.change_scope(tid, 1, version=5, tool="game_queue_run", target="m7a")
        with raises(Conflict):
            mgr.claim_run(tid, 1, version=6, retry_of=first["id"], reason="重试旧任务")
        with raises(PermissionError):
            mgr.claim_run(tid, 1, version=6, rule_id="weekly", scheduled_at=900)
        mgr.grant(tid, 1, version=6, expires_at=2000)
        mgr.claim_run(tid, 1, version=7, rule_id="weekly", scheduled_at=900)
        assert [r["target"] for r in mgr.get(tid)["runs"]] == ["maa", "m7a"]


def test_task_concurrent_user_confirmation_rejects_stale_version():
    with _env() as (_, mgr):
        tid = mgr.create("清日常", "战报成功", [GAME], confirmed=True)
        barrier = Barrier(2)

        def confirm(_):
            barrier.wait(timeout=5)
            try:
                return mgr.grant(tid, 1, version=1, expires_at=2000)
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(confirm, range(2)))
        assert results.count(None) == 1
        assert len(mgr.get(tid)["grants"]) == 1


def test_task_bridge_live_mode_rule_and_tool_checks(make_settings):
    with _env() as (store, _):
        registry = ExtToolRegistry(make_settings(), runtimes=game_tools.active_runtimes())
        host = SimpleNamespace(task_store=store, active_key=OWNER, agent=SimpleNamespace(tools=registry),
                               mode_of=lambda key: "chat")
        bound = Bridge.personal_tasks(host)
        tid = bound.create("定时方舟", "成功战报", [GAME], confirmed=True, rule_id="daily")
        bound.grant(tid, 1, version=1, expires_at=time.time() + 3600)
        rule = dict(id="daily", enabled=True, session_key=OWNER, allow_work_tools=False)

        def claim():
            return bound.claim_run(tid, 1, version=2, rule_id="daily", scheduled_at=800)

        with mock.patch.object(scheduler, "get_task", return_value=rule):
            with raises(PermissionError):
                claim()
            rule["allow_work_tools"] = True
            with raises(PermissionError):
                claim()
            host.mode_of = lambda key: "work"
            token = session_mode.set_current("chat")
            try:
                with raises(PermissionError):
                    claim()
            finally:
                session_mode.reset(token)
            host.active_key = "web:someone"
            with raises(PermissionError):
                claim()
            host.active_key = OWNER
            with mock.patch.object(registry, "risk_of", return_value="confirm"):
                with raises(PermissionError):
                    claim()
            with mock.patch.object(registry, "schemas", return_value=[]):
                with raises(PermissionError):
                    claim()
            assert claim().created


def test_task_bridge_checks_kb_target_scope(make_settings):
    with _env() as (store, _):
        registry = ExtToolRegistry(make_settings(), runtimes=kb_tools.active_runtimes())
        host = SimpleNamespace(task_store=store, active_key=OWNER, agent=SimpleNamespace(tools=registry),
                               mode_of=lambda key: "chat")
        bound = Bridge.personal_tasks(host)
        step = Step("读资料", "给出摘要", "agent", "kb_read", "resume:cv.md")
        task = bound.create("面试", "材料已读", [step], confirmed=True)
        bound.grant(task, 1, version=1, expires_at=time.time() + 3600)
        base = dict(enabled=True, scope="web:other")
        with mock.patch.object(kb_index, "get_base", return_value=base), mock.patch.object(
            kb_index, "has_enabled_kb", return_value=True
        ):
            with raises(PermissionError):
                bound.claim_run(task, 1, version=2)
            base["scope"] = OWNER
            assert bound.claim_run(task, 1, version=2).created
