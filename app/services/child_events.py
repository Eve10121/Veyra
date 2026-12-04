"""跑子进程 + 逐行读 JSON 事件（游戏脚本这类扩展共用）。

2026-11-21 从 `data/extensions/maa/maa_tools.py` 里抽出来的。当初那两个坑
**都不是 MAA 特有的**，第二个游戏脚本自己重写一遍必然再踩一次：

1. **进程退出时管道里还压着最后几行**。老代码 `poll() is not None` 就 `break`，
   于是把"跑完了"读成"跑了一半"。实测：MAA 核心 15:01:12.703 已经写了
   AllTasksCompleted，循环在 12.7~13.7 之间就退出了 —— 差的那零点几秒就是全部问题。
   这里的做法：主循环退出后**再排空一次**（`drain_seconds`），并给读线程时间。
2. **"完成"不能看日志文本**。要按子进程约定的**协议字段**判
   （如 MAA 的 msg code 3 / `finished_tasks`），别去匹配字符串。

用法：

    from services.child_events import run_json_events

    done = {"all": False}

    def on_event(ev):
        if ev.get("code") == 3 or "finished_tasks" in (ev.get("data") or {}):
            done["all"] = True

    result = run_json_events(cmd, timeout=40 * 60, on_event=on_event)
    if result.timed_out:
        ...            # 超时，已按 kill 处理
    ok = done["all"]   # 只有这个才算"整个任务跑完了"

约定：子进程每行输出一个 JSON 对象；非 JSON 行忽略（但留在 `tail` 里排错）。
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class RunResult:
    """一次子进程运行的结果。"""

    timed_out: bool = False
    # stop_when 命中而提前收手（注意：可能同时 kill 了子进程）
    stopped_early: bool = False
    returncode: int | None = None
    # 子进程 pid（起不来时是 0）。配合 game_lock.set_pid() 用，见 on_start。
    pid: int = 0
    # 解析成功的事件（按到达顺序；排空阶段的事件也在这里）
    events: list[dict] = field(default_factory=list)
    # 最后若干条原始输出行，排错用（含非 JSON 行）
    tail: list[str] = field(default_factory=list)
    # 子进程 stderr 的最后若干行
    stderr: list[str] = field(default_factory=list)
    # on_event 里抛的异常（不让一条脏事件终止整轮，但要能看见）
    callback_errors: list[str] = field(default_factory=list)


def _pump_stdout(stream, out: "queue.Queue[str]") -> None:
    try:
        for line in stream:
            out.put(line)
    except Exception:  # noqa: BLE001 - 管道断了不该炸线程
        pass
    finally:
        out.put("")  # 哨兵：读到它就是 EOF


def _pump_stderr(stream, sink: deque) -> None:
    try:
        for line in stream:
            sink.append(line.rstrip())
    except Exception:  # noqa: BLE001
        pass


def _kill(proc) -> None:
    try:
        proc.kill()
    except Exception:  # noqa: BLE001 - 已经退了
        pass


def _parse(line: str) -> dict | None:
    text = (line or "").strip()
    if not text:
        return None
    try:
        ev = json.loads(text)
    except ValueError:
        return None
    return ev if isinstance(ev, dict) else None


def run_json_events(
    cmd: Sequence[str],
    *,
    timeout: float,
    on_event: Callable[[dict], Any] | None = None,
    stop_when: Callable[[dict], bool] | None = None,
    on_start: Callable[[int], Any] | None = None,
    drain_seconds: float = 2.0,
    kill_on_stop: bool = True,
    tail_lines: int = 40,
    stderr_lines: int = 20,
    cwd: str | None = None,
    env: dict | None = None,
) -> RunResult:
    """跑 `cmd`，逐行解析 JSON 事件，直到进程退出/超时/`stop_when` 命中。

    - `on_event`：每条事件回调；异常会被记进 `callback_errors` 而不中断整轮。
    - `stop_when`：返回 True 表示该收手了（默认顺手 kill 子进程）。
    - `on_start`：进程起来后**立刻**拿到 pid —— 游戏脚本要在这里
      `game_lock.set_pid(...)`，否则跑一半想停的时候锁里还是占位 pid。
    - `drain_seconds`：**进程退出后还要继续收多久**。这条别调成 0，
      否则又会把最后那几行（往往是"跑完了"）丢掉。
    """
    result = RunResult()
    tail: deque[str] = deque(maxlen=max(1, int(tail_lines)))
    errs: deque[str] = deque(maxlen=max(1, int(stderr_lines)))

    child_env = dict(os.environ)
    child_env.setdefault("PYTHONIOENCODING", "utf-8")
    if env:
        child_env.update({str(k): str(v) for k, v in env.items()})

    try:
        proc = subprocess.Popen(
            list(cmd),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=cwd,
            env=child_env,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:  # noqa: BLE001 - 起不来就把原因交给调用方
        result.callback_errors.append(f"起不了子进程：{exc}")
        return result

    result.pid = int(proc.pid or 0)
    if on_start is not None:
        try:
            on_start(result.pid)
        except Exception as exc:  # noqa: BLE001 - 拿不到 pid 也别耽误跑
            result.callback_errors.append(f"on_start: {type(exc).__name__}: {exc}")

    out: "queue.Queue[str]" = queue.Queue()
    pump = threading.Thread(target=_pump_stdout, args=(proc.stdout, out), daemon=True)
    pump.start()
    threading.Thread(target=_pump_stderr, args=(proc.stderr, errs), daemon=True).start()

    def _handle(line: str) -> None:
        tail.append(line.rstrip())
        ev = _parse(line)
        if ev is None:
            return
        result.events.append(ev)
        if on_event is not None:
            try:
                on_event(ev)
            except Exception as exc:  # noqa: BLE001 - 别让回调炸掉整轮
                result.callback_errors.append(f"{type(exc).__name__}: {exc}")

    # —— 主循环：读到 EOF / 进程退出 / 超时 ——
    deadline = time.time() + max(0.1, float(timeout))
    while True:
        left = deadline - time.time()
        if left <= 0:
            result.timed_out = True
            break
        try:
            line = out.get(timeout=min(left, 2.0))
        except queue.Empty:
            if proc.poll() is not None:
                break
            continue
        if not line:  # EOF 哨兵
            break
        _handle(line)
        if stop_when is not None:
            try:
                hit = bool(stop_when(result.events[-1]))
            except Exception:  # noqa: BLE001
                hit = False
            if hit:
                result.stopped_early = True
                if kill_on_stop:
                    _kill(proc)
                break

    if result.timed_out:
        _kill(proc)

    # —— 排空：进程刚退出时管道里还可能有没读到的行（就是 2026-11-21 那个坑）——
    drain_deadline = time.time() + max(0.0, float(drain_seconds))
    while time.time() < drain_deadline:
        try:
            line = out.get(timeout=0.2)
        except queue.Empty:
            if not pump.is_alive():
                break
            continue
        if not line:
            break
        _handle(line)

    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        _kill(proc)
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass

    result.returncode = proc.returncode
    result.tail = list(tail)
    result.stderr = list(errs)
    return result
