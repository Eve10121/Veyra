"""分件形象正式资产（`assets/pet/rig/`）完整性测试。

保证运行时直接从正式目录读取 `pet.data.json` 与全部分件 PNG，不再依赖开发目录 `.preview/`。
"""

from __future__ import annotations

import json
from pathlib import Path

from paths import ASSETS_DIR
from services import live2d_models

RIG_DIR = ASSETS_DIR / "pet" / "rig"
RIG_JSON = RIG_DIR / "pet.data.json"


def _collect_part_files(node) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "file" and isinstance(value, str):
                found.add(value)
            else:
                found.update(_collect_part_files(value))
    elif isinstance(node, list):
        for item in node:
            found.update(_collect_part_files(item))
    return found


def test_rig_json_resolves_to_formal_assets_dir():
    resolved = live2d_models.rig_json()
    assert resolved is not None, "rig_json() 找不到 pet.data.json"
    assert resolved.resolve() == RIG_JSON.resolve(), (
        f"rig_json() 仍指向 {resolved}，应优先使用正式目录 {RIG_JSON}"
    )


def test_rig_json_all_referenced_parts_exist():
    data = json.loads(RIG_JSON.read_text(encoding="utf-8-sig"))
    refs = _collect_part_files(data)
    assert len(refs) > 0, "pet.data.json 里没有任何部件文件路径"
    missing = [rel for rel in sorted(refs) if not (RIG_DIR / rel).is_file()]
    empty = [rel for rel in sorted(refs) if (RIG_DIR / rel).stat().st_size <= 0]
    assert not missing, f"正式目录缺少分件图片：{missing}"
    assert not empty, f"正式目录分件图片为空：{empty}"


def test_pet_fallback_figure_is_committed():
    """旧静态立绘 figure.webp 已下线：宿主的兜底图必须是仓库里那张 PNG。"""
    assert live2d_models.STATIC_FIGURE.is_file(), (
        f"兜底立绘不存在：{live2d_models.STATIC_FIGURE}"
    )
    assert not (ASSETS_DIR / "figure.webp").exists(), (
        "figure.webp（旧静态立绘）已删除，别再放回 assets；桌宠默认走分件形象"
    )
