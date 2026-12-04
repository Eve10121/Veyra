r"""事实档案的 UPDATE / DELETE（2026-11-27）。

原来只有「新增」：模型推翻旧偏好时只会多写一条，档案里就会同时存在
「爱喝可乐」和「不爱喝可乐了」，只能靠每槽 6 条的上限慢慢挤掉。
现在抽取结果可以带 `op`：

- `update`：按 `target` 找到旧条目再替换（找不到就当新增——模型常把 update 当 add 用）；
- `delete`：按 `target` 找到旧条目再删除（**pinned 不许删**，找不到就跳过）。

两条入口都要认：合并路径的 `【事实】` 文本格式，和抽取路径的 JSON 数组。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from agent_core import memory
from services import memory_profile
from tests.support import test_tmp_root


def _tmp() -> Path:
    base = test_tmp_root() / "fact_ops_test"
    base.mkdir(parents=True, exist_ok=True)
    for path in base.rglob("*"):
        if path.is_file():
            path.unlink()
    memory_profile.PROFILE_DIR = base
    return base


def test_merge_delete_removes_matching_fact():
    _tmp()
    key = "web:main"
    memory_profile.merge(key, [{"slot": "偏好", "text": "爱喝可乐，一天两罐"}])

    touched = memory_profile.merge(key, [{"op": "delete", "slot": "偏好", "target": "爱喝可乐"}])

    assert memory_profile.items(key) == []
    assert touched and touched[0].startswith("删除")


def test_merge_delete_never_touches_pinned():
    _tmp()
    key = "web:main"
    memory_profile.save(key, [{"slot": "偏好", "text": "爱喝可乐", "pinned": True}])

    memory_profile.merge(key, [{"op": "delete", "slot": "偏好", "target": "爱喝可乐"}])

    assert [item["text"] for item in memory_profile.items(key)] == ["爱喝可乐"]


def test_merge_delete_unknown_target_is_noop():
    _tmp()
    key = "web:main"
    memory_profile.merge(key, [{"slot": "偏好", "text": "爱喝可乐"}])

    touched = memory_profile.merge(key, [{"op": "delete", "slot": "偏好", "target": "养猫"}])

    assert [item["text"] for item in memory_profile.items(key)] == ["爱喝可乐"]
    assert touched == []


def test_merge_update_replaces_target_text():
    _tmp()
    key = "web:main"
    memory_profile.merge(key, [{"slot": "偏好", "text": "爱喝可乐"}])

    memory_profile.merge(
        key,
        [{"op": "update", "slot": "偏好", "target": "爱喝可乐", "text": "改喝无糖可乐"}],
    )

    assert [item["text"] for item in memory_profile.items(key)] == ["改喝无糖可乐"]


def test_merge_update_without_target_falls_back_to_add():
    _tmp()
    key = "web:main"
    memory_profile.merge(key, [{"op": "update", "slot": "偏好", "text": "改喝无糖可乐"}])
    assert [item["text"] for item in memory_profile.items(key)] == ["改喝无糖可乐"]


def test_accept_keeps_delete_without_text():
    items = memory_profile.accept(
        [
            {"op": "delete", "slot": "进行中", "target": "周末重构前端"},
            {"op": "delete", "slot": "进行中"},  # 没 target → 丢
            {"op": "delete", "slot": "乱写", "target": "x"},  # 槽位不对 → 丢
        ]
    )
    assert items == [{"op": "delete", "slot": "进行中", "target": "周末重构前端"}]


def test_split_combined_parses_update_and_delete():
    text = (
        "【这一批】聊了可乐\n"
        "【摘要】他改喝无糖可乐了。\n"
        "【事实】\n"
        "- [更新] 偏好：爱喝可乐 → 改喝无糖可乐\n"
        "- [删除] 进行中：周末重构前端\n"
        "- 偏好：怕冷\n"
    )

    summary, facts, digest = memory._split_combined(text, 600)

    assert summary == "他改喝无糖可乐了。"
    assert digest == "聊了可乐"
    assert facts[0] == {
        "op": "update",
        "slot": "偏好",
        "target": "爱喝可乐",
        "text": "改喝无糖可乐",
    }
    assert facts[1] == {"op": "delete", "slot": "进行中", "target": "周末重构前端"}
    assert facts[2] == {"slot": "偏好", "text": "怕冷"}


def test_parse_json_array_accepts_op_and_target():
    raw = json.dumps(
        [
            {"op": "update", "slot": "偏好", "target": "爱喝可乐", "text": "改喝无糖可乐"},
            {"op": "delete", "slot": "进行中", "target": "周末重构前端"},
            {"slot": "偏好", "text": "怕冷"},
            {"op": "delete", "slot": "偏好"},  # 没 target → 丢
        ],
        ensure_ascii=False,
    )

    parsed = memory_profile._parse_json_array(raw)

    assert parsed[0]["op"] == "update" and parsed[0]["target"] == "爱喝可乐"
    assert parsed[1] == {"op": "delete", "slot": "进行中", "target": "周末重构前端"}
    assert parsed[2] == {"slot": "偏好", "text": "怕冷"}
    assert len(parsed) == 3
