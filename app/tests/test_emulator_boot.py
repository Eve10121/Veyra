"""「要不要开模拟器」按扩展声明走，不是全局条件。

2026-11-16 用户明确要求：以后加的游戏脚本不一定用 MuMu，PC 端游戏就不该启动模拟器。
所以 manifest 里写 `"emulator": "mumu"` 的扩展才会在跑之前开机；没写的永远不碰。
"""

from __future__ import annotations

from services import emulator_boot


def test_only_maa_declares_an_emulator():
    assert emulator_boot.manifest_emulator("maa") == "mumu"


def test_pc_only_extension_never_declares_one():
    # notes 是普通工具扩展，不是游戏脚本，更不该碰模拟器
    assert emulator_boot.manifest_emulator("notes") == ""


def test_unknown_extension_is_treated_as_no_emulator():
    assert emulator_boot.manifest_emulator("does-not-exist") == ""


def test_ensure_is_a_noop_without_declaration():
    # 没声明的扩展：连 adb 都不会去碰，直接返回空串
    assert emulator_boot.ensure("notes", "adb.exe", "127.0.0.1:1") == ""
    assert emulator_boot.ensure("does-not-exist", "adb.exe", "127.0.0.1:1") == ""


def test_ensure_does_not_fail_without_deepseek_api_key():
    import os
    import tempfile
    from pathlib import Path
    from unittest import mock

    with tempfile.TemporaryDirectory() as td:
        fake_workspace = Path(td)
        (fake_workspace / "app").mkdir(parents=True)
        # 情况 1：app/.env 不存在；情况 2：EMULATOR_TOOL=0 显式关闭模拟器工具
        clean_env = {k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"}
        with (
            mock.patch.object(emulator_boot, "WORKSPACE", fake_workspace),
            mock.patch.object(emulator_boot, "adb_online", return_value=False),
            mock.patch.object(emulator_boot, "DEFAULT_MUMU_MANAGERS", ()),
            mock.patch.dict(os.environ, clean_env, clear=True),
        ):
            res1 = emulator_boot.ensure("maa", "adb.exe", "127.0.0.1:16384", timeout=1.0)
            assert "DEEPSEEK_API_KEY" not in res1

            (fake_workspace / "app" / ".env").write_text("EMULATOR_TOOL=0\n", encoding="utf-8")
            res2 = emulator_boot.ensure("maa", "adb.exe", "127.0.0.1:16384", timeout=1.0)
            assert res2 == ""


def test_ensure_boots_even_when_android_enabled_is_false():
    """ANDROID_ENABLED=0 是 VLM 代理开关，不该阻断 MAA 自动拉起模拟器。"""
    import os
    import tempfile
    from pathlib import Path
    from unittest import mock

    with tempfile.TemporaryDirectory() as td:
        fake_workspace = Path(td)
        (fake_workspace / "app").mkdir(parents=True)
        (fake_workspace / "app" / ".env").write_text(
            "ANDROID_ENABLED=0\nEMULATOR_TOOL=1\n", encoding="utf-8"
        )
        mumu_dir = fake_workspace / "MuMuPlayer-12.0" / "shell"
        mumu_dir.mkdir(parents=True)
        adb = mumu_dir / "adb.exe"
        mgr = mumu_dir / "MuMuManager.exe"
        gui = mumu_dir / "MuMuPlayer.exe"
        adb.write_bytes(b"")
        mgr.write_bytes(b"")
        gui.write_bytes(b"")

        captured = {}

        class FakeController:
            def __init__(self, settings):
                captured["settings"] = settings

            async def power_on(self, timeout):
                captured["called"] = True
                return "开机完成，已经连上 adb"

        online_calls = {"n": 0}

        def fake_online(adb_path, address):
            online_calls["n"] += 1
            return online_calls["n"] >= 2

        clean_env = {k: v for k, v in os.environ.items() if k not in ("DEEPSEEK_API_KEY", "MUMU_MANAGER", "MUMU_EXE")}
        with (
            mock.patch.object(emulator_boot, "WORKSPACE", fake_workspace),
            mock.patch.object(emulator_boot, "adb_online", side_effect=fake_online),
            mock.patch.object(emulator_boot, "DEFAULT_MUMU_MANAGERS", ()),
            mock.patch("agent_core.android.emulator.EmulatorController", FakeController),
            mock.patch.dict(os.environ, clean_env, clear=True),
        ):
            res = emulator_boot.ensure("maa", str(adb), "127.0.0.1:16384", timeout=5.0)

        assert res == ""
        assert captured.get("called") is True
        assert captured["settings"].android_enabled is False
        assert captured["settings"].mumu_manager == str(mgr)
        assert captured["settings"].mumu_exe == str(gui)


def test_discover_mumu_manager_from_adb_path_variants():
    """支持 shell 同目录、parents[1]/nx_main、parents[2]/nx_main 三种结构推导。"""
    import tempfile
    from pathlib import Path
    from unittest import mock

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        with mock.patch.object(emulator_boot, "DEFAULT_MUMU_MANAGERS", ()):
            # 1) parents[1] / nx_main
            base1 = root / "case1" / "MuMu Player 12"
            (base1 / "shell").mkdir(parents=True)
            (base1 / "nx_main").mkdir(parents=True)
            adb1 = base1 / "shell" / "adb.exe"
            mgr1 = base1 / "nx_main" / "MuMuManager.exe"
            gui1 = base1 / "nx_main" / "MuMuNxMain.exe"
            adb1.write_bytes(b"")
            mgr1.write_bytes(b"")
            gui1.write_bytes(b"")
            assert emulator_boot.discover_mumu_manager(str(adb1)) == (str(mgr1), str(gui1))

            # 2) parents[2] / nx_main
            base2 = root / "case2" / "MuMu Player 12"
            (base2 / "nx_device" / "shell").mkdir(parents=True)
            (base2 / "nx_main").mkdir(parents=True)
            adb2 = base2 / "nx_device" / "shell" / "adb.exe"
            mgr2 = base2 / "nx_main" / "MuMuManager.exe"
            adb2.write_bytes(b"")
            mgr2.write_bytes(b"")
            assert emulator_boot.discover_mumu_manager(str(adb2)) == (str(mgr2), "")


def test_ensure_silently_yields_when_mumu_not_installed_and_accepts_emulator_override():
    """直接传 emulator='mumu'：没装 MuMu 时静默放行；装了 MuMu 时自动补齐同目录 adb.exe 并开机。"""
    import os
    import tempfile
    from pathlib import Path
    from unittest import mock

    with tempfile.TemporaryDirectory() as td:
        fake_workspace = Path(td)
        (fake_workspace / "app").mkdir(parents=True)
        (fake_workspace / "app" / ".env").write_text("EMULATOR_TOOL=1\n", encoding="utf-8")
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("DEEPSEEK_API_KEY", "MUMU_MANAGER", "MUMU_EXE", "ADB_PATH", "ANDROID_SERIAL")
        }

        # 1) 本机没装 MuMu：静默返回空串放行，不触发 EmulatorController
        with (
            mock.patch.object(emulator_boot, "WORKSPACE", fake_workspace),
            mock.patch.object(emulator_boot, "DEFAULT_MUMU_MANAGERS", ()),
            mock.patch("agent_core.android.emulator.EmulatorController") as mock_ctrl,
            mock.patch.dict(os.environ, clean_env, clear=True),
        ):
            assert emulator_boot.ensure("m9a", emulator="mumu", timeout=1.0) == ""
            mock_ctrl.assert_not_called()

        # 2) 本机装了 MuMu 但未传 adb_path/address：自动从 MuMuManager 同目录找 adb.exe 并用 127.0.0.1:16384
        mumu_dir = fake_workspace / "MuMu" / "shell"
        mumu_dir.mkdir(parents=True)
        mgr = mumu_dir / "MuMuManager.exe"
        adb = mumu_dir / "adb.exe"
        mgr.write_bytes(b"")
        adb.write_bytes(b"")

        captured = {}

        class FakeController:
            def __init__(self, settings):
                captured["settings"] = settings

            async def power_on(self, timeout):
                captured["called"] = True
                return "开机完成，已经连上 adb"

        online_calls = {"n": 0}

        def fake_online(adb_path, address):
            online_calls["n"] += 1
            captured["last_adb"] = adb_path
            captured["last_addr"] = address
            return online_calls["n"] >= 2

        with (
            mock.patch.object(emulator_boot, "WORKSPACE", fake_workspace),
            mock.patch.object(emulator_boot, "DEFAULT_MUMU_MANAGERS", (mgr,)),
            mock.patch.object(emulator_boot, "adb_online", side_effect=fake_online),
            mock.patch("agent_core.android.emulator.EmulatorController", FakeController),
            mock.patch.dict(os.environ, clean_env, clear=True),
        ):
            assert emulator_boot.ensure("m9a", emulator="mumu", timeout=2.0) == ""

        assert captured.get("called") is True
        assert captured["settings"].mumu_manager == str(mgr)
        assert captured["settings"].adb_path == str(adb)
        assert captured["settings"].android_serial == "127.0.0.1:16384"
        assert captured["last_adb"] == str(adb)
        assert captured["last_addr"] == "127.0.0.1:16384"


def test_shutdown_calls_power_off_and_ignores_non_emulator():
    import os
    import tempfile
    from pathlib import Path
    from unittest import mock

    assert emulator_boot.shutdown("notes") == (False, "")

    with tempfile.TemporaryDirectory() as td:
        fake_workspace = Path(td)
        (fake_workspace / "app").mkdir(parents=True)
        (fake_workspace / "app" / ".env").write_text("EMULATOR_TOOL=1\n", encoding="utf-8")
        mumu_dir = fake_workspace / "MuMu" / "shell"
        mumu_dir.mkdir(parents=True)
        mgr = mumu_dir / "MuMuManager.exe"
        mgr.write_bytes(b"")

        called = {"off": False}

        class FakeController:
            def __init__(self, settings):
                called["manager"] = settings.mumu_manager

            async def power_off(self):
                called["off"] = True
                return "已经把模拟器关了"

        clean_env = {k: v for k, v in os.environ.items() if k not in ("MUMU_MANAGER", "MUMU_EXE")}
        with (
            mock.patch.object(emulator_boot, "WORKSPACE", fake_workspace),
            mock.patch.object(emulator_boot, "DEFAULT_MUMU_MANAGERS", (mgr,)),
            mock.patch("agent_core.android.emulator.EmulatorController", FakeController),
            mock.patch.object(emulator_boot, "_close_mumu_gui", return_value=["MuMuNxMain.exe"]) as m_gui,
            mock.patch.dict(os.environ, clean_env, clear=True),
        ):
            ok, msg = emulator_boot.shutdown("m9a", emulator="mumu", timeout=2.0)

        assert ok is True
        assert "关了" in msg
        assert "MuMuNxMain.exe" in msg
        assert called["off"] is True
        assert called["manager"] == str(mgr)
        m_gui.assert_called_once()


def test_capture_adb_screenshot_returns_png_bytes():
    from types import SimpleNamespace
    from unittest import mock

    fake_png = b"\x89PNG\r\n\x1a\nadb-frame"
    seen: list[list[str]] = []

    def fake_run(cmd, **_kw):
        seen.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout=fake_png)

    with mock.patch.object(emulator_boot.subprocess, "run", side_effect=fake_run):
        got = emulator_boot.capture_adb_screenshot(
            "maa", adb_path=r"E:\MuMu\adb.exe", address="127.0.0.1:16384", emulator="mumu"
        )

    assert got == fake_png
    assert seen == [[r"E:\MuMu\adb.exe", "-s", "127.0.0.1:16384", "exec-out", "screencap", "-p"]]
    assert emulator_boot.capture_adb_screenshot("m7a", emulator="") == b""
