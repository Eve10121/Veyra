"""`services/child_events.py` 的行为：排空、完成判据、超时、stderr 不死锁。

这些坑 2026-11-21 在 maa 扩展里踩过（「跑完了」被读成「跑了一半」），
抽成共享件后用真子进程把行为钉住 —— 不靠读代码相信。
"""

from __future__ import annotations

import sys
import time

from services.child_events import run_json_events

PY = sys.executable


def _script(body: str) -> list[str]:
    return [PY, "-u", "-c", body]


def test_parses_json_lines_in_order():
    code = (
        "import json,sys\n"
        "for i in range(1, 4):\n"
        "    print(json.dumps({'t': 'cb', 'code': i}))\n"
    )
    result = run_json_events(_script(code), timeout=20)
    assert result.timed_out is False
    assert result.returncode == 0
    assert [ev["code"] for ev in result.events] == [1, 2, 3]


def test_last_lines_survive_immediate_exit():
    """进程打完最后一行立刻退出 —— 那几行不能再丢（「跑了一半」的根因）。"""
    code = (
        "import json,os,sys\n"
        "for i in range(200):\n"
        "    print(json.dumps({'n': i}), flush=True)\n"
        "os._exit(0)\n"  # 不给缓冲和清理任何机会
    )
    result = run_json_events(_script(code), timeout=20)
    assert len(result.events) == 200, f"只收到 {len(result.events)} 条，最后几行被丢了"
    assert result.events[-1]["n"] == 199


def test_completion_signal_written_just_before_exit_is_seen():
    """模拟 MAA：完成消息是最后一条，紧接着进程就退。"""
    code = (
        "import json,time\n"
        "print(json.dumps({'t': 'cb', 'data': {'what': 'FightTimes'}}), flush=True)\n"
        "time.sleep(0.05)\n"
        "print(json.dumps({'t': 'cb', 'code': 3, 'data': {'finished_tasks': [1]}}), flush=True)\n"
    )
    seen = {"all": False}

    def on_event(ev):
        data = ev.get("data") or {}
        if ev.get("code") == 3 or "finished_tasks" in data:
            seen["all"] = True

    result = run_json_events(_script(code), timeout=20, on_event=on_event)
    assert seen["all"] is True, "最后那条「全部完成」没读到"
    assert result.events[-1]["code"] == 3


def test_non_json_lines_are_skipped_but_kept_in_tail():
    code = (
        "import json\n"
        "print('这是一句人话，不是 JSON')\n"
        "print(json.dumps({'ok': True}))\n"
        "print('又一句人话')\n"
    )
    result = run_json_events(_script(code), timeout=20)
    assert [ev.get("ok") for ev in result.events] == [True]
    assert any("人话" in line for line in result.tail), "非 JSON 行要留在 tail 里排错"


def test_timeout_kills_and_returns_promptly():
    code = "import time\ntime.sleep(30)\n"
    started = time.time()
    result = run_json_events(_script(code), timeout=0.5)
    elapsed = time.time() - started
    assert result.timed_out is True
    assert elapsed < 10, f"超时后拖了 {elapsed:.1f} 秒才返回"
    assert result.returncode is not None


def test_stop_when_stops_early():
    code = (
        "import json,time\n"
        "for i in range(1, 30):\n"
        "    print(json.dumps({'n': i}), flush=True)\n"
        "    time.sleep(0.05)\n"
    )
    started = time.time()
    result = run_json_events(
        _script(code),
        timeout=30,
        stop_when=lambda ev: ev.get("n") == 2,
    )
    elapsed = time.time() - started
    assert result.stopped_early is True
    assert result.events[1]["n"] == 2
    assert elapsed < 10, "stop_when 命中后不该等子进程自然结束"


def test_big_stderr_does_not_deadlock():
    """旧写法把 stderr 接成 PIPE 却没人读 —— 写满 64KB 就会卡死。"""
    code = (
        "import json,sys\n"
        "for i in range(4000):\n"
        "    sys.stderr.write('e' * 100 + '\\n')\n"
        "sys.stderr.flush()\n"
        "print(json.dumps({'ok': True}), flush=True)\n"
    )
    started = time.time()
    result = run_json_events(_script(code), timeout=30)
    elapsed = time.time() - started
    assert result.timed_out is False, "stderr 没被读，子进程卡住了"
    assert elapsed < 20
    assert [ev.get("ok") for ev in result.events] == [True]
    assert result.stderr, "stderr 应该被收下来"


def test_callback_exception_does_not_abort_the_run():
    code = (
        "import json\n"
        "for i in range(3):\n"
        "    print(json.dumps({'n': i}), flush=True)\n"
    )

    def boom(_ev):
        raise RuntimeError("故意炸")

    result = run_json_events(_script(code), timeout=20, on_event=boom)
    assert len(result.events) == 3, "回调炸了不该吞掉后面的事件"
    assert len(result.callback_errors) == 3
    assert "故意炸" in result.callback_errors[0]


def test_missing_executable_is_reported_not_raised():
    result = run_json_events(["这个可执行文件不存在.exe"], timeout=5)
    assert result.returncode is None
    assert result.callback_errors, "起不来子进程要给出原因"


def test_on_start_hands_over_the_pid():
    """游戏脚本要在这一刻 game_lock.set_pid()，否则跑一半停不掉。"""
    seen: dict[str, int] = {}
    result = run_json_events(
        _script("import time\ntime.sleep(1)\n"),
        timeout=20,
        on_start=lambda pid: seen.setdefault("pid", pid),
    )
    assert seen["pid"] > 0
    assert result.pid == seen["pid"]
