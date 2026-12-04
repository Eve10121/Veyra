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
