"""核心定时任务与每日简报引擎、工具与 HTTP 路由测试。"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from server import routes_schedules
from services import extensions, memory_profile, schedule_tools, scheduler


@contextmanager
def _isolated_sched_env():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old_cfg = scheduler.CONFIG_FILE
        old_runs = scheduler.RUNS_FILE
        old_active = memory_profile.active_key()
        scheduler.CONFIG_FILE = root / "config" / "schedules.json"
        scheduler.RUNS_FILE = root / "config" / "schedule_runs.json"
        scheduler._running_ids.clear()
        memory_profile.set_active_key("web:main")
        try:
            yield root
        finally:
            scheduler.CONFIG_FILE = old_cfg
            scheduler.RUNS_FILE = old_runs
            scheduler._running_ids.clear()
            memory_profile.set_active_key(old_active)


class _FakeRunner:
    def __init__(self, *, quiet: float = 0.0, busy: bool = False, reply: str = "早安，今天晴转多云。") -> None:
        self._busy = threading.Lock()
        if busy:
            self._busy.acquire()
        self._quiet = quiet
        self.reply = reply
        self.calls: list[dict] = []

    def _quiet_left(self) -> float:
        return self._quiet

    def _get_settings(self):
        return None

    def run_scheduled(self, key: str, prompt: str, *, allow_work_tools: bool = False, source: str = "") -> str:
        self.calls.append(
            {
                "key": key,
                "prompt": prompt,
                "allow_work_tools": allow_work_tools,
                "source": source,
            }
        )
        return self.reply


class _Handler:
    def __init__(self, path: str, method: str = "GET", body: dict | None = None, bridge=None) -> None:
        self.path = path
        self.command = method
        self.bridge = bridge
        raw = json.dumps(body or {}).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status: int | None = None

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, key: str, value: str) -> None:
        return None

    def end_headers(self) -> None:
        return None


def test_schedule_next_run_calculations():
    # 2026-12-04 是周五
    fri_morning = datetime(2026, 12, 4, 8, 0, 0)
    fri_evening = datetime(2026, 12, 4, 18, 0, 0)

    # daily：未过今天 08:30 -> 今天；已过 -> 明天
    t1 = datetime.fromtimestamp(scheduler.compute_next_run({"kind": "daily", "at": "08:30"}, after=fri_morning))
    assert t1 == datetime(2026, 12, 4, 8, 30, 0)
    t2 = datetime.fromtimestamp(scheduler.compute_next_run({"kind": "daily", "at": "08:30"}, after=fri_evening))
    assert t2 == datetime(2026, 12, 5, 8, 30, 0)

    # weekdays：周五晚 -> 跳到下周一 2026-12-07
    t_wd = datetime.fromtimestamp(scheduler.compute_next_run({"kind": "weekdays", "at": "09:00"}, after=fri_evening))
    assert t_wd == datetime(2026, 12, 7, 9, 0, 0)
    assert t_wd.isoweekday() == 1

    # weekends：周五晚 -> 周六 2026-12-05
    t_we = datetime.fromtimestamp(scheduler.compute_next_run({"kind": "weekends", "at": "10:00"}, after=fri_evening))
    assert t_we == datetime(2026, 12, 5, 10, 0, 0)
    assert t_we.isoweekday() == 6

    # weekly：每周一/三 09:00，周五晚 -> 下周一
    t_wk = datetime.fromtimestamp(
        scheduler.compute_next_run({"kind": "weekly", "at": "09:00", "days": [1, 3]}, after=fri_evening)
    )
    assert t_wk == datetime(2026, 12, 7, 9, 0, 0)

    # interval：下限 15 分钟
    t_int = datetime.fromtimestamp(
        scheduler.compute_next_run({"kind": "interval", "interval_minutes": 5}, after=fri_morning)
    )
    assert t_int == fri_morning + timedelta(minutes=15)

    # once：精确解析
    t_once = datetime.fromtimestamp(
        scheduler.compute_next_run({"kind": "once", "run_at": "2026-12-10 14:20"}, after=fri_morning)
    )
    assert t_once == datetime(2026, 12, 10, 14, 20, 0)


def test_misfire_skip_and_run_once_within_2h():
    with _isolated_sched_env():
        base = datetime(2026, 12, 6, 8, 30, 0)
        ok, _, t_2h = scheduler.upsert_task(
            {
                "id": "m-2h",
                "name": "早安简报",
                "schedule": {"kind": "daily", "at": "08:30"},
                "action": {"type": "briefing", "sources": [], "prompt": "早安"},
                "misfire": "run_once_within_2h",
            },
            now=base - timedelta(minutes=10),
        )
        assert ok and t_2h is not None
        ok, _, t_skip = scheduler.upsert_task(
            {
                "id": "m-skip",
                "name": "可跳过任务",
                "schedule": {"kind": "daily", "at": "08:30"},
                "action": {"type": "briefing", "sources": [], "prompt": "跳过"},
                "misfire": "skip",
            },
            now=base - timedelta(minutes=10),
        )
        assert ok and t_skip is not None

        # 迟到 1 小时（在 2 小时内）：m-2h 补跑 1 次，m-skip 直接跳过
        runner = _FakeRunner()
        res1 = scheduler.tick(runner, now=base + timedelta(hours=1))
        assert [r["task_id"] for r in res1] == ["m-2h"]
        assert len(runner.calls) == 1

        # 再 tick 一次绝不连发
        res2 = scheduler.tick(runner, now=base + timedelta(hours=1, minutes=1))
        assert res2 == []

        # 超过 2 小时（迟到 3 小时）：即使是 run_once_within_2h 也不补跑
        ok, _, _ = scheduler.upsert_task(
            {
                "id": "m-late",
                "name": "超时任务",
                "schedule": {"kind": "daily", "at": "08:30"},
                "action": {"type": "briefing", "sources": [], "prompt": "超时"},
                "misfire": "run_once_within_2h",
            },
            now=base - timedelta(minutes=10),
        )
        assert ok
        res3 = scheduler.tick(runner, now=base + timedelta(hours=3))
        assert res3 == []
        late = scheduler.get_task("m-late")
        assert late is not None and late["last_status"] == "skipped_misfire"
        assert late["last_result_status"] == "not_run"


def test_busy_lock_and_respect_quiet():
    with _isolated_sched_env():
        base = datetime(2026, 12, 6, 9, 0, 0)
        scheduler.upsert_task(
            {
                "id": "q1",
                "name": "勿扰测试",
                "schedule": {"kind": "daily", "at": "09:00"},
                "action": {"type": "agent_prompt", "prompt": "检查状态"},
                "respect_quiet": True,
            },
            now=base - timedelta(minutes=5),
        )

        # 正在聊天（busy=True）-> 礼让，不执行也不改状态
        busy_runner = _FakeRunner(busy=True)
        assert scheduler.tick(busy_runner, now=base + timedelta(seconds=5)) == []
        assert len(busy_runner.calls) == 0

        # 勿扰中（quiet=600s）-> 跳过并推到下一周期
        quiet_runner = _FakeRunner(quiet=600.0)
        assert scheduler.tick(quiet_runner, now=base + timedelta(seconds=10)) == []
        assert len(quiet_runner.calls) == 0
        task = scheduler.get_task("q1")
        assert task is not None and task["last_status"] == "skipped_quiet"
        assert task["last_result_status"] == "not_run"


@contextmanager
def _todo_env():
    with (
        _isolated_sched_env() as root,
        mock.patch.object(extensions, "EXT_DIR", root / "extensions"),
        mock.patch.object(extensions, "STATE_FILE", root / "config" / "extensions.json"),
        mock.patch.object(scheduler, "DATA_DIR", root),
    ):
        folder = extensions.EXT_DIR / "todo"
        folder.mkdir(parents=True)
        source = Path(__file__).resolve().parents[2] / "data" / "extensions" / "todo"
        for name in ("manifest.json", "todo.py"):
            shutil.copyfile(source / name, folder / name)
        extensions.set_enabled("todo", True)
        (runtime,) = extensions.load_runtimes()
        tools = {tool.name: tool for tool in runtime.tools}
        yield folder, tools


def test_briefing_reads_real_todo_extension_and_respects_switch():
    with _todo_env() as (folder, tools):
        task = {"action": {"sources": ["todo"]}}
        assert "尚未创建" in scheduler._source_todo()
        assert not (folder / "data").exists()
        asyncio.run(tools["add_todo"].call({"text": "提交周报"}))
        collected = scheduler.collect_briefing_sources(task)
        assert collected["todo"] == "1. 提交周报"
        assert "提交周报" in scheduler.compose_briefing_prompt(task, collected)
        extensions.set_enabled("todo", False)
        assert scheduler.collect_briefing_sources(task) == {}
        extensions.set_enabled("todo", True)
        asyncio.run(tools["done_todo"].call({"number": "1"}))
        assert scheduler._source_todo() == "当前没有未完成待办。"


def test_briefing_todo_legacy_fallback_only_when_current_file_missing():
    with _todo_env() as (folder, tools):
        legacy = folder / "todos.json"
        legacy.write_text('[{"text":"旧事项"}]', encoding="utf-8")
        assert scheduler._source_todo() == "1. 旧事项"
        assert "旧事项" in asyncio.run(tools["list_todos"].call({}))
        asyncio.run(tools["done_todo"].call({"number": "1"}))
        assert scheduler._source_todo() == "当前没有未完成待办。"
        assert "旧事项" in legacy.read_text(encoding="utf-8")


def test_briefing_damaged_todos_never_overwritten_or_replaced_by_legacy():
    with _todo_env() as (folder, tools):
        (folder / "todos.json").write_text('[{"text":"旧事项"}]', encoding="utf-8")
        current = folder / "data" / "todos.json"
        current.parent.mkdir(exist_ok=True)
        for invalid in ("[", "{}", '[{"text":"有效"},null]'):
            current.write_text(invalid, encoding="utf-8")
            note = scheduler._source_todo()
            assert "不可用" in note and "旧事项" not in note
            assert current.read_text(encoding="utf-8") == invalid
            assert "不可用" in asyncio.run(tools["add_todo"].call({"text": "新事项"}))
            assert "不可用" in asyncio.run(tools["done_todo"].call({"number": "1"}))
            assert current.read_text(encoding="utf-8") == invalid


def test_schedule_agent_reply_does_not_verify_execution():
    with _isolated_sched_env():
        config = {"id": "agent", "name": "日常", "action": {"type": "agent_prompt", "prompt": "清日常"}}
        ok, _, task = scheduler.upsert_task(config)
        assert ok
        for reply in ("队列忙，启动失败", "已开始日常队列", "所有任务已成功完成"):
            rec = scheduler._execute_task(task, _FakeRunner(reply=reply))
            assert rec["status"] == "replied" and rec["result_status"] == "unverified"
            assert rec["summary"] == reply
            assert scheduler.load_runs()[0] == rec
        scheduler.upsert_task({**task, "name": "改名后的日常"})
        saved = scheduler.get_task("agent")
        assert saved["last_status"] == "replied" and saved["last_result_status"] == "unverified"
        assert saved["last_summary"] == reply
        empty = scheduler._execute_task(task, _FakeRunner(reply=""))
        assert empty["status"] == "empty" and empty["result_status"] == "unverified"
        runner = _FakeRunner()
        with mock.patch.object(runner, "run_scheduled", side_effect=TimeoutError("超时")):
            error = scheduler._execute_task(task, runner)
        assert error["status"] == "error" and error["result_status"] == "unverified"


def test_schedule_result_status_for_briefing_empty_error_and_legacy():
    with _isolated_sched_env():
        legacy = {"task_id": "old", "status": "ok", "summary": "旧摘要"}
        scheduler._record_run(legacy)
        _, _, task = scheduler.upsert_task({"id": "brief", "name": "早报"})
        rec = scheduler._execute_task(task, _FakeRunner())
        assert rec["status"] == "ok" and rec["result_status"] == "generated"
        assert scheduler.get_task("brief")["last_result_status"] == "generated"
        empty = scheduler._execute_task(task, _FakeRunner(reply="  "))
        assert empty["status"] == "empty" and empty["result_status"] == "failed"
        runner = _FakeRunner()
        with mock.patch.object(runner, "run_scheduled", side_effect=RuntimeError("连接中断")):
            error = scheduler._execute_task(task, runner)
        assert error["status"] == "error" and error["result_status"] == "failed"
        assert scheduler.public_view()["runs"][-1] == legacy
        assert scheduler.get_task("brief")["last_result_status"] == "failed"


def test_briefing_multi_source_fault_tolerance():
    task = {
        "id": "b1",
        "name": "早安简报",
        "session_key": "web:main",
        "action": {
            "type": "briefing",
            "sources": ["weather", "todo", "profile_promises"],
            "web_queries": [],
            "prompt": "简洁整理一下。",
        },
    }

    def _boom():
        raise RuntimeError("weather api timeout")

    collected = scheduler.collect_briefing_sources(
        task,
        source_overrides={
            "weather": _boom,
            "todo": lambda: "1. 提交周报\n2. 买咖啡",
            "profile_promises": lambda: "[约定] 周五晚上吃火锅",
        },
    )
    assert "weather" not in collected
    assert "提交周报" in collected["todo"]
    assert "吃火锅" in collected["profile_promises"]
    prompt = scheduler.compose_briefing_prompt(task, collected)
    assert "提交周报" in prompt and "吃火锅" in prompt and "简洁整理一下" in prompt


def test_default_readonly_mode_and_manual_run_preserves_next_run():
    with _isolated_sched_env():
        base = datetime(2026, 12, 6, 8, 0, 0)
        ok, _, task = scheduler.upsert_task(
            {
                "id": "ro1",
                "name": "只读简报",
                "schedule": {"kind": "daily", "at": "08:30"},
                "action": {"type": "briefing", "sources": [], "prompt": "问好"},
            },
            now=base,
        )
        assert ok and task is not None
        assert task["allow_work_tools"] is False
        orig_next = task["next_run_at"]

        # 手动试跑不改变原定 next_run_at，且 allow_work_tools 严格为 False
        runner = _FakeRunner(reply="早安，祝你今天顺利！")
        rec = scheduler._execute_task(task, runner, is_manual=True, now_ts=base.timestamp())
        assert rec["status"] == "ok" and rec["manual"] is True
        assert runner.calls[0]["allow_work_tools"] is False
        after_task = scheduler.get_task("ro1")
        assert after_task is not None and after_task["next_run_at"] == orig_next
        assert len(scheduler.load_runs()) == 1


def test_schedule_tools_enforce_readonly_and_crud():
    with _isolated_sched_env():
        rt = schedule_tools.active_runtimes()[0]
        assert rt.chat_safe is True
        by_name = {t.name: t for t in rt.tools}

        out_create = asyncio.run(
            by_name["schedule_create"].call(
                {"name": "晨间简报", "kind": "daily", "at": "08:30", "prompt": "汇总待办"}
            )
        )
        assert "已创建定时任务" in out_create
        tasks = scheduler.load_tasks()
        assert len(tasks) == 1 and tasks[0]["allow_work_tools"] is False

        out_list = asyncio.run(by_name["schedule_list"].call({}))
        assert "晨间简报" in out_list

        out_toggle = asyncio.run(by_name["schedule_toggle"].call({"id_or_name": "晨间简报", "enabled": "false"}))
        assert "已暂停" in out_toggle
        assert scheduler.load_tasks()[0]["enabled"] is False

        out_del = asyncio.run(by_name["schedule_delete"].call({"id_or_name": "晨间简报"}))
        assert "已删除" in out_del
        assert scheduler.load_tasks() == []


def test_routes_schedules_crud_and_run():
    with _isolated_sched_env():
        class _Bridge:
            def __init__(self) -> None:
                self._proactive = _FakeRunner()

        bridge = _Bridge()

        h_save = _Handler(
            "/api/schedules",
            method="POST",
            body={
                "id": "r1",
                "name": "晚间复盘",
                "schedule": {"kind": "daily", "at": "22:00"},
                "action": {"type": "briefing", "sources": [], "prompt": "复盘今日"},
            },
            bridge=bridge,
        )
        routes_schedules.save_schedule(h_save)
        assert h_save.status == 200
        d_save = json.loads(h_save.wfile.getvalue().decode("utf-8"))
        assert d_save["ok"] is True and d_save["task"]["id"] == "r1"

        h_list = _Handler("/api/schedules", method="GET", bridge=bridge)
        routes_schedules.list_schedules(h_list)
        assert h_list.status == 200
        d_list = json.loads(h_list.wfile.getvalue().decode("utf-8"))
        assert len(d_list["tasks"]) == 1 and len(d_list["presets"]) == len(scheduler.PRESETS)

        h_tog = _Handler("/api/schedules/r1/toggle", method="POST", body={"enabled": False}, bridge=bridge)
        routes_schedules.schedule_action(h_tog)
        assert h_tog.status == 200
        assert scheduler.get_task("r1")["enabled"] is False

        h_run = _Handler("/api/schedules/r1/run", method="POST", bridge=bridge)
        routes_schedules.schedule_action(h_run)
        assert h_run.status == 200

        h_del = _Handler("/api/schedules/r1", method="DELETE", bridge=bridge)
        routes_schedules.schedule_action(h_del)
        assert h_del.status == 200
        assert scheduler.load_tasks() == []
