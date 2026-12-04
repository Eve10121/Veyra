"""调 adb / MuMuManager 时不能弹控制台黑框。

2026-11-16 用户反馈：跑日常时 `nx_main\\adb.exe` 的命令行窗口一直闪。
原因是 pythonw 里 spawn 控制台程序默认会新建一个窗口，而开机流程每 3 秒轮询一次
`adb devices`、每 15 秒 `adb connect` 一次 —— 屏幕上就是一片闪烁。
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import unittest

from agent_core.android.adb import default_runner as adb_runner
from agent_core.android.emulator import default_runner as emulator_runner

WANT = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class _FakeProcess:
    returncode = 0

    async def communicate(self):
        return b"", b""

    def kill(self):  # pragma: no cover - 超时才用
        pass

    async def wait(self):  # pragma: no cover
        return 0


async def _capture(runner) -> dict:
    captured: dict = {}
    real = asyncio.create_subprocess_exec

    async def fake(*args, **kwargs):
        captured.update(kwargs)
        return _FakeProcess()

    asyncio.create_subprocess_exec = fake
    try:
        await runner(["whatever.exe", "arg"], 5.0)
    finally:
        asyncio.create_subprocess_exec = real
    return captured


@unittest.skipUnless(sys.platform == "win32", "Windows only")
async def test_adb_runner_hides_console_window():
    kwargs = await _capture(adb_runner)
    assert kwargs.get("creationflags") == WANT


@unittest.skipUnless(sys.platform == "win32", "Windows only")
async def test_emulator_runner_hides_console_window():
    kwargs = await _capture(emulator_runner)
    assert kwargs.get("creationflags") == WANT
