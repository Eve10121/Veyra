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


def test_game_extensions_declare_homepage():
    root = Path(__file__).resolve().parents[2] / "data" / "extensions"
    wanted = {"maa": "https://maa.plus/", "m7a": "https://m7a.top/"}
    for name, url in wanted.items():
        data = json.loads((root / name / "manifest.json").read_text(encoding="utf-8-sig"))
        assert data.get("homepage") == url
