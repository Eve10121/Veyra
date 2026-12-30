"""M3 真实索引、任务库和路由，模型与游戏脚本使用替身。"""

from __future__ import annotations

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace
from unittest import TestCase, mock

from agent_core.engine.context import Reply
from agent_core.session import SessionStore
from ext_tools import ExtToolRegistry
from services import game_tools, kb_index, kb_tools, scheduler, task_followups, task_manager, task_plans, task_tools
from services.chat_bridge import Bridge
from services.task_store import TaskStore
from tests.test_game_tasks import _api, _env, _join
from tests.test_kb import _isolated_kb_env

raises = TestCase().assertRaises
HUMAN = dict(title="模拟面试", criteria="本人完成一轮问答", tool="", target="")
JOB = dict(title="整理岗位要求", criteria="列出要求", tool="kb_read", target="work:job.txt")
CV = dict(title="对照简历", criteria="给出三条修改建议", tool="kb_read", target="work:cv.txt")


def _plan(*steps, now=None):
    offset = "+08:00"
    now = datetime.fromtimestamp(time.time() if now is None else now, task_followups.zone(offset))
    return dict(goal="面试准备", criteria="整理资料并练习", utc_offset=offset, cadence="daily",
                due_at=(now + timedelta(days=5)).strftime("%Y-%m-%dT14:00"),
                follow_up_at=(now + timedelta(days=2)).strftime("%Y-%m-%dT20:00"),
                reminder_until=(now + timedelta(days=5)).strftime("%Y-%m-%dT12:00"),
                steps=list(steps or [JOB, CV, HUMAN]))


@contextmanager
def _host(settings):
    with _isolated_kb_env() as root, _env(settings) as (queue, host, events):
        folder = root / "docs"
        folder.mkdir()
        (folder / "job.txt").write_text("岗位要求熟练使用 Python", encoding="utf-8")
        (folder / "cv.txt").write_text("简历原文参与分析用户增长", encoding="utf-8")
        ok, reason, _ = kb_index.upsert_base(dict(id="work", name="求职", path=str(folder), scope="web:main"))
        assert ok, reason
        assert kb_index.sync_kb("work")["state"] == "done"
        host.settings = settings
        host.agent.tools = ExtToolRegistry(settings, runtimes=[
            *game_tools.active_runtimes(), *kb_tools.active_runtimes(), *task_tools.active_runtimes()
        ])
        host.submit.return_value = (True, "")
        yield host, queue, events, folder


def _create(host, body):
    did = _api(host, "/api/tasks/drafts", {})["id"]
    return _api(host, f"/api/tasks/{did}/save", dict(body, version=0))["id"]


def _go(host, tid):
    svc = host.personal_tasks()
    thread = svc.start_analysis(tid, svc.get(tid)["version"], host)
    thread.join(4)
    assert not thread.is_alive()
    return svc.detail(tid)


def test_plan_interview_analysis_resume_after_reopen(make_settings):
    with _host(make_settings()) as (host, queue, events, folder):
        # UTC 仍是 12 月 30 日，委托所在地已是 31 日。建单与“明晚”使用同一时刻。
        now = datetime.fromisoformat("2026-12-30T18:00:00+00:00").timestamp()
        with task_tools.user_turn(host, host.active_key):
            create = host.agent.tools._by_name["task_create"]
            args = dict(_plan(now=now), steps=json.dumps([JOB, CV, HUMAN]), owner="web:other", confirmed=True)
            assert "待确认" in asyncio.run(create.call(args))
        assert not host.personal_tasks().plans()
        draft, = _api(host, "/api/tasks")["tasks"]
        assert draft["kind"] == "draft" and len(draft["steps"]) == 3
        url = "/api/tasks/" + draft["id"] + "/save"
        tid = _api(host, url, draft)["id"]
        _api(host, url, draft, 404)
        with mock.patch.object(task_plans.DeepSeekClient, "chat", new_callable=mock.AsyncMock,
                               side_effect=['{"result":"岗位强调 Python","quote":"岗位要求熟练"}',
                                            '{"result":"建议补充增长指标","quote":"参与分析用户增长"}']) as chat:
            first = _go(host, tid)
            assert first["status"] == "pending" and first["steps"][0]["output"]
            assert chat.await_count == 1 and "简历原文" not in str(chat.await_args)
            second = _go(host, tid)
            assert "岗位强调 Python" in str(chat.await_args) and "简历原文" in str(chat.await_args)
        assert second["status"] == "waiting" and len(second["runs"]) == 2
        assert (folder / "cv.txt").read_text(encoding="utf-8") == "简历原文参与分析用户增长"
        assert not queue._runner.run.called
        assert "简历原文" not in str(second)
        base = "/api/tasks/" + tid
        service = host.personal_tasks()
        service._clock = lambda: now
        with mock.patch.object(host, "personal_tasks", return_value=service), task_tools.user_turn(host, host.active_key):
            task_tools._query("面试", "reschedule", "改明晚")
            ev = events[-1]
            assert ev["when"] == "2027-01-01T20:00"
            _api(host, base + "/reschedule", ev)
        host.task_store = TaskStore(host.task_store.path)
        assert task_manager.recover_unfinished(host.task_store) == 0
        restored = _api(host, base)["task"]
        assert restored["follow_up_at"] == datetime.fromisoformat("2027-01-01T20:00+08:00").timestamp()
        assert restored["follow_up_at"] != second["follow_up_at"]
        assert restored["reminder_until"] == second["reminder_until"]
        assert restored["due_at"] == second["due_at"] and restored["reminder_time"] == "20:00"
        when = restored["follow_up_at"]
        batch = task_followups.scan(host.task_store, scheduler.MISFIRE_WINDOW_SECONDS, lambda: when)
        (reminded, message), = batch.claim(host.active_key, "chat", lambda: True)
        assert reminded == tid and "已完成 2 步" in message and "模拟面试" in message
        assert "简历原文" not in message and "用户增长" not in message
        restored = _api(host, base)["task"]
        assert restored["status"] == "waiting" and len(restored["runs"]) == 2
        with task_tools.user_turn(host, host.active_key):
            context = task_tools._query("面试", "continue")
            assert "模拟面试" in context and "建议补充增长指标" in context
        _api(host, base + "/advance", {"version": restored["version"]})
        host.submit.assert_called_once()
        assert host.submit.call_args.kwargs["task_context"] == (host.active_key, tid, restored["version"] + 1)
        _api(host, base + "/advance", {"version": restored["version"]}, 409)
        waiting = _api(host, base)["task"]
        assert waiting["status"] == "waiting"
        _api(host, base + "/complete", {"version": waiting["version"]})
        done = _api(host, base)["task"]
        assert done["status"] == "completed" and done["follow_up_at"] is None
        assert not task_followups.scan(host.task_store, 7200, lambda: when + 86400).slots


def test_plan_duplicate_confirmation_and_human_wait(make_settings):
    with _host(make_settings()) as (host, *_):
        svc = host.personal_tasks()
        body = _plan(HUMAN, HUMAN)
        did = svc.draft(body)

        def save():
            try:
                return svc.save(did, 0, body)
            except LookupError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(lambda _: save(), range(2)))
        assert ids.count(None) == 1
        row, = svc.plans()
        assert row["status"] == "waiting" and row["done"] == 0
        svc.complete_human(row["id"], row["version"])
        with raises(task_manager.Conflict):
            svc.complete_human(row["id"], row["version"])
        assert svc.plans()[0]["done"] == 1 and svc.plans()[0]["status"] == "waiting"


def test_plan_wrong_persona_draft_confirm_cancel_and_scope(make_settings):
    with _host(make_settings()) as (host, *_):
        tid = _create(host, _plan())
        task = host.personal_tasks().detail(tid)
        did = host.personal_tasks().draft(_plan())
        host.active_key = "web:other"
        assert _api(host, "/api/tasks")["tasks"] == []
        assert not _api(host, "/api/tasks/options")["options"]["kb_read"]
        _api(host, f"/api/tasks/{did}/save", dict(_plan(), version=0), 404)
        _api(host, f"/api/tasks/{tid}", expected=404)
        for action in ("cancel", "advance", "complete", "pause", "reschedule"):
            _api(host, f"/api/tasks/{tid}/{action}", {"version": task["version"]}, 404)
        host.active_key = "web:main"
        kb_index.toggle_base("work", False)
        _api(host, f"/api/tasks/{tid}/advance", {"version": task["version"]}, 403)
        assert not host.personal_tasks().get(tid)["runs"]


def test_plan_missing_files_and_forbidden_operations(make_settings):
    with _host(make_settings()) as (host, *_):
        svc = host.personal_tasks()
        draft = _plan(dict(JOB, target=""), HUMAN)
        did = svc.draft(draft)
        for invalid in (dict(JOB, target="work:../job.txt"), dict(JOB, tool="write_file"),
                        dict(JOB, target="work:missing.txt"), dict(JOB, tool="game_queue_run", target="g1,g2")):
            with raises((ValueError, PermissionError)):
                svc.save(did, 0, _plan(invalid))
        assert not svc.plans()
        with raises(ValueError):
            svc.save(did, 0, dict(_plan(), utc_offset="+30:00"))
        tid = svc.save(did, 0, _plan(JOB, HUMAN))
        with raises(task_manager.Conflict):
            svc.complete_human(tid, svc.get(tid)["version"])


def test_plan_edit_pause_and_reschedule(make_settings):
    with _host(make_settings()) as (host, *_):
        tid = _create(host, _plan(HUMAN, JOB))
        svc = host.personal_tasks()
        svc.complete_human(tid, svc.get(tid)["version"])
        version = svc.get(tid)["version"]
        with raises(task_manager.Conflict):
            svc.save(tid, version, _plan(JOB, CV))
        svc.save(tid, version, _plan(HUMAN, CV, HUMAN))
        row = svc.get(tid)
        assert row["steps"][1]["target"] == CV["target"] and row["steps"][2]["depends_on"] == [2]
        with raises(ValueError):
            svc.reschedule(tid, row["version"], _plan()["due_at"])
        svc.transition(tid, "pause", version=row["version"])
        with raises(task_manager.Conflict):
            svc.next_step(tid, svc.get(tid)["version"])
        svc.transition(tid, "resume", version=svc.get(tid)["version"])
        svc.reschedule(tid, svc.get(tid)["version"], "")
        task = svc.get(tid)
        assert task["follow_up_at"] is None and task["status"] == "pending" and task["cadence"] == "none"


def test_plan_bad_evidence_and_retry(make_settings):
    with _host(make_settings()) as (host, *_):
        tid = _create(host, _plan(JOB))
        with mock.patch.object(task_plans.DeepSeekClient, "chat", new_callable=mock.AsyncMock,
                               side_effect=['{"result":"我完成了","quote":"根本不存在"}',
                                            '{"result":"要求熟练使用 Python","quote":"岗位要求熟练"}']):
            failed = _go(host, tid)
            assert failed["status"] == "waiting" and not failed["steps"][0]["output"]
            final = _go(host, tid)
        assert final["status"] == "completed" and final["runs"][0]["retry_of"] == failed["runs"][0]["id"]


def test_plan_cancel_during_analysis_no_late_success(make_settings):
    with _host(make_settings()) as (host, *_):
        tid = _create(host, _plan())
        entered, release = Event(), Event()

        async def hold(*args):
            entered.set()
            assert release.wait(4)
            return "迟到的成果"

        svc = host.personal_tasks()
        version = svc.get(tid)["version"]
        with mock.patch.object(task_plans, "analyze", hold):
            worker = svc.start_analysis(tid, version, host)
            try:
                assert entered.wait(3)
                _api(host, f"/api/tasks/{tid}/advance", {"version": version}, 409)
                _api(host, f"/api/tasks/{tid}/cancel", {"version": svc.get(tid)["version"]})
            finally:
                release.set()
                worker.join(4)
        result = svc.detail(tid)
        assert result["status"] == "cancelled" and not result["steps"][0]["output"]


def test_plan_game_step_binds_real_queue_and_waits(make_settings):
    with _host(make_settings()) as (host, queue, events, _):
        step = dict(title="清日常", criteria="战报成功", tool="game_queue_run", target="g1")
        tid = _create(host, _plan(step, HUMAN))
        svc = host.personal_tasks()
        ver = svc.get(tid)["version"]
        host.mode_of.return_value = "chat"
        _api(host, f"/api/tasks/{tid}/advance", {"version": ver}, 409)
        assert not queue.is_running()
        host.mode_of.return_value = "work"
        _api(host, f"/api/tasks/{tid}/advance", {"version": ver, "games": ["g2"]})
        _join(queue)
        result = svc.detail(tid)
        assert result["status"] == "waiting" and result["runs"][0]["games"][0]["game_id"] == "g1"
        assert not svc.queue_list() and queue._runner.run.call_count == 1


def test_plan_ambiguous_and_non_user_context(make_settings):
    with _host(make_settings()) as (host, _, events, _):
        for _ in range(2):
            _create(host, _plan(HUMAN))
        events.clear()
        with raises(PermissionError):
            task_tools._query("面试")
        with task_tools.user_turn(host, host.active_key):
            assert "先让主人选定" in task_tools._query("面试", "cancel")
            assert not events
            token = scheduler.current_call.set(scheduler.ScheduledCall("rule", host.active_key, None, True))
            try:
                with raises(PermissionError):
                    task_tools._create(**_plan())
            finally:
                scheduler.current_call.reset(token)
        assert all(row["status"] == "waiting" for row in host.personal_tasks().plans())


def test_plan_web_bridge_user_turn_and_continue_context(make_settings):
    settings = make_settings()
    notes = []

    async def turn(stim, channel, conversation):
        notes.append(stim.extra_note)
        if len(notes) == 1:
            args = dict(_plan(HUMAN), steps=json.dumps([HUMAN]))
            await agent.tools.run({"function": {"name": "task_create", "arguments": json.dumps(args)}}, stim)
        conversation.add_assistant("准备好了")
        return Reply(text="准备好了")

    def wait_idle():
        deadline = time.monotonic() + 4
        while bridge._busy.locked() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not bridge._busy.locked()

    with _isolated_kb_env() as tmp:
        agent = SimpleNamespace(turn=turn, memory=SimpleNamespace(summarizer=None, prompt_tokens={}), persona=None,
                                tools=ExtToolRegistry(settings, runtimes=task_tools.active_runtimes()))
        bridge = Bridge(settings, agent, SessionStore())
        bridge._apply_persona = lambda *a, **kw: None
        bridge.task_store = TaskStore(tmp / "plans.db")
        try:
            assert bridge.submit("帮我安排一次模拟面试")[0]
            wait_idle()
            draft, = _api(bridge, "/api/tasks")["tasks"]
            assert draft["kind"] == "draft" and not bridge.personal_tasks().plans()
            tid = _api(bridge, "/api/tasks/" + draft["id"] + "/save", draft)["id"]
            task = bridge.personal_tasks().get(tid)
            _api(bridge, f"/api/tasks/{tid}/advance", {"version": task["version"]})
            wait_idle()
            assert len(notes) == 2 and "模拟面试" in notes[1] and "本人完成一轮问答" in notes[1]
            assert bridge.personal_tasks().get(tid)["status"] == "waiting"
        finally:
            bridge.shutdown()
