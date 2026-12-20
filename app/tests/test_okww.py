"""鸣潮（OK-WW）高阶扩展单元测试。"""

from __future__ import annotations

import importlib.util
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from paths import WORKSPACE
from services import game_lock, game_queue

_OKWW_PATH = WORKSPACE / "data" / "extensions" / "okww" / "okww_tools.py"


def _load_okww():
    spec = importlib.util.spec_from_file_location("okww_tools_test", _OKWW_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_fake_okww(root: Path, *, with_cli: bool = True) -> Path:
    working = root / "data" / "apps" / "ok-ww" / "working"
    py_dir = root / "data" / "apps" / "ok-ww" / "python"
    cfg_dir = working / "configs"
    log_dir = working / "logs"
    py_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)
    log_dir.mkdir(parents=True)
    (root / "ok-ww.exe").write_text("", encoding="utf-8")
    (py_dir / "python.exe").write_text("", encoding="utf-8")
    (working / "config.py").write_text('version = "v3.8.21"\n', encoding="utf-8")
    if with_cli:
        ok_dir = working / "ok"
        ok_dir.mkdir(parents=True)
        (ok_dir / "cli.py").write_text("# cli\n", encoding="utf-8")
    (cfg_dir / "DailyTask.json").write_text(
        json.dumps(
            {
                "Which to Farm": "Tacet Suppression",
                "Which Tacet Suppression to Farm": 3,
                "Exit After Task": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (cfg_dir / "Game Hotkey.json").write_text(
        json.dumps({"Echo Key": "q"}, ensure_ascii=False), encoding="utf-8"
    )
    (log_dir / "ok-script.log").write_text("INFO TaskExecutor: DailyTask finished\n", encoding="utf-8")
    return root


def test_okww_status_and_config_query():
    mod = _load_okww()
    with tempfile.TemporaryDirectory() as td:
        root = _make_fake_okww(Path(td), with_cli=True)
        ctx = SimpleNamespace(config={"okww_dir": str(root)})

        st = mod.okww_status(ctx=ctx)
        assert "v3.8.21" in st
        assert "无头 CLI：支持" in st
        assert "Tacet Suppression" in st

        cfg = mod.okww_config(query="Tacet", ctx=ctx)
        assert "DailyTask.Which to Farm" in cfg
        assert "Game Hotkey" not in cfg


def test_okww_set_respects_feature_gate_blocks_sensitive_and_backs_up():
    mod = _load_okww()
    with tempfile.TemporaryDirectory() as td:
        root = _make_fake_okww(Path(td))
        ctx_off = SimpleNamespace(config={"okww_dir": str(root), "feat_config_write": False})
        assert "开关没开" in mod.okww_set("DailyTask.Exit After Task", "false", ctx=ctx_off)

        ctx_on = SimpleNamespace(config={"okww_dir": str(root), "feat_config_write": True})
        assert "拒绝修改敏感键" in mod.okww_set("Game Hotkey.Echo Key", "e", ctx=ctx_on)

        res = mod.okww_set("DailyTask.Exit After Task", "false", ctx=ctx_on)
        assert "改好了" in res
        assert "true → false" in res
        saved = json.loads((root / "data/apps/ok-ww/working/configs/DailyTask.json").read_text("utf-8"))
        assert saved["Exit After Task"] is False
        backups = list((root / "data/apps/ok-ww/working/configs").glob("DailyTask.json.*.bak"))
        assert len(backups) == 1


def test_okww_daily_uses_headless_cli_and_fallback_and_respects_gates():
    mod = _load_okww()
    with tempfile.TemporaryDirectory() as td:
        root = _make_fake_okww(Path(td), with_cli=True)
        ctx = SimpleNamespace(config={"okww_dir": str(root), "feat_daily": True, "feat_extra": False})

        # 未开 feat_extra 时拒绝刷声骸
        blocked = mod.okww_daily(task="echo", ctx=ctx)
        assert "关掉了" in blocked
        assert game_queue._infer_adapter_ok(blocked) is False

        seen_cmds: list[list[str]] = []

        class _FakeProc:
            pid = 99999
            returncode = 0

            def communicate(self, timeout=None):
                return (b"ok\n", b"")

        def _fake_popen(cmd, **_kw):
            seen_cmds.append(list(cmd))
            return _FakeProc()

        with (
            mock.patch.object(game_lock, "LOCK_FILE", root / "game-auto.lock"),
            mock.patch.object(mod, "_is_admin", return_value=True),
            mock.patch.object(mod.subprocess, "Popen", side_effect=_fake_popen),
            mock.patch.object(mod, "_share_shot", return_value=""),
            mock.patch.object(game_queue, "record_external_run"),
            mock.patch.object(game_lock, "claim", return_value=(True, "")),
            mock.patch.object(game_lock, "set_pid"),
            mock.patch.object(game_lock, "release"),
        ):
            with game_lock.turn_scope("okww-1"):
                ok_text = mod.okww_daily(task="daily", ctx=ctx)

        assert "鸣潮日常跑完了" in ok_text
        assert "退出码 0" in ok_text
        assert game_queue._infer_adapter_ok(ok_text) is True
        assert seen_cmds[0][-5:] == ["-m", "ok.cli", "run_task", "DailyTask", "-e"]

        # 去掉 ok/cli.py 后回退 main.py -t 1 -e
        (root / "data/apps/ok-ww/working/ok/cli.py").unlink()
        seen_cmds.clear()
        with (
            mock.patch.object(game_lock, "LOCK_FILE", root / "game-auto.lock"),
            mock.patch.object(mod, "_is_admin", return_value=True),
            mock.patch.object(mod.subprocess, "Popen", side_effect=_fake_popen),
            mock.patch.object(mod, "_share_shot", return_value=""),
            mock.patch.object(game_queue, "record_external_run"),
            mock.patch.object(game_lock, "claim", return_value=(True, "")),
            mock.patch.object(game_lock, "set_pid"),
            mock.patch.object(game_lock, "release"),
        ):
            with game_lock.turn_scope("okww-2"):
                ok_text2 = mod.okww_daily(task="daily", ctx=ctx)
        assert "鸣潮日常跑完了" in ok_text2
        assert seen_cmds[0][-4:] == ["main.py", "-t", "1", "-e"]

        # 非管理员时自动走 UAC 提权路径
        with (
            mock.patch.object(game_lock, "LOCK_FILE", root / "game-auto.lock"),
            mock.patch.object(mod, "_is_admin", return_value=False),
            mock.patch.object(mod, "_run_elevated_windows", return_value=(0, False, "")) as m_elev,
            mock.patch.object(mod, "_share_shot", return_value=""),
            mock.patch.object(game_queue, "record_external_run"),
            mock.patch.object(game_lock, "claim", return_value=(True, "")),
            mock.patch.object(game_lock, "release"),
        ):
            with game_lock.turn_scope("okww-3"):
                ok_elev = mod.okww_daily(task="daily", ctx=ctx)
        assert "鸣潮日常跑完了" in ok_elev
        m_elev.assert_called_once()


def test_okww_stop_clears_lock():
    mod = _load_okww()
    with mock.patch.object(game_lock, "current", return_value={"game": "", "pid": 0}):
        assert "没有正在运行" in mod.okww_stop()


def test_okww_daily_blocks_same_turn_retry_and_allows_new_turn():
    mod = _load_okww()
    with tempfile.TemporaryDirectory() as td:
        root = _make_fake_okww(Path(td), with_cli=True)
        ctx = SimpleNamespace(config={"okww_dir": str(root), "feat_daily": True})
        calls: list[list[str]] = []

        class _FakeProc:
            pid = 99999
            returncode = 0

            def communicate(self, timeout=None):
                return (b"ok\n", b"")

        def _fake_popen(cmd, **_kw):
            calls.append(list(cmd))
            return _FakeProc()

        with (
            mock.patch.object(game_lock, "LOCK_FILE", root / "game-auto.lock"),
            mock.patch.object(mod, "_is_admin", return_value=True),
            mock.patch.object(mod.subprocess, "Popen", side_effect=_fake_popen),
            mock.patch.object(mod, "_share_shot", return_value=""),
            mock.patch.object(game_queue, "record_external_run"),
            mock.patch.object(game_lock, "claim", return_value=(True, "")),
            mock.patch.object(game_lock, "set_pid"),
            mock.patch.object(game_lock, "release"),
        ):
            with game_lock.turn_scope("okww-same"):
                first = mod.okww_daily(task="daily", ctx=ctx)
                second = mod.okww_daily(task="daily", ctx=ctx)
            with game_lock.turn_scope("okww-next"):
                third = mod.okww_daily(task="daily", ctx=ctx)

    assert "鸣潮日常跑完了" in first
    assert "本轮对话已经执行过鸣潮日常" in second
    assert "已阻止重复启动" in second
    assert "鸣潮日常跑完了" in third
    assert len(calls) == 2, "同回合第二次应被拦截，新回合允许再跑"
