"""M5 发布演练。使用隔离目录、真实 SQLite、HTTP 路由和队列，不调模型或游戏。"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Barrier, Event, Lock
from unittest import TestCase, mock

from agent_core.engine.context import Stimulus
from services import backup, bg_tasks, game_tasks, scheduler, task_backup, task_followups, task_tools
from services.task_manager import Conflict, TaskManager, recover_unfinished
from services.task_plans import PersonalTasks
from services.task_store import DB_RELATIVE, TaskStore
from tests.test_backup import _env as _backup_env
from tests.test_game_tasks import _api, _env as _games, _join, _result, _rule, _tool
from tests.test_scheduler import _FakeRunner
from tests.test_task_followups import KEY, _env as _chat, _plan, _ts
from tests.test_task_manager import GAME

raises = TestCase().assertRaises


@contextmanager
def _data(name):
    data, undo = _backup_env("伙伴" + name)
    try:
        yield data
    finally:
        undo()


def _switch(host, enabled):
    settings = _api(host, "/api/tasks")
    return _api(host, "/api/tasks/settings", {"enabled": enabled, "revision": settings["revision"]})


def test_task_backup_wal_snapshot_not_files_or_dirty_writes():
    with _data("快照") as data:
        store = TaskStore(data / DB_RELATIVE)
        manager = PersonalTasks(store, KEY)
        store.path.with_name("unrelated.txt").write_text("不进备份", encoding="utf-8")
        with closing(sqlite3.connect(store.path)) as writer:
            assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
            tid = manager.save(manager.draft(_plan()), 0, _plan())
            writer.execute("UPDATE tasks SET goal='未提交' WHERE id=?", (tid,))
            item = backup.create()
            writer.rollback()
        with zipfile.ZipFile(item["path"]) as zf:
            assert [n for n in zf.namelist() if n.startswith("tasks/")] == [DB_RELATIVE.as_posix()]
            snapshot = data / "test-snapshot.db"
            snapshot.write_bytes(zf.read(DB_RELATIVE.as_posix()))
        view = PersonalTasks(TaskStore(snapshot), KEY).detail(tid)
        assert view["goal"] == "面试准备" and view["steps"][0]["title"] == "模拟面试"
        with mock.patch.object(task_backup, "copy_database", side_effect=OSError("磁盘不足")):
            with raises(OSError):
                backup.create()
        assert [row["id"] for row in backup.list_items()] == [item["id"]]


def test_task_restore_disarms_reconciles_and_preserves_history():
    with _data("恢复") as data:
        store = TaskStore(data / DB_RELATIVE)
        mgr = PersonalTasks(store, KEY, tool_allowed=lambda *_: True)
        did = mgr.draft(_plan())
        tid = mgr.save(mgr.draft(_plan()), 0, _plan())
        before = mgr.get(tid)
        stale = task_followups.scan(store, 7200, lambda: before["follow_up_at"])
        assert stale.slots
        auto = mgr.create("排队", "有战报", [GAME], confirmed=True)
        mgr.grant(auto, 1, version=1, expires_at=time.time() + 600)
        pending = mgr.begin_queue({"g1": "游戏甲"}, source="manager")
        pending.start_item("g1")
        config = data / "config" / "schedules.json"
        config.write_text(json.dumps({"tasks": [
            dict(id="game", enabled=True, allow_work_tools=True, schedule={"kind": "daily"}, next_run_at=1),
            dict(id="once", enabled=True, schedule={"kind": "once"}, next_run_at=1),
            dict(id="brief", enabled=True, schedule={"kind": "daily"}, next_run_at=1),
        ]}), encoding="utf-8")
        item = backup.create()
        pending.finish(stopped=True)
        mgr.transition(tid, "cancel", version=before["version"])
        with mock.patch.object(scheduler, "queue_result") as update:
            result = backup.restore(item["id"])
            assert not update.called
        assert result["tasks_restored"] and result["schedules_review"] and result["need_restart"]
        assert (data / "config" / "secret.json").exists() and (data / "config" / "server.token").exists()
        a, b, c = json.loads(config.read_text(encoding="utf-8"))["tasks"]
        assert not a["enabled"] and not a["allow_work_tools"] and not b["enabled"]
        assert c["enabled"] and c["next_run_at"] > time.time()
        fresh = TaskStore(store.path)
        assert not fresh.settings()["enabled"]
        assert mgr.get(auto)["grants"][0]["revoked_at"]
        assert mgr.get(tid)["status"] == "waiting" and not mgr.get(tid)["followup_enabled"]
        assert mgr.queue_list()[0]["status"] == "needs_review"
        assert game_tasks.recover_queues(fresh, data / "games", sync_scheduler=False) == 0
        assert recover_unfinished(fresh) == 0
        with raises(PermissionError):
            mgr.claim_run(auto, 1, version=mgr.get(auto)["version"])
        fresh.set_enabled(True, fresh.settings()["revision"])
        with raises(PermissionError):
            mgr.claim_run(auto, 1, version=mgr.get(auto)["version"])
        with raises(Conflict):
            mgr.complete_human(tid, before["version"])
        with raises(LookupError):
            mgr.save(did, 0, _plan())
        assert not stale.claim(KEY, "chat", lambda: True)
        assert not task_followups.scan(fresh, 7200, lambda: before["follow_up_at"]).slots
        with zipfile.ZipFile(result["safety"]["path"]) as archive:
            old = data / "before.db"
            old.write_bytes(archive.read(DB_RELATIVE.as_posix()))
        assert PersonalTasks(TaskStore(old), KEY).get(tid)["status"] == "cancelled"


def test_task_restore_bad_snapshot_rejected_before_overwriting_files():
    with _data("坏包") as data:
        store = TaskStore(data / DB_RELATIVE)
        owner = PersonalTasks(store, KEY)
        did = owner.draft(_plan())
        backup.ROOT.mkdir()
        invalid = data / "invalid.db"
        with closing(sqlite3.connect(invalid)) as db:
            db.execute("PRAGMA user_version=1")
        for i, (name, payload) in enumerate([
            (DB_RELATIVE.as_posix(), b"broken"),
            (DB_RELATIVE.as_posix(), invalid.read_bytes()),
            ("tasks/tasks.sqlite3-wal", b"wrong"),
        ]):
            target = backup.ROOT / f"backup-20261201-00000{i}-bad.zip"
            with zipfile.ZipFile(target, "w") as zf:
                zf.writestr("memory/summary.txt", "不能覆盖")
                zf.writestr(name, payload)
            with raises(ValueError):
                backup.restore(target.stem)
        assert (data / "memory" / "summary.txt").read_text(encoding="utf-8") == "旧摘要"
        assert owner.detail(did)["kind"] == "draft" and store.settings()["enabled"]


def test_task_old_backup_does_not_erase_local_tasks():
    with _data("旧包") as data:
        before = backup.create()
        store = TaskStore(data / DB_RELATIVE)
        manager = PersonalTasks(store, KEY)
        tid = manager.save(manager.draft(_plan()), 0, _plan())
        assert not backup.restore(before["id"])["tasks_restored"]
        assert manager.detail(tid)["goal"] == "面试准备" and store.settings()["enabled"]


def test_task_release_switch_blocks_stale_claims_and_preserves_chat(make_settings):
    with _chat(make_settings()) as env:
        host = env.bridge
        tid = env.create()
        old = env.get(tid)["version"]
        due = _ts("2026-12-28T20:00")
        batch = task_followups.scan(host.task_store, 7200, lambda: due)
        def tools():
            return {item["function"]["name"] for item in host.agent.tools.schemas(Stimulus(session_key=KEY, text=""))}

        with task_tools.user_turn(host, KEY):
            assert "task_create" in tools()
            with mock.patch.object(host.task_store, "settings", side_effect=sqlite3.OperationalError("busy")):
                assert "task_create" not in tools()
            disabled = _switch(host, False)
            assert "task_create" not in tools() and "task_query" not in tools()
            with raises(PermissionError):
                task_tools._create(**_plan())
        assert _api(host, f"/api/tasks/{tid}")["task"]["goal"] == "面试准备"
        _api(host, "/api/tasks/drafts", {}, 403)
        _api(host, f"/api/tasks/{tid}/advance", {"version": old}, 403)
        _api(host, "/api/tasks/settings", {"enabled": True, "revision": 1}, 409)
        assert not TaskStore(host.task_store.path).settings()["enabled"]
        assert not batch.claim(KEY, "chat", lambda: True)
        env.tick("2026-12-28T20:00")
        assert not env.replies() and not env.push.called
        assert host.submit("普通聊天")[0]
        assert host._busy.acquire(timeout=4)
        host._busy.release()
        assert env.prompts == ["普通聊天"]
        assert _switch(host, True)["revision"] > disabled["revision"]
        _api(host, f"/api/tasks/{tid}/complete", {"version": old}, 409)
        # 编辑目标不等于重新确认原来的跟进时间。
        env.action(tid, "save", **_plan(goal="面试准备（第二轮）"))
        assert env.get(tid)["follow_up_at"] == due and not env.get(tid)["followup_enabled"]
        env.tick("2026-12-28T20:10")
        assert not env.replies()
        env.action(tid, "reschedule", when="2026-12-28T20:20")
        env.tick("2026-12-28T20:20")
        assert len(env.replies()) == 1


def test_task_release_switch_disabled_manual_game_and_stop(make_settings):
    with _games(make_settings()) as (queue, bridge, events):
        entered, release = Event(), Event()
        def wait(*a, **kw):
            entered.set()
            assert release.wait(4)
            return _result(False)

        queue._runner.run.side_effect = wait
        assert queue.start()[0] and entered.wait(3)
        try:
            _switch(bridge, False)
            row, = _api(bridge, "/api/tasks")["tasks"]
            assert row["status"] == "running"
            _api(bridge, f"/api/tasks/{row['id']}/runs/{row['run_id']}/stop", {})
        finally:
            release.set()
            _join(queue)
        assert queue._runner.run.call_count == 1
        assert bridge.personal_tasks().queue_list()[0]["status"] == "stopped"
        queue._runner.run.side_effect = None
        call = scheduler.current_call.set(scheduler.ScheduledCall("rule", KEY, time.time(), True))
        try:
            assert not queue.start(["g1"], force=True)[0]
        finally:
            scheduler.current_call.reset(call)
        assert "已开始" in _tool(games="g1", force=True)
        _join(queue)
        assert queue.run_single("g2")[0]
        _join(queue)
        assert len(bridge.personal_tasks().queue_list()) == 1 and queue._runner.run.call_count == 3
        assert all(event["owner"] == KEY for event in events if event["type"] == "bg_task")
        assert not bg_tasks.list_active()


def test_task_restore_route_rejects_busy_host_then_publishes_disabled_state(make_settings):
    with _data("路由") as data, _games(make_settings()) as (queue, bridge, events):
        bridge._busy = Lock()
        bridge.task_store = TaskStore(data / DB_RELATIVE)
        mgr = bridge.personal_tasks()
        did = mgr.draft(_plan())
        payload = {"id": backup.create()["id"]}
        with bridge._busy:
            _api(bridge, "/api/backup/restore", payload, 409)
        run = mgr.begin_queue({"g1": "游戏甲"}, source="manager")
        _api(bridge, "/api/backup/restore", payload, 409)
        run.finish(stopped=True)
        assert mgr.detail(did)["kind"] == "draft" and not bridge._busy.locked()
        result = _api(bridge, "/api/backup/restore", payload)
        assert result["tasks_restored"] and not bridge.task_store.settings()["enabled"]
        assert events[-1]["action"] == "settings" and events[-1]["enabled"] is False
        assert not queue._runner.run.called and not bridge._busy.locked()


def test_task_release_duplicate_delivery_during_refresh(make_settings):
    with _games(make_settings()) as (queue, bridge, events):
        rule = _rule()
        runner = _FakeRunner()
        runner.run_scheduled = lambda *a, **kw: _tool(games="g1", force=True)
        entered, release = Event(), Event()

        def wait(*a, **kw):
            entered.set()
            assert release.wait(5)
            return _result()

        queue._runner.run.side_effect = wait
        try:
            original = scheduler._execute_task(rule, runner)
            assert entered.wait(3)
            with ThreadPoolExecutor(max_workers=3) as pool:
                repeated = pool.submit(scheduler._execute_task, rule, runner)
                refresh = pool.submit(_api, bridge, "/api/tasks")
                reconnect = pool.submit(_api, bridge, "/api/bg-tasks")
                row, = refresh.result()["tasks"]
                progress, = reconnect.result()["tasks"]
                assert original["run_id"] == repeated.result()["run_id"] == row["run_id"] == progress["run_id"]
        finally:
            release.set()
            _join(queue)
        assert queue._runner.run.call_count == 1
        assert [ev["action"] for ev in events] == ["start", "update", "finished"]
        assert not _api(bridge, "/api/bg-tasks")["tasks"]


def test_task_release_simultaneous_stop_and_game_finish_has_one_outcome(make_settings):
    with _games(make_settings()) as (queue, bridge, events):
        entered, barrier = Event(), Barrier(2, timeout=4)
        def run(*a, **kw):
            entered.set()
            barrier.wait()
            return _result()
        queue._runner.run.side_effect = run
        assert queue.start(["g1"])[0] and entered.wait(3)
        row, = bridge.personal_tasks().queue_list()
        with ThreadPoolExecutor(max_workers=1) as pool:
            def stop():
                barrier.wait()
                queue.stop(run_id=row["run_id"])
            pool.submit(stop).result(5)
        _join(queue)
        finished = bridge.personal_tasks().detail(row["id"], queue.reports_dir)
        result, = finished["runs"]
        assert result["status"] in ("stopped", "succeeded")
        assert sum(e["action"] in ("stopped", "finished") for e in events) == 1
        assert not queue.stop(run_id=row["run_id"])[0]
        assert not bg_tasks.list_active()


def test_task_release_process_exit_after_commit_recovers_without_replay():
    with _data("进程中断") as data:
        database = data / DB_RELATIVE
        code = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from services.task_store import TaskStore
from services.task_manager import Step, TaskManager
store = TaskStore(Path(sys.argv[2]))
mgr = TaskManager(store, 'web:main')
for title in ['known', 'unknown']:
    tid = mgr.create(title, 'done', [Step('human', 'confirmed')], confirmed=True)
    run = mgr.claim_run(tid, 1, version=1).run
    if title == 'known':
        mgr.record_outcome(tid, run['id'], 'succeeded', result_ref='user:' + run['id'])
os._exit(37)
"""
        proc = subprocess.run([sys.executable, "-c", code, str(Path(__file__).resolve().parents[1]), str(database)],
                              cwd=data, capture_output=True, timeout=15)
        assert proc.returncode == 37, proc.stderr
        store = TaskStore(database)
        assert recover_unfinished(store) == 2 and recover_unfinished(store) == 0
        mgr = TaskManager(store, KEY)
        results = {row["goal"]: mgr.get(row["id"]) for row in mgr.list_tasks()}
        assert results["known"]["status"] == "completed"
        assert results["unknown"]["runs"][0]["status"] == "needs_review"
        assert all(len(t["runs"]) == 1 for t in results.values())
