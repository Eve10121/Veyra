"""游戏锁自杀防护：claim() 占位 pid 绝不能杀掉宿主 Veyra 进程。"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from unittest import mock

from services import game_lock
from tests.test_persistence import scratch

ROOT = Path(__file__).resolve().parents[2]


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_kill_refuses_host_pid_and_never_calls_terminate():
    fake_kernel32 = mock.MagicMock()
    with (
        mock.patch.object(game_lock, "_kernel32", return_value=fake_kernel32),
        mock.patch.object(game_lock.os, "kill") as os_kill,
    ):
        assert game_lock.kill(os.getpid()) is False
    fake_kernel32.OpenProcess.assert_not_called()
    fake_kernel32.TerminateProcess.assert_not_called()
    os_kill.assert_not_called()
    assert game_lock.is_placeholder_pid(os.getpid()) is True
    assert game_lock.is_placeholder_pid(0) is False


def test_maa_stop_placeholder_pid_does_not_kill_host():
    mod = _load(ROOT / "data" / "extensions" / "maa" / "maa_tools.py", "maa_lock_test")
    folder = scratch()
    lock_file = folder / "game-auto.lock"
    lock_file.write_text(
        json.dumps({"game": "arknights", "pid": os.getpid(), "tool": "maa_daily"}),
        encoding="utf-8",
    )
    with (
        mock.patch.object(game_lock, "LOCK_FILE", lock_file),
        mock.patch.object(mod, "kill") as kill_fn,
        mock.patch.object(mod, "release") as release_fn,
        mock.patch.object(mod, "alive") as alive_fn,
    ):
        text = mod.maa_stop()
    assert "任务尚在准备阶段，已标记停止（未拉起游戏子进程）。" == text
    kill_fn.assert_not_called()
    release_fn.assert_not_called()
    alive_fn.assert_not_called()


def test_okww_stop_placeholder_pid_does_not_kill_host():
    mod = _load(ROOT / "data" / "extensions" / "okww" / "okww_tools.py", "okww_lock_test")
    folder = scratch()
    lock_file = folder / "game-auto.lock"
    lock_file.write_text(
        json.dumps({"game": "wuthering_waves", "pid": os.getpid(), "tool": "okww_daily"}),
        encoding="utf-8",
    )
    with (
        mock.patch.object(game_lock, "LOCK_FILE", lock_file),
        mock.patch.object(game_lock, "kill") as kill_fn,
        mock.patch.object(game_lock, "release") as release_fn,
        mock.patch.object(game_lock, "alive") as alive_fn,
    ):
        text = mod.okww_stop()
    assert "任务尚在准备阶段，已标记停止（未拉起游戏子进程）。" == text
    kill_fn.assert_not_called()
    release_fn.assert_not_called()
    alive_fn.assert_not_called()
