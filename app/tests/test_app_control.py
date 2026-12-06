"""`app_control`（按中文名关程序）的约定。

只测"名字认不认对"和"该拒绝的拒没拒" —— **不真关任何东西**。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from tests.support import temp_dir

MODULE = Path(__file__).resolve().parents[2] / "data" / "extensions" / "app_control" / "app_control.py"


def _load():
    spec = importlib.util.spec_from_file_location("app_control_under_test", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Ctx:
    def __init__(self, config: dict | None = None) -> None:
        self.config = dict(config or {})
        self.bridge = None


# —— 名字 → 目标 ——


def test_starrail_aliases():
    module = _load()
    for word in ("星穹铁道", "星铁", "崩铁", "星穹", "崩坏：星穹铁道", "HSR"):
        item, err = module.resolve(f"把{word}关了")
        assert not err, f"{word} 应该认得出来：{err}"
        assert item["processes"] == ["StarRail.exe"], f"{word} 应该对到 StarRail.exe"


def test_arknights_maps_to_emulator_not_a_process():
    """《明日方舟》跑在模拟器里 —— 它没有独立进程，必须映射成关 MuMu 实例。"""
    module = _load()
    for word in ("明日方舟", "方舟", "arknights", "模拟器", "MuMu"):
        item, err = module.resolve(f"关掉{word}")
        assert not err, err
        assert item.get("action") == "mumu_shutdown", f"{word} 应该走模拟器关闭"


def test_m7a_and_maa_are_separate_targets():
    module = _load()
    item, _ = module.resolve("三月七")
    assert "March7th" in " ".join(item["processes"])
    item, _ = module.resolve("MAA")
    assert "MAA.exe" in item["processes"]


def test_process_name_also_works():
    module = _load()
    item, err = module.resolve("StarRail.exe")
    assert not err and item["processes"] == ["StarRail.exe"], err


def test_unknown_name_is_asked_back():
    module = _load()
    item, err = module.resolve("把原神关了")
    assert item is None
    assert "不确定" in err and "星穹铁道" in err, err


def test_empty_name_is_asked_back():
    module = _load()
    item, err = module.resolve("")
    assert item is None and "要关哪个" in err


# —— 拒绝路径 ——


def test_system_processes_are_denied():
    module = _load()
    for name in ("pythonw.exe", "explorer.exe", "veyra.exe", "svchost.exe"):
        assert module._denied({"processes": [name]}), f"{name} 应该被拒绝"


def test_close_refuses_unknown_target_without_touching_anything():
    module = _load()
    text = module.app_close(target="原神", ctx=_Ctx())
    assert "不确定" in text, text


def test_close_refuses_empty_target():
    module = _load()
    text = module.app_close(target="", ctx=_Ctx())
    assert "要关哪个" in text, text


def test_extra_allow_list_is_parsed():
    module = _load()
    conf = module._cfg(_Ctx({"allow_extra": "Foo.exe，Bar.exe , "}))
    assert module._extra_allowed(conf) == {"foo.exe", "bar.exe"}


def test_defaults_do_not_hardcode_machine_paths():
    module = _load()
    conf = module._cfg(None)
    assert conf["mumu_manager"] == ""
    raw = (MODULE.parent / "manifest.json").read_text(encoding="utf-8-sig")
    assert "E:\\\\MuMuPlayer" not in raw, "manifest 里不该再写死本机盘符"


def _patch_mumu_helpers(module, *, process=(), common=(), which=None):
    old = (
        module._mumu_process_candidates,
        module._mumu_common_candidates,
        module.shutil.which,
    )
    module._mumu_process_candidates = lambda: list(process)
    module._mumu_common_candidates = lambda: list(common)
    module.shutil.which = lambda name: which
    return old


def _restore_mumu_helpers(module, old):
    (
        module._mumu_process_candidates,
        module._mumu_common_candidates,
        module.shutil.which,
    ) = old


def test_resolve_mumu_manager_prefers_configured_path():
    module = _load()
    with temp_dir("mumu_configured") as base:
        exe = base / "nx_main" / "MuMuManager.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("", encoding="utf-8")
        assert module._resolve_mumu_manager(str(exe)) == str(exe)


def test_resolve_mumu_manager_falls_back_to_running_process():
    module = _load()
    with temp_dir("mumu_running") as base:
        exe = base / "nx_main" / "MuMuManager.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("", encoding="utf-8")
        old = _patch_mumu_helpers(module, process=[exe])
        try:
            # 手动填的路径不存在时，也要继续往进程目录找
            assert module._resolve_mumu_manager("C:/missing/MuMuManager.exe") == str(exe)
        finally:
            _restore_mumu_helpers(module, old)


def test_resolve_mumu_manager_uses_common_dir_and_returns_empty():
    module = _load()
    with temp_dir("mumu_common") as base:
        exe = base / "MuMuManager.exe"
        exe.write_text("", encoding="utf-8")
        old = _patch_mumu_helpers(module, common=[exe])
        try:
            assert module._resolve_mumu_manager("") == str(exe)
        finally:
            _restore_mumu_helpers(module, old)

    old = _patch_mumu_helpers(module, process=[], common=[], which=None)
    try:
        assert module._resolve_mumu_manager("") == ""
        assert module._resolve_mumu_manager("C:/missing/MuMuManager.exe") == ""
    finally:
        _restore_mumu_helpers(module, old)


def test_close_mumu_without_manager_explains_where_to_fill():
    module = _load()
    old = _patch_mumu_helpers(module, process=[], common=[], which=None)
    old_busy = module._game_busy
    module._game_busy = lambda: ""
    try:
        text = module.app_close(target="模拟器", ctx=_Ctx())
    finally:
        module._game_busy = old_busy
        _restore_mumu_helpers(module, old)
    assert "找不到 MuMuManager" in text, text
    assert "扩展" in text and "app_control" in text, text


# —— 模拟器状态报告（2026-11-21 用户被"全关了"骗过之后加的）——
# 报告必须由代码给，且**主程序还在时不许出现"全部关闭"**。


def _state(*, instances=(), main=None, services=()):
    return {
        "instances_total": 1,
        "instances_running": list(instances),
        "main": main,
        "services": list(services),
    }


def test_report_says_all_closed_only_when_main_is_gone():
    module = _load()
    text = module.mumu_report(_state())
    assert "实例：已关闭（没有在跑的实例）" in text, text
    assert "主程序(MuMuNxMain)：已退出" in text, text
    assert "结论：模拟器已全部关闭" in text, text


def test_report_refuses_to_claim_all_closed_while_main_runs():
    """这就是那次被骗的场景：实例退了、主程序还在。"""
    module = _load()
    text = module.mumu_report(_state(main={"pid": 32780, "exe": "MuMuNxMain.exe"}))
    assert "仍在运行（pid 32780）" in text, text
    assert "全部关闭" not in text, f"主程序还在，不能说全部关闭：{text}"
    assert "没关干净" in text, text


def test_report_mentions_background_services_as_normal():
    module = _load()
    text = module.mumu_report(
        _state(services=[{"pid": 2500, "exe": "MuMuNxService.exe"}])
    )
    assert "后台服务" in text and "不用关" in text, text
    # 后台服务在跑不影响"模拟器已全部关闭"的结论
    assert "结论：模拟器已全部关闭" in text, text


def test_report_naming_still_running_instances():
    module = _load()
    text = module.mumu_report(_state(instances=[0]))
    assert "仍在运行 → 0" in text, text
    assert "全部关闭" not in text, text
