from __future__ import annotations

import json

from agent_core.recall import archive_root


def write_archive(name: str, rounds: list[list[tuple[str, str]]], at: str = "2026-09-12 20:00:00"):
    """在测试临时目录里造一个归档文件，返回路径。"""
    from tests.test_persistence import scratch

    root = archive_root(scratch())
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{name}.json"
    data = [
        {
            "archived_at": at,
            "turns": [{"role": role, "content": content} for role, content in pairs],
        }
        for pairs in rounds
    ]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path
