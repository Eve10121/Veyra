"""后台长任务注册表与游戏日常异步启动约定（2026-12-18）。"""

from __future__ import annotations

import importlib.util
import threading
import time
from pathlib import Path
from unittest import mock

from services import bg_tasks, game_lock
from tests.test_persistence import scratch

M7A = Path(__file__).resolve().parents[2] / "data" / "extensions" / "m7a" / "m7a_tools.py"


class _Bridge:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.proactive_calls: list[tuple] = []

    def emit(self, ev: dict) -> None:
        self.events.append(dict(ev))

    def proactive(self, text: str, source: str = "扩展", post_images=None) -> bool:
        self.proactive_calls.append((text, source, list(post_images or [])))
        return True


def _wait_until(pred, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


def _actions(bridge: _Bridge, action: str) -> list[dict]:
    return [ev for ev in bridge.events if ev.get("type") == "bg_task" and ev.get("action") == action]


def test_bg_task_start_returns_immediately_progresses_and_broadcasts_result():
    bg_tasks.reset()
    bridge = _Bridge()
    gate = threading.Event()
    finished = threading.Event()

    def worker(update_stage):
        gate.wait(2.0)
        update_stage("正在跑第二步")
        finished.set()
        return {"text": "星铁日常跑完了", "ok": True, "images": [b"\x89PNG\r\n\x1a\nfake"]}

    t0 = time.monotonic()
    task = bg_tasks.start(
        "game_daily",
        "星铁日常",
        worker,
        game="starrail",
        cancel_fn=lambda: (True, "已停"),
        bridge=bridge,
    )
    elapsed = time.monotonic() - t0

    assert elapsed < 0.5, f"start 应秒回，实际耗时 {elapsed:.2f}s"
    assert task["task_id"]
    assert task["title"] == "星铁日常" and task["status"] == "running"
    assert _actions(bridge, "started")[0]["task"]["task_id"] == task["task_id"]
    assert bg_tasks.list_active()[0]["task_id"] == task["task_id"]

    gate.set()
    assert finished.wait(2.0)
    assert _wait_until(lambda: len(_actions(bridge, "finished")) == 1)
    assert _actions(bridge, "progress")[0]["task"]["stage"] == "正在跑第二步"
    done = _actions(bridge, "finished")[0]
    assert done["ok"] is True and done["summary"] == "星铁日常跑完了"
    assert bridge.proactive_calls
    assert bridge.proactive_calls[0][0] == "星铁日常跑完了"
    assert bridge.proactive_calls[0][1] == "星铁日常"
    assert bg_tasks.list_active() == []
    snap = bg_tasks.get(task["task_id"])
    assert snap is not None and snap["status"] == "done" and snap["ok"] is True


def test_bg_task_stop_invokes_cancel_fn_and_emits_stopped():
    bg_tasks.reset()
    bridge = _Bridge()
    cancelled = threading.Event()
    release_worker = threading.Event()

    def worker(update_stage):
        release_worker.wait(2.0)
        return "结束后不该再播报"

    def cancel():
        cancelled.set()
        release_worker.set()
        return True, "已停止星铁日常"

    task = bg_tasks.start(
        "game_daily", "星铁日常", worker, game="starrail", cancel_fn=cancel, bridge=bridge
    )
    ok, message = bg_tasks.stop(task["task_id"])
    assert ok and "已停止" in message
    assert cancelled.wait(1.0)
    assert bg_tasks.list_active() == []
    assert bg_tasks.get(task["task_id"])["status"] == "stopped"
    assert _actions(bridge, "stopped")
    assert bridge.proactive_calls == []


def test_bg_task_exception_is_reported_not_swallowed():
    bg_tasks.reset()
    bridge = _Bridge()

    def boom(update_stage):
        raise RuntimeError("炸了")

    task = bg_tasks.start("demo", "演示任务", boom, bridge=bridge)
    assert _wait_until(lambda: len(_actions(bridge, "finished")) == 1)
    done = _actions(bridge, "finished")[0]
    assert done["ok"] is False and "炸了" in done["summary"]
    assert bridge.proactive_calls and "炸了" in bridge.proactive_calls[0][0]
    assert bg_tasks.get(task["task_id"])["status"] == "failed"


def _load_m7a():
    spec = importlib.util.spec_from_file_location("m7a_bg_under_test", M7A)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _GatedBusyBridge:
    """首次 proactive 时对话忙返回 False，空闲后返回 True。"""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self._busy = threading.Lock()
        self._busy.acquire()
        self.busy_hits = 0
        self.proactive_calls: list[tuple] = []
        self.first_busy = threading.Event()
        self.sessions_touched = 0

    def emit(self, ev: dict) -> None:
        self.events.append(dict(ev))

    def proactive(self, text: str, source: str = "扩展", post_images=None) -> bool:
        self.proactive_calls.append((text, source, list(post_images or [])))
        if self._busy.locked():
            self.busy_hits += 1
            self.first_busy.set()
            return False
        return True

    @property
    def sessions(self):
        self.sessions_touched += 1
        raise AssertionError("忙碌重试路径不应访问 conversation/sessions")


def test_bg_task_proactive_busy_then_idle_retries_and_delivers():
    bg_tasks.reset()
    bridge = _GatedBusyBridge()
    with (
        mock.patch.object(bg_tasks, "PROACTIVE_RETRY_INTERVAL", 0.01),
        mock.patch.object(bg_tasks, "PROACTIVE_RETRY_TIMEOUT", 0.5),
    ):
        task = bg_tasks.start("demo", "演示任务", lambda _s: "完成结果", bridge=bridge)
        assert bridge.first_busy.wait(1.0), "应先尝试 proactive 并撞到对话忙"
        bridge._busy.release()
        assert _wait_until(lambda: len(bridge.proactive_calls) >= 2)
        assert _wait_until(lambda: bg_tasks.get(task["task_id"])["status"] == "done")
    assert bridge.proactive_calls[-1][0] == "完成结果"
    assert bridge.sessions_touched == 0
    assert not any(ev.get("type") == "event" for ev in bridge.events)
    assert not any(ev.get("type") == "reply" for ev in bridge.events)


class _AlwaysFailBridge:
    """始终 proactive 失败的桥；任何直接写会话的尝试都会立刻报错。"""

    def __init__(self, *, busy: bool = False) -> None:
        self.events: list[dict] = []
        self._busy = threading.Lock()
        if busy:
            self._busy.acquire()
        self.proactive_calls = 0
        self.session_gets = 0

    def emit(self, ev: dict) -> None:
        self.events.append(dict(ev))

    def proactive(self, text: str, source: str = "扩展", post_images=None) -> bool:
        self.proactive_calls += 1
        return False

    @property
    def sessions(self):
        self.session_gets += 1
        raise AssertionError("兜底路径禁止裸改会话")


def test_bg_task_proactive_always_fails_only_emits_event_and_images():
    bg_tasks.reset()
    bridge = _AlwaysFailBridge(busy=False)
    with mock.patch.object(bg_tasks, "_emit_images") as emit_images:
        task = bg_tasks.start(
            "demo",
            "演示任务",
            lambda _s: {"text": "后台最终结果", "ok": True, "images": [b"png"]},
            bridge=bridge,
        )
        assert _wait_until(lambda: bg_tasks.get(task["task_id"])["status"] == "done")
        assert _wait_until(lambda: any(ev.get("type") == "event" for ev in bridge.events))
        assert _wait_until(lambda: emit_images.call_count == 1)
    assert bridge.proactive_calls == 1
    assert bridge.session_gets == 0
    assert not any(ev.get("type") == "reply" for ev in bridge.events)
    event = next(ev for ev in bridge.events if ev.get("type") == "event")
    assert event["source"] == "演示任务" and "后台最终结果" in event["text"]


def test_bg_task_proactive_busy_timeout_falls_back_without_touching_conversation():
    bg_tasks.reset()
    bridge = _AlwaysFailBridge(busy=True)
    with (
        mock.patch.object(bg_tasks, "PROACTIVE_RETRY_INTERVAL", 0.01),
        mock.patch.object(bg_tasks, "PROACTIVE_RETRY_TIMEOUT", 0.03),
        mock.patch.object(bg_tasks, "_emit_images"),
    ):
        task = bg_tasks.start("demo", "演示任务", lambda _s: "超时结果", bridge=bridge)
        assert _wait_until(lambda: any(ev.get("type") == "event" for ev in bridge.events), timeout=1.5)
        assert bg_tasks.get(task["task_id"])["status"] == "done"
    assert bridge.proactive_calls >= 2, "忙碌时应按间隔重试直到超时"
    assert bridge.session_gets == 0
    assert not any(ev.get("type") == "reply" for ev in bridge.events)


def test_m7a_daily_with_bridge_runs_in_background_and_sync_stays_compatible():
    bg_tasks.reset()
    module = _load_m7a()
    folder = scratch()
    (folder / "m7a.exe").write_bytes(b"MZ")
    bridge = _Bridge()
    gate = threading.Event()
    calls: list[list[str]] = []

    def fake_run(cmd, *, on_event=None, **_kw):
        calls.append(list(cmd))
        gate.wait(3.0)
        if on_event:
            on_event({"status": "success", "task": "main", "steps": [{"id": "daily", "status": "success"}]})
        class _R:
            timed_out = False
            returncode = 0
            tail: list[str] = []
        return _R()

    class _Ctx:
        def __init__(self, conf, br):
            self.config = dict(conf)
            self.bridge = br

    ctx = _Ctx({"m7a_dir": str(folder), "shot_after_run": False}, bridge)
    with (
        mock.patch.object(game_lock, "LOCK_FILE", folder / "game-auto.lock"),
        mock.patch.object(module, "_status_json", return_value={"first_run_completed": True, "game_path_exists": True}),
        mock.patch.object(module, "_share_shot", return_value=""),
        mock.patch.object(module, "run_json_events", side_effect=fake_run),
        mock.patch("services.game_queue.record_external_run"),
    ):
        with game_lock.turn_scope("bg-m7a"):
            t0 = time.monotonic()
            text = module.m7a_daily("", ctx=ctx)
            elapsed = time.monotonic() - t0
        assert elapsed < 0.8, f"交互场景应后台执行秒回，实际 {elapsed:.2f}s"
        assert "已在后台启动星铁日常" in text and "任务编号 #" in text
        assert len(calls) <= 1, "工具返回时最多只应拉起一次后台进程"
        gate.set()
        assert _wait_until(lambda: len(_actions(bridge, "finished")) == 1)
        assert _wait_until(lambda: len(bridge.proactive_calls) == 1)
        assert "星铁日常跑完了" in bridge.proactive_calls[0][0]
        assert len(calls) == 1
        assert bg_tasks.list_active() == []
        # 无 bridge 的测试/非交互场景仍走同步路径
        sync_ctx = _Ctx({"m7a_dir": str(folder), "shot_after_run": False}, None)
        with game_lock.turn_scope("sync-m7a"):
            sync_text = module.m7a_daily("", ctx=sync_ctx, sync=True)
        assert "星铁日常跑完了" in sync_text
