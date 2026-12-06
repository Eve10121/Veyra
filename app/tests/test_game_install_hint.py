r"""游戏卡片：没装助手时给官网链接（manifest 的 detect 段 + homepage）。"""

from __future__ import annotations

import json
from pathlib import Path

from services import extensions as ext_assets

from tests.support import temp_dir


def test_install_detection_uses_detect_block():
    with temp_dir("game_detect") as base:
        folder = base / "m7a"
        folder.mkdir()
        ext = ext_assets.Extension(name="m7a")
        ext.detect = {"config_key": "m7a_dir", "check": "m7a.exe"}
        ext.config = {"m7a_dir": str(folder)}

        assert ext_assets.install_ok(ext) is False, "空目录不该算已安装"
        (folder / "m7a.exe").write_text("x", encoding="utf-8")
        assert ext_assets.install_ok(ext) is True

        ext.detect = {}
        assert ext_assets.install_ok(ext) is False, "没有 detect/install 时要保守"


def test_detect_paths_autofills_empty_config():
    with temp_dir("game_detect_paths") as base:
        folder = base / "MAA"
        folder.mkdir()
        (folder / "MaaCore.dll").write_text("x", encoding="utf-8")
        ext = ext_assets.Extension(name="maa_autofill_test")
        ext.detect = {
            "config_key": "maa_dir",
            "check": "MaaCore.dll",
            "paths": [str(folder)],
        }
        ext.config = {}

        assert ext_assets.install_ok(ext) is True
        assert ext.config["maa_dir"] == str(folder), "探测到的目录要填回内存配置，工具才用得上"


def test_game_extensions_declare_homepage():
    root = Path(__file__).resolve().parents[2] / "data" / "extensions"
    wanted = {"maa": "https://maa.plus/", "m7a": "https://m7a.top/"}
    for name, url in wanted.items():
        data = json.loads((root / name / "manifest.json").read_text(encoding="utf-8-sig"))
        assert data.get("homepage") == url
