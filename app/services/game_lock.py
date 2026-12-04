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
import time
from pathlib import Path

from paths import CONFIG_DIR

LOCK_FILE: Path = CONFIG_DIR / "game-auto.lock"

_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_PROCESS_TERMINATE = 0x0001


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


def kill(pid: int) -> bool:
    """只结束这一个进程（不依赖 taskkill）。"""
    if pid <= 0:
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

    先写自己的 pid 占位（不是 0）——这样即便抢完就崩，别人也不会立刻以为锁是空的。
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
    payload = {
        "game": str(game),
        "pid": os.getpid(),
        "tool": str(tool),
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOCK_FILE.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:
        return False, f"写不了游戏锁（{exc}）——为了不跟别的脚本抢，这次不跑。"
    return True, ""


def set_pid(game: str, pid: int) -> None:
    """把占位 pid 换成真正的子进程 pid。"""
    info = current()
    if info.get("game") and str(info.get("game")) != str(game):
        return  # 锁已经不是我们的了，别覆盖
    info.update({"game": str(game), "pid": int(pid)})
    try:
        LOCK_FILE.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def release(game: str) -> None:
    """放开自己的锁；不是自己的绝不删。"""
    info = current()
    if str(info.get("game")) != str(game):
        return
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
