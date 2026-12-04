"""记忆面板要藏掉桌面操控的一次性上下文（desk:scratch）。

它不是真对话：每条桌面指令前会被清空，也不写进她的人格记忆
（`chat_web.DESKTOP_KEY`）。会话列表那边本来就过滤掉了，记忆面板要一致。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from services import memory
from tests.support import test_tmp_root


def _dirs() -> tuple[Path, Path, Path]:
    base = test_tmp_root() / "memory_hidden_test"
    base.mkdir(parents=True, exist_ok=True)
    out = []
    for name in ("sessions", "imported", "archive"):
        folder = base / name
        folder.mkdir(parents=True, exist_ok=True)
        for path in folder.glob("*"):
            if path.is_file():
                path.unlink()
        out.append(folder)
    return out[0], out[1], out[2]


def _write(path: Path, key: str, turns: list[tuple[str, str]]) -> None:
    path.write_text(
        json.dumps(
            {
                "key": key,
                "updated_at": 1000.0,
                "turns": [{"role": role, "content": text} for role, text in turns],
                "summary": "",
                "facts": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_overview_and_search_hide_desktop_scratch():
    sessions, imported, archive = _dirs()
    _write(sessions / "a.json", "web:main", [("user", "你好")])
    _write(
        sessions / "b.json",
        "desk:scratch",
        [("user", "打开哔哩哔哩"), ("assistant", "[431, 21] true www.bilibili.com")],
    )
    old = (memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR)
    memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR = sessions, imported, archive
    try:
        data = memory.overview()
        assert [item["key"] for item in data["sessions"]] == ["web:main"]
        assert data["total_turns"] == 1

        found = memory.search("打开")
        assert found["results"] == []
        assert found["scanned_turns"] == 1  # 只扫了 web:main 那一条
    finally:
        memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR = old
