"""游戏自动化扩展的公共互斥锁。

为什么要有它：一共就一台模拟器/一个游戏窗口，两个游戏脚本同时发指令会互相抢，
轻则点错位置、重则把游戏点到崩。所以所有「能挂机打游戏」的扩展共用这一个文件：

    data\\config\\game-auto.lock
    {"game": "arknights", "pid": 12345, "tool": "maa_daily", "started": "2026-11-06 17:20:00"}

用法（扩展里就是这么写的）：

    from services.game_lock import claim, set_pid, release, alive

    ok, why = claim("arknights", "maa_daily")
    if not ok:
        return why
    try:
        proc = 启动子进程()
        set_pid("arknights", proc.pid)
        ...
    finally:
        release("arknights")

约定细节见 data\\extensions\\README.md。
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar, Token
from pathlib import Path

from paths import CONFIG_DIR

LOCK_FILE: Path = CONFIG_DIR / "game-auto.lock"

_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_PROCESS_TERMINATE = 0x0001

# —— 同回合 / 短窗口防重入护栏 ——
# 背景：游戏日常返回非 0 时，模型会在同一个回合里连续重试，甚至绕道
# game_queue_run 再拉起一遍。这里在锁模块统一记录「每次真实启动的游戏日常」，
# 同一个对话回合（turn/request ID）内同款游戏只允许真正执行一次。
REENTRY_WINDOW_SECONDS = 300.0
_GAME_LABELS = {
    "starrail": "星铁",
    "arknights": "明日方舟",
    "wuthering_waves": "鸣潮",
}

_turn_id: ContextVar[str] = ContextVar("veyra_game_turn_id", default="")
_runs_lock = threading.RLock()
# {锁文件路径: [执行记录, ...]}，按启动顺序追加，新记录在末尾
_RUNS: dict[str, list[dict]] = {}
# {(锁文件路径, game): 正在执行的记录}
_ACTIVE: dict[tuple[str, str], dict] = {}


def _lock_key() -> str:
    """当前锁文件对应的记录桶；测试里 monkeypatch LOCK_FILE 时天然隔离。"""
    try:
        return str(Path(LOCK_FILE))
    except Exception:  # noqa: BLE001
        return str(LOCK_FILE)


def new_turn_id(prefix: str = "turn") -> str:
    """生成一个回合/请求 ID。"""
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def current_turn_id() -> str:
    """当前对话回合/请求 ID；不在对话回合内时为空串。"""
    return _turn_id.get()


def set_turn_id(turn_id: str | None) -> Token:
    """设置当前对话回合 ID（返回 token，配合 reset_turn_id 还原）。"""
    return _turn_id.set(str(turn_id or "").strip())


def reset_turn_id(token: Token | None) -> None:
    if token is None:
        return
    try:
        _turn_id.reset(token)
    except ValueError:  # 跨上下文 reset，退回空串，别让护栏误伤下一轮
        _turn_id.set("")


def begin_turn(turn_id: str = "", *, prefix: str = "turn") -> Token:
    """开始一个对话回合；turn_id 留空时自动生成。"""
    return set_turn_id(turn_id or new_turn_id(prefix))


def end_turn(token: Token | None) -> None:
    reset_turn_id(token)


@contextmanager
def turn_scope(turn_id: str = "", *, prefix: str = "turn"):
    """with game_lock.turn_scope("t1"): ...；退出时恢复上一层回合。"""
    token = begin_turn(turn_id, prefix=prefix)
    try:
        yield current_turn_id()
    finally:
        end_turn(token)


def game_label(game: str) -> str:
    key = str(game or "").strip()
    return _GAME_LABELS.get(key.lower(), key or "游戏")


def _recent_record_locked(game: str) -> dict | None:
    rows = _RUNS.get(_lock_key()) or []
    for record in reversed(rows):
        if str(record.get("game") or "") == game:
            return record
    return None


def reentry_block(game: str, tool: str = "") -> str:
    """检查同款游戏本回合/短窗口是否已经真实执行过日常。

    返回空串 = 放行；非空 = 要原样返回给模型的拦截文案。
    """
    game = str(game or "").strip()
    if not game:
        return ""
    now = time.time()
    with _runs_lock:
        record = _recent_record_locked(game)
        if record is None:
            return ""
        record = dict(record)
    turn = current_turn_id()
    record_turn = str(record.get("turn_id") or "")
    same_turn = bool(turn and record_turn and turn == record_turn)
    # 没有回合上下文时，用短窗口兜底，防止连续拉起进程；
    # 有明确回合 ID 时只认「同一个回合」，新回合允许正常重跑。
    recent = False
    if not same_turn and not turn:
        anchor = float(record.get("finished_at") or 0.0) or float(
            record.get("started_at") or 0.0
        )
        if anchor and (now - anchor) <= REENTRY_WINDOW_SECONDS:
            recent = True
    if not same_turn and not recent:
        return ""
    elapsed = float(record.get("elapsed_s") or 0.0)
    if elapsed <= 0:
        started = float(record.get("started_at") or 0.0)
        if started:
            end = float(record.get("finished_at") or 0.0) or now
            elapsed = max(0.0, end - started)
    minutes = elapsed / 60.0
    label = game_label(game)
    prefix = "本轮对话已经执行过" if same_turn else "刚刚已经执行过"
    return (
        f"{prefix}{label}日常（用时 {minutes:.1f} 分钟，结果已在上一步返回），"
        "已阻止重复启动；请直接向用户如实汇报上次的执行结果与失败步骤，"
        "不要重试，也不要改用游戏队列启动。"
    )


def recent_runs(limit: int = 20) -> list[dict]:
    """当前锁文件对应的最近执行记录（自检/测试用）。"""
    with _runs_lock:
        rows = list(_RUNS.get(_lock_key()) or [])
    try:
        cap = max(1, int(limit))
    except (TypeError, ValueError):
        cap = 20
    return [dict(item) for item in rows[-cap:]]


def last_run(game: str) -> dict:
    """某款游戏最近一次真实执行记录；没有返回 {}。"""
    game = str(game or "").strip()
    with _runs_lock:
        record = _recent_record_locked(game)
        return dict(record) if record else {}


def reset_runs() -> None:
    """清空执行记录（测试/诊断用）。"""
    with _runs_lock:
        _RUNS.clear()
        _ACTIVE.clear()


def _append_run_record(game: str, tool: str, *, turn_id: str = "") -> dict:
    now = time.time()
    turn = str(turn_id or current_turn_id() or "").strip()
    record = {
        "game": str(game),
        "tool": str(tool or ""),
        "turn_id": turn,
        "request_id": turn,
        "started_at": now,
        "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "elapsed_s": 0.0,
        "exit_code": None,
        "status": "running",
        "summary": "",
        "finished_at": None,
    }
    key = _lock_key()
    with _runs_lock:
        rows = _RUNS.setdefault(key, [])
        rows.append(record)
        if len(rows) > 200:
            del rows[:-200]
        _ACTIVE[(key, str(game))] = record
    return record


def cancel_run(game: str) -> None:
    """进程还没真正启动就失败时撤销本次记录，避免误拦同回合重试。"""
    game = str(game or "").strip()
    if not game:
        return
    key = _lock_key()
    with _runs_lock:
        record = _ACTIVE.pop((key, game), None)
        if record is None:
            return
        rows = _RUNS.get(key) or []
        try:
            rows.remove(record)
        except ValueError:
            pass


def finish_run(
    game: str,
    *,
    exit_code: int | None = None,
    summary: str = "",
    elapsed_s: float | None = None,
    status: str = "",
    tool: str = "",
) -> None:
    """记录一次真实执行的收尾信息（退出码、耗时、摘要、状态）。

    如果 claim 被测试替身绕过（没有正在执行的记录），这里也会补一条完整记录，
    确保同一回合的第二次调用依然会被硬拦截。
    """
    game = str(game or "").strip()
    if not game:
        return
    now = time.time()
    key = _lock_key()
    with _runs_lock:
        record = _ACTIVE.pop((key, game), None)
        if record is None:
            record = _append_run_record(game, tool or "daily")
            # _append_run_record 会写入 _ACTIVE，这里已收尾，立刻移除
            _ACTIVE.pop((key, game), None)
        started = float(record.get("started_at") or now)
        if elapsed_s is None:
            elapsed = max(0.0, now - started)
        else:
            try:
                elapsed = max(0.0, float(elapsed_s))
            except (TypeError, ValueError):
                elapsed = max(0.0, now - started)
        record["elapsed_s"] = round(elapsed, 3)
        record["finished_at"] = now
        record["exit_code"] = exit_code
        record["summary"] = str(summary or "")[:600]
        if status:
            record["status"] = str(status)
        elif exit_code == 0:
            record["status"] = "success"
        else:
            record["status"] = "failed"
        if tool:
            record["tool"] = str(tool)
        record["finished"] = time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(now)
        )


def path() -> Path:
    """锁文件路径（自检/排查用）。"""
    return LOCK_FILE


def current() -> dict:
    """现在锁里写着什么；没有或坏了返回 {}。"""
    try:
        data = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _kernel32():
    import ctypes

    return ctypes.windll.kernel32


def alive(pid: int) -> bool:
    """进程还在不在。不用 tasklist —— 低完整性会话里它不可用。"""
    if pid <= 0:
        return False
    if not hasattr(os, "name") or os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes

    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, int(pid)
    )
    if not handle:
        return False
    try:
        code = ctypes.c_ulong(0)
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return code.value == _STILL_ACTIVE
        return True
    finally:
        kernel32.CloseHandle(handle)


def is_placeholder_pid(pid: int) -> bool:
    """锁里的 pid 是否还是 claim() 写入的宿主占位 pid（不是真实游戏子进程）。"""
    try:
        return int(pid) == os.getpid()
    except (TypeError, ValueError):
        return False


def kill(pid: int) -> bool:
    """只结束这一个真实子进程（不依赖 taskkill）。

    硬保护：`claim()` 在子进程拉起前会把宿主 `os.getpid()` 写入锁文件占位；
    任何路径都绝不能把宿主自身当子进程杀掉。
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0 or pid == os.getpid():
        return False
    if not hasattr(os, "name") or os.name != "nt":
        try:
            os.kill(pid, 9)
            return True
        except OSError:
            return False
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(_PROCESS_TERMINATE, False, int(pid))
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def claim(game: str, tool: str) -> tuple[bool, str]:
    """抢锁。返回 (能不能跑, 不能跑的原因)。

    先写宿主自己的 pid 占位（不是 0、也不是真实子进程）——这样即便抢完就崩，
    别人也不会立刻以为锁是空的；正式拉起子进程后由 set_pid() 覆盖成真实 pid。
    占位阶段 pid == os.getpid()，kill() 硬保护与 stop 工具都会识别并拒绝误杀宿主。
    同一回合/短窗口内同款游戏已经真实执行过日常时，直接返回防重入拦截文案。
    """
    info = current()
    pid = int(info.get("pid") or 0)
    if pid and alive(pid):
        other = str(info.get("game") or "?")
        who = info.get("tool") or tool
        if other == game:
            return False, f"上一轮还在跑（pid={pid}，{who}），等它跑完或者先把它停掉。"
        return False, (
            f"「{other}」正在跑（pid={pid}，{who}）。"
            "两个游戏脚本同时驱动模拟器会互相抢输入，先等它结束。"
        )
    blocked = reentry_block(game, tool)
    if blocked:
        return False, blocked
    turn = current_turn_id()
    payload = {
        "game": str(game),
        "pid": os.getpid(),
        "tool": str(tool),
        "turn_id": turn,
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOCK_FILE.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:
        return False, f"写不了游戏锁（{exc}）——为了不跟别的脚本抢，这次不跑。"
    _append_run_record(game, tool, turn_id=turn)
    return True, ""


def set_pid(game: str, pid: int) -> None:
    """把 claim() 的宿主占位 pid 换成真正的子进程 pid。"""
    info = current()
    if info.get("game") and str(info.get("game")) != str(game):
        return  # 锁已经不是我们的了，别覆盖
    info.update({"game": str(game), "pid": int(pid)})
    try:
        LOCK_FILE.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    with _runs_lock:
        record = _ACTIVE.get((_lock_key(), str(game)))
        if record is not None:
            record["pid"] = int(pid)


def release(game: str) -> None:
    """放开自己的锁；不是自己的绝不删。"""
    info = current()
    if str(info.get("game")) != str(game):
        return
    # 还在执行的记录：即使工具异常退出/被停止，也算真的跑过了，补记收尾。
    key = _lock_key()
    with _runs_lock:
        record = _ACTIVE.pop((key, str(game)), None)
        if record is not None:
            now = time.time()
            started = float(record.get("started_at") or now)
            if record.get("elapsed_s") in (None, 0, 0.0):
                record["elapsed_s"] = round(max(0.0, now - started), 3)
            if record.get("finished_at") is None:
                record["finished_at"] = now
            if record.get("exit_code") is None:
                record["exit_code"] = -1
            if str(record.get("status") or "") in ("", "running"):
                record["status"] = "released"
            record["finished"] = time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(now)
            )
    try:
        LOCK_FILE.unlink()
    except OSError:
        pass


def describe(game: str) -> str:
    """给 status 用的一句话。"""
    info = current()
    pid = int(info.get("pid") or 0)
    if not pid or not alive(pid):
        return "正在跑：没有"
    other = str(info.get("game") or "?")
    if other != str(game):
        return f"正在跑：是（{other}，pid={pid}）"
    return f"正在跑：是（pid={pid}）"
