"""M4 用真实聊天桥、调度器与临时任务库，隔离档案、模型与外部通知。"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from agent_core.engine.context import Reply
from agent_core.session import SessionStore
from ext_tools import ExtToolRegistry
from services import memory_profile, proactive_web, push_relay, scheduler, task_followups, task_tools
from services.chat_bridge import Bridge
from services.task_store import TaskStore, _MIGRATIONS
from tests.test_game_tasks import _api
from tests.test_proactive_fact import NOW, _fact
from tests.test_scheduler import _isolated_sched_env
from tests.test_task_plans import HUMAN, _create

KEY = "web:main"


def _ts(when):
    return datetime.fromisoformat(when + "+08:00").timestamp()


def _plan(**kw):
    body = dict(goal="面试准备", criteria="完成一轮模拟面试", steps=[HUMAN], cadence="daily",
                follow_up_at="2026-12-28T20:00", due_at="2027-01-01T14:00",
                reminder_until="2027-01-01T12:00", utc_offset="+08:00")
    return {**body, **kw}


@contextmanager
def _env(settings):
    env = SimpleNamespace(now=_ts("2026-12-28T19:00"), quiet=0, prompts=[], events=[],
                          on_brief=None, response="晚间简报到了。")

    async def turn(stim, channel, conversation):
        env.prompts.append(stim.text)
        if env.on_brief:
            env.on_brief()
        if env.response:
            conversation.add_assistant(env.response)
        return Reply(text=env.response)

    with (_isolated_sched_env() as root, mock.patch.object(push_relay, "notify_async") as push,
          mock.patch.object(proactive_web, "FILE", root / "proactive.json"),
          mock.patch.object(memory_profile, "items", return_value=[]) as facts,
          mock.patch("services.proactive_runner.memory_recall.install")):
        agent = SimpleNamespace(turn=turn, memory=SimpleNamespace(summarizer=None, prompt_tokens={}),
                                persona=None, llm=SimpleNamespace(last_usage={}),
                                tools=ExtToolRegistry(settings, runtimes=task_tools.active_runtimes()))
        bridge = Bridge(settings, agent, SessionStore())
        try:
            bridge.active_key = KEY
            bridge.task_store = TaskStore(root / "tasks.db")
            runner = bridge._proactive
            runner._apply_persona = mock.Mock()
            runner._quiet_left = lambda: env.quiet
            runner._emit = env.events.append
            runner._publish_pet_bubble = mock.Mock()
            env.bridge, env.runner, env.push, env.facts = bridge, runner, push, facts
            env.replies = lambda: [e["text"] for e in env.events if e["type"] == "reply"]
            bound = bridge.personal_tasks

            def service(**kw):
                tasks = bound(**kw)
                tasks._clock = lambda: env.now
                return tasks

            def tick(when):
                env.now = _ts(when)
                return scheduler.tick(runner, now=datetime.fromtimestamp(env.now))

            bridge.personal_tasks = service
            env.tick = tick
            env.get = lambda tid: service().get(tid)
            env.create = lambda **kw: _create(bridge, _plan(**kw))
            env.action = lambda tid, action, **kw: _api(bridge, f"/api/tasks/{tid}/{action}",
                                                        dict(version=env.get(tid)["version"], **kw))
            yield env
        finally:
            bridge.shutdown()


def _briefing(when="2026-12-28T20:00"):
    ok, err, rule = scheduler.upsert_task(dict(name="晚间简报", session_key=KEY,
        schedule={"kind": "daily", "at": "20:00"}, action={"type": "briefing", "sources": ["profile_promises"]}))
    assert ok, err
    rule["next_run_at"] = _ts(when)
    scheduler.save_tasks([rule])
    return rule


def test_followups_tick_owner_chat_restart_and_daily(make_settings):
    with _env(make_settings()) as e:
        tid = e.create()
        e.tick("2026-12-28T19:59")
        assert not e.replies()
        e.tick("2026-12-28T20:00")
        e.tick("2026-12-28T20:00")
        e.bridge.task_store = TaskStore(e.bridge.task_store.path)
        e.tick("2026-12-28T20:01")
        msg, = e.replies()
        assert "面试准备" in msg and "模拟面试" in msg and not e.prompts
        assert [ev["type"] for ev in e.events] == ["reply", "task_card"]
        assert all(ev["owner"] == KEY for ev in e.events) and e.events[-1]["id"] == tid
        assert e.bridge.sessions.get(KEY).turns[-1]["content"] == msg
        assert e.push.call_count == 1 and e.runner._publish_pet_bubble.call_count == 1
        assert e.get(tid)["follow_up_at"] == _ts("2026-12-29T20:00")
        e.tick("2026-12-29T20:00")
        assert len(e.replies()) == 2 and e.get(tid)["status"] == "waiting"
        assert not e.get(tid)["runs"]


def test_followups_quiet_busy_pause_persona_and_resume(make_settings):
    with _env(make_settings()) as e:
        tid = e.create()
        e.quiet = 45
        e.tick("2026-12-28T20:00")
        e.quiet = 0
        with e.bridge._busy:
            e.tick("2026-12-28T20:01")
        e.action(tid, "pause")
        e.tick("2026-12-28T20:02")
        e.action(tid, "resume")
        e.bridge.active_key = "web:other"
        e.tick("2026-12-28T20:03")
        assert not e.events and not e.push.called and not e.bridge.sessions.get("web:other").turns
        e.bridge.active_key = KEY
        e.tick("2026-12-28T20:04")
        assert len(e.replies()) == 1 and e.runner.tray_notice()["text"]
        e.bridge.active_key = "web:other"
        assert not e.runner.tray_notice()["text"]


def test_followups_offline_catchup_cutoff_and_end_state(make_settings):
    with _env(make_settings()) as e:
        daily = e.create()
        once = e.create(goal="一次", cadence="once")
        end = e.create(goal="已截止", reminder_until="2026-12-30T20:01")
        e.tick("2026-12-30T20:01")
        msg, = e.replies()
        assert "面试准备" in msg and "已截止" not in msg and "一次" not in msg
        assert not e.get(once)["follow_up_at"] and not e.get(end)["follow_up_at"]
        assert e.get(daily)["follow_up_at"] == _ts("2026-12-31T20:00")
        with e.bridge._busy:
            e.tick("2027-01-01T12:00")
        e.tick("2027-01-04T20:00")
        task = e.get(daily)
        assert task["status"] == "waiting" and task["steps"][0]["status"] == "pending"
        assert not task["follow_up_at"] and not task["followup_enabled"] and len(e.replies()) == 1
        assert "截止" in task["events"][-1]["reason"]


def test_followups_late_quiet_and_cross_midnight_no_replay(make_settings):
    with _env(make_settings()) as e:
        tid = e.create()
        other = e.create(goal="西区", utc_offset="-03:00", follow_up_at="2026-12-28T23:50", cadence="once")
        e.quiet = 9000
        e.tick("2026-12-28T20:30")
        e.quiet = 0
        e.tick("2026-12-28T22:01")
        e.tick("2026-12-29T11:01")
        assert e.get(tid)["follow_up_at"] == _ts("2026-12-29T20:00")
        assert not e.get(other)["follow_up_at"] and not e.replies()


def test_followups_mute_snooze_stop_and_rebook(make_settings):
    with _env(make_settings()) as e:
        tid = e.create()
        v = e.get(tid)["version"]
        e.action(tid, "mute_today")
        muted = e.get(tid)
        assert muted["muted_until"] == _ts("2026-12-29T00:00")
        _api(e.bridge, f"/api/tasks/{tid}/snooze", dict(version=v), 409)
        e.tick("2026-12-28T20:00")
        assert not e.replies()
        e.tick("2026-12-29T20:00")
        e.action(tid, "snooze")
        assert e.get(tid)["follow_up_at"] == _ts("2026-12-29T20:30")
        e.tick("2026-12-29T20:29")
        assert len(e.replies()) == 1
        e.tick("2026-12-29T20:30")
        assert len(e.replies()) == 2 and e.get(tid)["follow_up_at"] == _ts("2026-12-30T20:00")
        e.action(tid, "reschedule", when="2026-12-30T21:15")
        e.bridge.task_store = TaskStore(e.bridge.task_store.path)
        e.tick("2026-12-30T20:00")
        assert len(e.replies()) == 2
        e.tick("2026-12-30T21:15")
        assert e.get(tid)["follow_up_at"] == _ts("2026-12-31T20:00")
        e.action(tid, "reschedule", when="")
        e.tick("2026-12-31T20:00")
        assert len(e.replies()) == 3 and e.get(tid)["status"] == "waiting"


def test_followups_terminal_actions_and_stale_candidates(make_settings):
    with _env(make_settings()) as e:
        ids = [e.create(goal=goal) for goal in ["已完成", "已取消", "已改期", "静音"]]
        e.now = _ts("2026-12-28T20:00")
        batch = task_followups.scan(e.bridge.task_store, 7200, lambda: e.now)
        assert len(batch.slots) == 4
        e.action(ids[0], "complete")
        e.action(ids[1], "cancel")
        e.action(ids[2], "reschedule", when="2026-12-29T21:00")
        e.action(ids[3], "mute_today")
        e.runner.run_followups(batch)
        e.tick("2026-12-28T20:01")
        assert not e.replies()
        for tid, status in zip(ids, ("completed", "cancelled")):
            task = e.get(tid)
            assert task["status"] == status and not task["follow_up_at"] and task["cadence"] == "none"
        e.tick("2026-12-29T20:00")
        msg, = e.replies()
        assert "静音" in msg and "已" not in msg


def test_followups_duplicate_tick_and_daily_budget(make_settings):
    with _env(make_settings()) as e:
        tid = e.create()
        e.now = _ts("2026-12-28T20:00")
        batch = task_followups.scan(e.bridge.task_store, 7200, lambda: e.now)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: batch.claim(KEY, "chat", lambda: True), range(4)))
        assert sum(map(len, results)) == 1
        # 编辑计划、回拨后重新约到已用时刻都不能再发一次。
        e.action(tid, "save", **_plan(follow_up_at="2026-12-28T21:00"))
        e.tick("2026-12-28T21:00")
        e.now = _ts("2026-12-28T19:59")
        e.action(tid, "reschedule", when="2026-12-28T20:00")
        e.tick("2026-12-28T20:01")
        with e.bridge.task_store.transaction(write=False) as db:
            assert db.execute("SELECT count(*) FROM task_followups").fetchone()[0] == 1
        assert not e.replies()


def test_followups_chat_proposals_are_versioned(make_settings):
    with _env(make_settings()) as e, task_tools.user_turn(e.bridge, KEY):
        tid = e.create()
        original = e.get(tid)
        with mock.patch.object(e.bridge, "emit") as emit:
            for action in ["mute_today", "reschedule", "silence", "cancel"]:
                answer = task_tools._query("面试", action, "明晚再说" if action == "reschedule" else "")
                proposal = emit.call_args.args[0]
                assert proposal["action"] == action and "等待本人确认" in answer
                assert proposal["version"] == original["version"]
                if action == "reschedule":
                    assert proposal["when"] == "2026-12-29T20:00"
        assert e.get(tid) == original


def test_followups_briefing_merges_once_and_filters_memory(make_settings):
    with _env(make_settings()) as e:
        tid = e.create()
        e.facts.return_value = [_fact("约定", "今天做面试准备", 41), _fact("进行中", "另一种写法", 28, task_id=tid),
                                _fact("约定", "归还图书", 40)]
        proactive_web.set_session(KEY, True)
        with mock.patch.object(proactive_web, "_facts_for", e.facts):
            assert proactive_web.fact_tick(KEY, NOW, task_store=e.bridge.task_store)["text"] == "归还图书"
        other = task_followups.fact_filter(e.bridge.task_store, "web:other")
        assert "今天做面试准备" in scheduler._source_profile_promises("web:other", other)
        rule = _briefing()
        rule["action"]["sources"].append("todo")
        scheduler.save_tasks([rule])
        notes = []
        e.on_brief = lambda: notes.append(memory_profile.render_for_with_items(KEY)[0])
        with (mock.patch.object(memory_profile, "_read", return_value={"items": e.facts.return_value}),
              mock.patch.object(scheduler.extensions, "is_enabled", return_value=True),
              mock.patch.object(scheduler.todo_store, "read_items", return_value=[{"text": "面试准备"}, {"text": "买书"}])):
            record, = e.tick("2026-12-28T20:00")
            assert "面试准备" in memory_profile.render_for_with_items(KEY)[0]
        assert len(notes) == 1 and "面试准备" not in notes[0] and "归还图书" in notes[0]
        assert record["status"] == "ok" and "面试准备" not in str(scheduler.load_runs())
        prompt, = e.prompts
        assert "归还图书" in prompt and "买书" in prompt and "面试准备" not in prompt and "另一种写法" not in prompt
        msg, = e.replies()
        assert msg.startswith(e.response) and msg.count("面试准备") == 1
        turn, = e.bridge.sessions.get(KEY).turns
        assert turn["content"] == msg and e.push.call_count == 1
        assert "简报" in e.get(tid)["events"][-1]["reason"]


def test_followups_manual_trial_empty_brief_and_two_goals(make_settings):
    with _env(make_settings()) as e:
        tid = e.create()
        e.create(goal="毕业答辩", cadence="once")
        rule = _briefing()
        with e.bridge._busy:
            scheduler._execute_task(rule, e.runner, is_manual=True)
        assert e.replies() == [e.response] and e.get(tid)["follow_up_at"] == rule["next_run_at"]
        e.response = ""
        e.tick("2026-12-28T20:00")
        assert len(e.replies()) == 2 and all(g in e.replies()[1] for g in ("面试准备", "毕业答辩"))
        assert e.push.call_count == 2


def test_followups_cancel_during_briefing(make_settings):
    with _env(make_settings()) as e:
        tid = e.create()
        _briefing()
        e.on_brief = lambda: e.action(tid, "cancel")
        e.tick("2026-12-28T20:00")
        assert e.replies() == [e.response] and e.get(tid)["status"] == "cancelled"


def test_followups_v3_upgrade_requires_confirmation(make_settings):
    with _env(make_settings()) as e:
        path = e.bridge.task_store.path.parent / "old.db"
        db = sqlite3.connect(path)
        try:
            with db:
                for migration in _MIGRATIONS[:3]:
                    for statement in migration:
                        db.execute(statement)
                db.execute("PRAGMA user_version=3")
                db.execute("""INSERT INTO tasks(id,owner,goal,criteria,follow_up_at,source_ref,status,version,
                            created_at,updated_at,cadence,reminder_time)
                            VALUES('old',?,'面试准备','练习',?,'personal','waiting',1,0,0,'daily','20:00')""",
                           (KEY, _ts("2026-12-28T20:00")))
                db.execute("""INSERT INTO steps(task_id,position,title,depends_on,executor,tool,target,input_ref,criteria)
                              VALUES('old',1,'模拟面试','[]','user','','','','练习')""")
        finally:
            db.close()
        e.bridge.task_store = TaskStore(path)
        e.tick("2026-12-28T20:00")
        assert e.get("old")["follow_up_at"] and not e.get("old")["followup_enabled"] and not e.replies()
        e.action("old", "reschedule", when="2026-12-28T20:15")
        e.tick("2026-12-28T20:15")
        assert len(e.replies()) == 1
