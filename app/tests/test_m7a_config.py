"""m7a_config / m7a_set 的约定（按行改 YAML，保住注释）。

真实 config.yaml 的形态（2026-11-21 实测）：
    键: 值 # 中文说明
    父键:
      子键: 值
    power_plan: []          ← 列表，按行改会写坏
没有 PyYAML（也不该有：yaml round-trip 会把注释全丢掉）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from tests.test_persistence import scratch

M7A = Path(__file__).resolve().parents[2] / "data" / "extensions" / "m7a" / "m7a_tools.py"

CONFIG = """\
# 语言设置
locales: zh_CN

# 体力设置
power_enable: true # 是否启用清体力总开关。
power_plan: []
power_plan_keep: false # 是否在执行后保留整份体力计划。
instance_type: 拟造花萼（金） # 设置副本类型，可选值：拟造花萼（金）、凝滞虚影。
instance_names:
  拟造花萼（金）: 回忆之蕾
  历战余响: 毁灭的开端 # 配置各副本类型的名称。

# 路径
game_path: C:\\Program Files\\Star Rail\\StarRail.exe # 游戏安装路径。
"""


def _load():
    spec = importlib.util.spec_from_file_location("m7a_tools_cfg_under_test", M7A)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Ctx:
    def __init__(self, folder: Path, allow_write: bool = True) -> None:
        self.config = {"m7a_dir": str(folder), "feat_config_write": allow_write}
        self.bridge = None


def _install() -> Path:
    folder = scratch()
    (folder / "m7a.exe").write_bytes(b"MZ")
    (folder / "config.yaml").write_text(CONFIG, encoding="utf-8")
    return folder


# —— 读 ——


def test_config_overview_groups_by_prefix():
    module = _load()
    text = module.m7a_config(ctx=_Ctx(_install()))
    assert "config.yaml 共" in text, text
    assert "power_*" in text or "instance_*" in text, text


def test_config_search_by_chinese_label():
    module = _load()
    text = module.m7a_config(query="体力", ctx=_Ctx(_install()))
    assert "power_enable = true" in text, text
    assert "是否启用清体力总开关" in text, text
    assert "# # " not in text, "注释不该显示成 # #"


def test_config_search_nested_key_by_label():
    module = _load()
    text = module.m7a_config(query="历战余响", ctx=_Ctx(_install()))
    assert "instance_names.历战余响 = 毁灭的开端" in text, text


def test_config_missing_file_is_honest():
    module = _load()
    folder = scratch()
    (folder / "m7a.exe").write_bytes(b"MZ")
    text = module.m7a_config(ctx=_Ctx(folder))
    assert "找不到配置文件" in text, text


# —— 改 ——


def _read(folder: Path) -> str:
    return (folder / "config.yaml").read_text(encoding="utf-8")


def test_set_scalar_keeps_comment_and_format():
    module = _load()
    folder = _install()
    text = module.m7a_set(key="power_enable", value="false", ctx=_Ctx(folder))
    assert "改好了" in text and "true → false" in text, text
    raw = _read(folder)
    assert "power_enable: false # 是否启用清体力总开关。" in raw, raw
    assert "locales: zh_CN" in raw and "game_path:" in raw, "别的行不该被动"


def test_set_nested_key():
    module = _load()
    folder = _install()
    text = module.m7a_set(key="instance_names.历战余响", value="另一个关卡", ctx=_Ctx(folder))
    assert "改好了" in text, text
    raw = _read(folder)
    assert "  历战余响: 另一个关卡" in raw, raw
    assert "拟造花萼（金）: 回忆之蕾" in raw, "同级子键不该被动"


def test_set_makes_a_backup():
    module = _load()
    folder = _install()
    module.m7a_set(key="power_enable", value="false", ctx=_Ctx(folder))
    backups = list(folder.glob("config.yaml.bak-veyra-*"))
    assert backups, "改配置必须留备份"
    assert "power_enable: true" in backups[0].read_text(encoding="utf-8")


def test_set_refuses_lists():
    module = _load()
    folder = _install()
    text = module.m7a_set(key="power_plan", value="something", ctx=_Ctx(folder))
    assert "列表" in text and "图形界面" in text, text
    assert "power_plan: []" in _read(folder), "拒绝了就不能动文件"


def test_set_refuses_paths_and_tokens():
    module = _load()
    for key in ("game_path", "python_exe_path", "telegram_bot_token", "browser_debug_port"):
        text = module.m7a_set(key=key, value="x", ctx=_Ctx(_install()))
        assert "我不改" in text, f"{key} 应该被拒绝：{text}"


def test_set_unknown_key_is_honest():
    module = _load()
    text = module.m7a_set(key="不存在的键", value="1", ctx=_Ctx(_install()))
    assert "没找到配置项" in text, text


# —— 写权限开关（2026-11-21 用户确认：默认关）——


def test_set_is_off_by_default():
    module = _load()
    folder = _install()
    text = module.m7a_set(key="power_enable", value="false", ctx=_Ctx(folder, allow_write=False))
    assert "默认关着" in text and "允许她改配置文件" in text, text
    assert "power_enable: true" in _read(folder), "开关没开就一个字节都不能动"


def test_behavior_keys_stay_blocked_even_when_switch_is_on():
    """定时 / 开机自启 / 完成后关机循环 —— 她永远不该碰（哪怕开关开着）。"""
    module = _load()
    folder = _install()
    for key in ("scheduled_time", "autostart_open_gui", "after_finish"):
        text = module.m7a_set(key=key, value="4:00", ctx=_Ctx(folder, allow_write=True))
        assert "我不改" in text, f"{key} 应该被拒绝：{text}"
    assert "scheduled_time" not in _read(folder), "被拒绝的键不能出现在文件里"


def test_userdata_layout_paths_preferred_over_legacy_root():
    module = _load()
    folder = scratch()
    (folder / "m7a.exe").write_bytes(b"")
    (folder / "userdata" / "logs" / "runs").mkdir(parents=True)
    (folder / "userdata" / "exports").mkdir(parents=True)
    (folder / "userdata" / "config.yaml").write_text(CONFIG, encoding="utf-8")
    (folder / "userdata" / "exports" / "characters.json").write_text('{"characters": []}', encoding="utf-8")

    conf = {"m7a_dir": str(folder)}
    assert module._config_path(conf) == folder / "userdata" / "config.yaml"
    assert module._runs_dir(conf) == folder / "userdata" / "logs" / "runs"
    assert module._panel_path(conf) == folder / "userdata" / "exports" / "characters.json"
