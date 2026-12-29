"""伙伴 M2。使用真实队列、SQLite、战报和路由，只替换游戏脚本与模型。"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from threading import Event
from unittest import mock

from ext_tools import ExtToolRegistry
from server import router, routes_games
from services import bg_tasks, game_lock, game_queue, game_reports, game_tasks, game_tools, memory_profile, scheduler
from services.chat_bridge import Bridge
from services.games import view as game_view
from services.task_store import TaskStore
from tests.test_game_manager import _background_queue
from tests.test_scheduler import _FakeRunner, _Handler, _isolated_sched_env


def _result(ok=True):
    return game_queue.RunResult(ok, 0 if ok else 1, "完成" if ok else "登录失败", ["日志"], "" if ok else "超时")


@contextmanager
def _env(settings):
    with _isolated_sched_env(), _background_queue() as (queue, bridge, events, _):
        bridge.active_key = "web:main"
        bridge.mode_of.return_value = "work"
        bridge.task_store = TaskStore(queue._state_file.parent / "tasks.sqlite3")
        bridge.agent.tools = ExtToolRegistry(settings, runtimes=game_tools.active_runtimes())
        bridge.personal_tasks = lambda **kw: Bridge.personal_tasks(bridge, **kw)
        bridge._proactive = bridge.runner
        queue._runner.run = mock.Mock(return_value=_result())
        with mock.patch.object(routes_games.games, "view", return_value={}), mock.patch.object(
            game_reports, "REPORTS_DIR", queue.reports_dir
        ):
            yield queue, bridge, events


def _join(queue):
    queue._worker.join(4)
    assert not queue._worker.is_alive()


def _api(bridge, url, body=None, expected=200):
    handler = _Handler(url, "GET" if body is None else "POST", body, bridge)
    router.dispatch(handler, handler.command)
    payload = json.loads(handler.wfile.getvalue())
    assert handler.status == expected, (handler.status, payload)
    return payload


def _tool(**args):
    return next(t for rt in game_tools.active_runtimes() for t in rt.tools if t.name == "game_queue_run").handler(**args)


def _rule(**extra):
    config = dict(id="daily", name="游戏日常", allow_work_tools=True, session_key="web:main",
                  schedule={"kind": "daily", "at": "08:30"}, action={"type": "agent_prompt", "prompt": "跑日常"})
    ok, _, rule = scheduler.upsert_task({**config, **extra})
    assert ok
    rule["next_run_at"] = time.time() - 1
    scheduler.save_tasks([rule])
    return rule


def test_game_tasks_chat_reports_partial_retry_and_expiry(make_settings):
    with _env(make_settings()) as (queue, bridge, events):
        queue._runner.run.side_effect = [_result(), _result(False), _result()]
        assert "已开始" in _tool(games="g1,g2")
        _join(queue)
        row, = _api(bridge, "/api/tasks")["tasks"]
        assert row["origin"] == "chat" and row["status"] == "partial"
        assert [ev["action"] for ev in events] == ["start", "update", "update", "finished"]
        assert {ev["task"]["run_id"] for ev in events} == {row["run_id"]}
        assert events[0]["task"]["task_id"] != row["run_id"]
        path = "/api/tasks/" + row["id"]
        first, = _api(bridge, path)["task"]["runs"]
        a, b = first["games"]
        assert a["status"] == "succeeded" and b["status"] == "failed" and b["error"] == "超时"
        for game in (a, b):
            assert game["report"]["game_id"] == game["game_id"]
            assert game["report"]["run_id"] == row["run_id"]
        run = path + "/runs/" + row["run_id"]
        retry = run + "/retry"
        mark = {"version": row["version"], "game_id": "g2", "handled": True}
        _api(bridge, run + "/handle", {**mark, "game_id": "g1"}, 409)
        _api(bridge, run + "/handle", {**mark, "handled": "false"}, 400)
        bridge.active_key = "web:other"
        _api(bridge, run + "/handle", mark, 404)
        bridge.active_key = "web:main"
        _api(bridge, run + "/handle", mark)
        _api(bridge, run + "/handle", mark, 409)
        bridge.task_store = TaskStore(bridge.task_store.path)
        handled, = _api(bridge, "/api/tasks")["tasks"]
        assert handled["status"] == "partial" and handled["resolution"] == "manual"
        original = _api(bridge, path)["task"]["runs"][0]["games"][1]
        assert original["handled_at"] and original["report"] == b["report"] and original["status"] == "failed"
        _api(bridge, retry, {"version": handled["version"]}, 409)
        _api(bridge, run + "/handle", {**mark, "handled": False, "version": handled["version"]})
        restored, = _api(bridge, "/api/tasks")["tasks"]
        assert not restored["resolution"] and restored["version"] == row["version"] + 2
        assert queue._runner.run.call_count == bridge.runner.trigger.call_count == 2
        body = {"version": restored["version"], "games": ["g1"], "force": True}
        _api(bridge, retry, body)
        _join(queue)
        _api(bridge, retry, body, 409)
        latest, old = _api(bridge, path)["task"]["runs"]
        assert old["status"] == "partial" and latest["status"] == "succeeded"
        assert latest["retry_of"] == old["id"] and latest["target"] == "g2" and latest["attempt"] == 2
        assert old["games"][1]["rerun"]["report"] == latest["games"][0]["report"]
        assert [c.args[0]["id"] for c in queue._runner.run.call_args_list] == ["g1", "g2", "g2"]
        assert bridge.runner.trigger.call_count == 3
        assert all(c.kwargs["post_images"] == [b"shot"] for c in bridge.runner.trigger.call_args_list)
        game_reports.prune_old_reports(now=datetime.now() + timedelta(days=10), base_dir=queue.reports_dir)
        expired = _api(bridge, path)["task"]["runs"][1]["games"][1]
        assert expired["report"] is None and expired["summary"] == "登录失败" and expired["report_ref"]
        assert expired["rerun"]["report"] is None and expired["rerun"]["summary"] == "完成"


def test_game_tasks_manager_single_skip_and_reject(make_settings):
    with _env(make_settings()) as (queue, bridge, events):
        bridge.mode_of.return_value = "chat"
        assert not queue.start(["g1"])[0]
        assert not queue.start(["unknown"])[0]
        _api(bridge, "/api/games/g1/run", {})
        _join(queue)
        _api(bridge, "/api/games/queue/start", {"games": ["g1"]}, 409)
        _api(bridge, "/api/games/queue/start", {"games": ["g1", "g2"]})
        _join(queue)
        latest, skipped, single, bad, denied = bridge.personal_tasks().queue_list()
        assert latest["origin"] == single["origin"] == "manager"
        assert latest["status"] == single["status"] == "succeeded"
        assert skipped["status"] == "skipped" and "无需重复" in skipped["summary"]
        assert bad["status"] == denied["status"] == "rejected" and "unknown" in bad["summary"]
        assert queue._runner.run.call_count == 2 and len(events) == 6

    # 手动处理一款后，重试请求不能通过自带的 games 或 force 再次启动它。
    with _env(make_settings()) as (queue, bridge, _):
        queue._runner.run.side_effect = [_result(False), _result(False), _result(), _result()]
        _api(bridge, "/api/games/queue/start", {"games": ["g1", "g2"]})
        _join(queue)
        row, = _api(bridge, "/api/tasks")["tasks"]
        run = f"/api/tasks/{row['id']}/runs/{row['run_id']}"
        _api(bridge, run + "/handle", {"game_id": "g1", "handled": True, "version": row["version"]})
        pending, = _api(bridge, "/api/tasks")["tasks"]
        assert not pending["resolution"]
        _api(bridge, run + "/retry", {"version": pending["version"], "games": ["g1"], "force": True})
        _join(queue)
        assert [c.args[0]["id"] for c in queue._runner.run.call_args_list] == ["g1", "g2", "g2"]
        assert queue.run_single("g1", force=False)[0]  # 手动处理没有将日常标成今日成功
        _join(queue)
        assert _api(bridge, "/api/tasks")["tasks"][0]["status"] == "succeeded"


def test_game_tasks_bg_stop_only_finalizes_after_worker_exit(make_settings):
    with _env(make_settings()) as (queue, bridge, events):
        release, entered = Event(), Event()

        def wait(*args, **kw):
            entered.set()
            assert release.wait(4)
            assert kw["cancel_event"].is_set()
            return _result(False)

        queue._runner.run.side_effect = wait
        assert queue.start()[0] and entered.wait(3)
        try:
            row, = bridge.personal_tasks().queue_list()
            bg, = _api(bridge, "/api/bg-tasks")["tasks"]
            assert bg["run_id"] == row["run_id"] and row["current_game"] == "游戏甲"
            assert bg_tasks.stop(bg["task_id"])[0]
            pending, = bridge.personal_tasks().queue_list()
            assert pending["status"] == "running" and pending["stop_requested_at"]
            assert bg_tasks.get(bg["task_id"])["stopping"] and events[-1]["action"] == "update"
            assert bg_tasks.stop(bg["task_id"])[0]
        finally:
            release.set()
            _join(queue)
        assert bridge.personal_tasks().queue_list()[0]["status"] == "stopped"
        assert [e["action"] for e in events] == ["start", "update", "update", "stopped"]
        assert not _api(bridge, "/api/bg-tasks")["tasks"]
        assert queue._runner.run.call_count == bridge.runner.trigger.call_count == 1


def test_game_tasks_cross_persona_and_stale_stop(make_settings):
    with _env(make_settings()) as (queue, bridge, events):
        release, entered = Event(), Event()

        def wait(*args, **kw):
            entered.set()
            assert release.wait(4)
            return _result()

        queue._runner.run.side_effect = wait
        assert queue.start()[0] and entered.wait(3)
        row, = bridge.personal_tasks().queue_list()
        path = "/api/tasks/" + row["id"]
        run = path + "/runs/" + row["run_id"]
        try:
            bridge.active_key = "web:other"
            assert not queue.status()["running"] and not queue.status()["current_name"]
            with mock.patch.object(game_lock, "current", return_value={"pid": 42, "game": "g1"}), \
                    mock.patch.object(game_lock, "alive", return_value=True):
                view = game_view()
                assert not view["running"] and not view["holder"] and not view["pid"]
                assert all(not game["running"] for game in view["manager"])
            assert not _api(bridge, "/api/tasks")["tasks"]
            assert not _api(bridge, "/api/bg-tasks")["tasks"]
            _api(bridge, path, expected=404)
            _api(bridge, "/api/bg-tasks/" + events[0]["task"]["task_id"] + "/stop", {}, 404)
            for action in ("review", "retry", "stop"):
                _api(bridge, run + "/" + action, {"version": row["version"], "succeeded": True, "game_id": "g1"}, 404)
            assert not queue.stop()[0] and not queue.skip_current()[0]
            assert not queue._stop_event.is_set()
        finally:
            release.set()
            _join(queue)
        assert [ev["action"] for ev in events] == ["start", "update"]
        bridge.runner.trigger.assert_not_called()
        assert not _api(bridge, "/api/games/reports")["items"]
        bridge.active_key = "web:main"
        assert _api(bridge, path)["task"]["runs"][0]["status"] == "succeeded"
        entered.clear()
        release.clear()
        assert queue.start(force=True)[0] and entered.wait(3)
        try:
            _api(bridge, run + "/stop", {}, 409)
            assert not queue._stop_event.is_set()
            current = bridge.personal_tasks().queue_list()[0]
            _api(bridge, f"/api/tasks/{current['id']}/runs/{current['run_id']}/stop", {})
        finally:
            release.set()
            _join(queue)
        assert bridge.personal_tasks().queue_list()[0]["status"] == "stopped"

    # 独立重跑按伙伴和刷新日匹配。先成功再失败、另一个伙伴成功、跨刷新线都不能消除失败。
    with _env(make_settings()) as (queue, bridge, events):
        now = datetime.now().replace(hour=23, minute=55)
        queue._now = lambda: now
        queue._runner.run.side_effect = [
            _result(), _result(), _result(False), _result(), _result(), _result(False), _result(),
        ]
        assert queue.run_single("g2")[0]
        _join(queue)
        assert "已开始" in _tool(games="g1,g2", force=True)
        _join(queue)
        row = _api(bridge, "/api/tasks")["tasks"][0]
        path = "/api/tasks/" + row["id"]
        run = path + "/runs/" + row["run_id"]
        assert row["status"] == "partial" and not row["resolution"]
        bridge.active_key = "web:other"
        assert queue.run_single("g2")[0]
        _join(queue)
        bridge.active_key = "web:main"
        assert not _api(bridge, path)["task"]["runs"][0]["games"][1]["resolved_by"]
        now += timedelta(minutes=10)
        assert "已开始" in _tool(games="g2", force=True)
        _join(queue)
        success, settled, _ = _api(bridge, "/api/tasks")["tasks"]
        assert success["status"] == "succeeded" and success["id"] != row["id"]
        assert settled["id"] == row["id"] and settled["resolution"] == "rerun"
        first, = _api(bridge, path)["task"]["runs"]
        a, b = first["games"]
        assert first["status"] == "partial" and not a["resolved_by"] and not b["report"]["ok"]
        assert b["rerun"]["run_id"] == success["run_id"] and b["rerun"]["report"]["ok"]
        assert b["rerun"]["report"]["business_date"] == b["report"]["business_date"]
        _api(bridge, run + "/retry", {"version": settled["version"]}, 409)
        _api(bridge, run + "/handle", {"version": settled["version"], "game_id": "g2", "handled": True}, 409)
        assert queue.run_single("g2")[0]
        _join(queue)
        now += timedelta(hours=6)
        assert queue.run_single("g2")[0]
        _join(queue)
        recent, failed = _api(bridge, "/api/tasks")["tasks"][:2]
        assert recent["status"] == "succeeded" and failed["status"] == "failed" and not failed["resolution"]


def test_game_tasks_scheduler_reply_before_end_and_late_result(make_settings):
    with _env(make_settings()) as (queue, bridge, events):
        rule = _rule()
        runner = _FakeRunner()
        release = Event()
        queue._runner.run.side_effect = lambda *a, **k: (_result(False) if release.wait(4) else _result())
        runner.run_scheduled = lambda *a, **k: _tool(games="g2")
        try:
            record, = scheduler.tick(runner)
            assert record["result_status"] == "running" and record["run_id"] == events[0]["task"]["run_id"]
            row, = bridge.personal_tasks().queue_list()
            assert row["origin"] == "schedule"
            run = bridge.personal_tasks().queue_detail(row["id"])["runs"][0]
            assert run["rule_id"] == rule["id"] and run["scheduled_at"] == rule["next_run_at"]
            next_time = scheduler.get_task("daily")["next_run_at"]
            later = scheduler._execute_task(rule, _FakeRunner(reply="没有启动队列"), is_manual=True)
            assert later["result_status"] == "unverified"
        finally:
            with mock.patch.object(scheduler, "queue_result") as write:
                release.set()
                _join(queue)
                write.assert_called_once()
        assert scheduler.load_runs()[1]["result_status"] == "running"
        assert game_tasks.recover_queues(bridge.task_store, queue.reports_dir) == 0
        recent, linked = scheduler.load_runs()
        assert linked["run_id"] == row["run_id"] and linked["result_status"] == "failed"
        assert recent == later and scheduler.get_task("daily")["last_result_status"] == "unverified"
        assert scheduler.get_task("daily")["next_run_at"] == next_time > rule["next_run_at"]
        memory_profile.set_active_key("web:other")
        assert scheduler.public_view()["runs"] == [later]


def test_game_tasks_scheduler_end_before_reply_dedup_and_trial(make_settings):
    with _env(make_settings()) as (queue, bridge, events):
        rule = _rule()
        runner = _FakeRunner()

        def dispatch(*a, **k):
            _tool(games="g1", force=True)
            _join(queue)
            return "模型的说法不代表执行结果"

        runner.run_scheduled = dispatch
        rec = scheduler._execute_task(rule, runner)
        assert rec["result_status"] == "succeeded" and rec["summary"].startswith("全部完成")
        duplicate = scheduler._execute_task(rule, runner)
        assert duplicate["run_id"] == rec["run_id"] and queue._runner.run.call_count == 1
        trial = scheduler._execute_task(rule, runner, is_manual=True)
        assert trial["run_id"] != rec["run_id"] and trial["result_status"] == "succeeded"
        assert [row["origin"] for row in bridge.personal_tasks().queue_list()] == ["trial", "schedule"]
        assert scheduler.current_call.get() is None
        assert scheduler.get_task("daily")["last_run_id"] == trial["run_id"]


def test_game_tasks_schedule_inactive_owner_and_stop_preserves_rule(make_settings):
    with _env(make_settings()) as (queue, bridge, events):
        rule = _rule(session_key="web:other")
        entered, release = Event(), Event()
        runner = _FakeRunner()

        def wait(*args, **kw):
            entered.set()
            assert release.wait(4)
            return _result(False)

        queue._runner.run.side_effect = wait
        runner.run_scheduled = lambda *a, **k: _tool(games="g1,g2")
        record, = scheduler.tick(runner)
        try:
            assert entered.wait(3) and not events
            assert bridge.personal_tasks().queue_list() == [] and not queue.stop()[0]
            view = _api(bridge, "/api/schedules")
            assert not view["runs"] and not view["tasks"][0]["last_run_id"] and not view["tasks"][0]["last_summary"]
            bridge.active_key = "web:other"
            row, = bridge.personal_tasks().queue_list()
            assert row["run_id"] == record["run_id"] and queue.status()["running"]
            bg, = _api(bridge, "/api/bg-tasks")["tasks"]
            assert bg["run_id"] == row["run_id"]
            token = scheduler.current_call.set(scheduler.ScheduledCall("different", "web:main", None, True))
            try:
                assert not queue.stop()[0] and not queue.status()["running"]
            finally:
                scheduler.current_call.reset(token)
            assert queue.stop()[0]
        finally:
            release.set()
            _join(queue)
        updated = scheduler.get_task(rule["id"])
        assert updated["enabled"] and updated["next_run_at"] > rule["next_run_at"]
        assert updated["last_result_status"] == "stopped" and queue._runner.run.call_count == 1
        assert scheduler.tick(runner) == []


def test_game_tasks_schedule_denial_and_today_skip_have_no_success_evidence(make_settings):
    with _env(make_settings()) as (queue, bridge, events):
        runner = _FakeRunner()
        runner.run_scheduled = lambda *a, **k: _tool(games="g1")
        denied = scheduler._execute_task(_rule(allow_work_tools=False), runner)
        assert denied["result_status"] == "rejected" and "授权" in denied["summary"]
        assert not events and not queue._runner.run.called
        assert queue.run_single("g1")[0]
        _join(queue)
        skip = scheduler._execute_task(_rule(), runner)
        assert skip["result_status"] == "skipped" and "无需重复" in skip["summary"]
        for row in bridge.personal_tasks().queue_list():
            if row["status"] in ("skipped", "rejected"):
                task = bridge.personal_tasks().get(row["id"])
                assert not task["grants"] and not task["runs"][0]["result_ref"]
        assert queue._runner.run.call_count == 1


def test_game_tasks_recovery_exact_reports_then_manual_review(make_settings):
    with _env(make_settings()) as (queue, bridge, events):
        manager = bridge.personal_tasks()
        for complete in (False, True):
            execution = manager.begin_queue({"g1": "游戏甲", "g2": "游戏乙"}, source="chat")
            for gid in ("g1", "g2"):
                execution.start_item(gid)
                game_reports.save_report(dict(run_id=execution.run_id, game_id=gid, ok=True, summary="原始结果",
                                              owner=manager.owner if complete or gid == "g1" else "web:other"))
        store = TaskStore(bridge.task_store.path)
        assert game_tasks.recover_queues(store, queue.reports_dir) == 2
        assert game_tasks.recover_queues(store, queue.reports_dir) == 0
        rows = manager.queue_list()
        assert sorted(r["status"] for r in rows) == ["needs_review", "succeeded"]
        row = next(r for r in rows if r["status"] == "needs_review")
        path = "/api/tasks/" + row["id"]
        a, b = _api(bridge, path)["task"]["runs"][0]["games"]
        assert a["status"] == "succeeded" and a["report"]["summary"] == "原始结果"
        assert b["status"] == "needs_review" and not b["report_ref"]
        run = path + "/runs/" + row["run_id"]
        body = {"game_id": "g2", "version": row["version"], "succeeded": False}
        _api(bridge, run + "/retry", body, 409)
        _api(bridge, run + "/review", {**body, "game_id": "g1"}, 409)
        _api(bridge, run + "/review", body)
        _api(bridge, run + "/review", body, 409)
        assert _api(bridge, path)["task"]["runs"][0]["status"] == "partial"
        assert not queue._runner.run.called and not events and not bridge.runner.trigger.called

    # 升级前留下的两次独立执行应在首次恢复时关联，再次恢复不重复写入。
    with _env(make_settings()) as (queue, bridge, events):
        queue._runner.run.side_effect = [_result(False), _result(False), _result()]
        assert "已开始" in _tool(games="g1,g2")
        _join(queue)
        with bridge.task_store.transaction() as db:
            db.execute("UPDATE game_run_items SET business_date=NULL")
        assert queue.run_single("g2")[0]
        _join(queue)
        with bridge.task_store.transaction() as db:
            db.execute("UPDATE game_run_items SET business_date=NULL")
        success, old = _api(bridge, "/api/tasks")["tasks"]
        assert not old["resolution"]
        for _ in range(2):
            assert game_tasks.recover_queues(bridge.task_store, queue.reports_dir) == 0
        path = "/api/tasks/" + old["id"]
        restored = _api(bridge, path)["task"]
        assert restored["version"] == old["version"] + 1
        a, b = restored["runs"][0]["games"]
        assert not a["resolved_by"] and b["rerun"]["report"]["run_id"] == success["run_id"]
        assert not next(t for t in _api(bridge, "/api/tasks")["tasks"] if t["id"] == old["id"])["resolution"]
        run = path + "/runs/" + old["run_id"]
        _api(bridge, run + "/handle", {"game_id": "g1", "handled": True, "version": restored["version"]})
        mixed = next(t for t in _api(bridge, "/api/tasks")["tasks"] if t["id"] == old["id"])
        assert mixed["resolution"] == "mixed" and mixed["status"] == "failed"
        _api(bridge, run + "/retry", {"version": mixed["version"]}, 409)
        assert queue._runner.run.call_count == bridge.runner.trigger.call_count == 3


def test_game_tasks_failed_thread_and_missing_evidence(make_settings):
    with _env(make_settings()) as (queue, bridge, events):
        with mock.patch("threading.Thread.start", side_effect=RuntimeError("线程不可用")):
            ok, message = queue.start(["g1"])
            assert not ok and "线程不可用" in message
        row, = bridge.personal_tasks().queue_list()
        assert row["status"] == "failed" and not queue.is_running()
        assert events[-1]["action"] == "finished" and not events[-1]["ok"]
        with mock.patch.object(game_reports, "save_report", side_effect=OSError("磁盘写入失败")), \
                mock.patch.object(game_queue.logger, "exception") as log:
            assert queue.start(["g1"])[0]
            _join(queue)
            log.assert_called_once()
        latest = bridge.personal_tasks().queue_list()[0]
        assert latest["status"] == "needs_review" and "磁盘写入失败" in latest["summary"]
        assert not events[-1]["ok"]


def test_game_tasks_sse_filters_live_and_replayed_events():
    bridge = mock.Mock(active_key="web:main")
    handler = _Handler("/api/events", bridge=bridge)
    handler.headers["Last-Event-ID"] = "1"
    bridge._events.replay_since.return_value = ([
        {"_seq": 2, "type": "bg_task", "owner": "web:other", "data": "hidden1"},
        {"_seq": 3, "type": "bg_task", "owner": "web:main", "data": "visible1"},
    ], False)
    bridge.listen.return_value.get.side_effect = [
        {"_seq": 4, "type": "image", "owner": "web:other", "data": "hidden2"},
        {"_seq": 5, "type": "bg_task", "owner": "web:main", "data": "visible2"},
        BrokenPipeError(),
    ]
    router.dispatch(handler, "GET")
    raw = handler.wfile.getvalue()
    assert b"hidden" not in raw and b"visible1" in raw and b"visible2" in raw
