"""会话改名：title 存在会话 JSON 里，概览和会话列表都要带出来。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from agent_core.session import Conversation
from services import memory
from tests.support import test_tmp_root


def _dirs() -> tuple[Path, Path, Path]:
    base = test_tmp_root() / "session_title_test"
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


def test_title_roundtrips_through_dict():
    conv = Conversation(key="web:main")
    conv.title = "写代码那个"
    data = conv.to_dict()
    assert data["title"] == "写代码那个"
    again = Conversation.from_dict(data)
    assert again.title == "写代码那个"


def test_title_shows_up_in_memory_overview():
    sessions, imported, archive = _dirs()
    payload = {
        "key": "web:main",
        "title": "写代码那个",
        "updated_at": 1000.0,
        "turns": [{"role": "user", "content": "你好"}],
        "summary": "",
        "facts": [],
    }
    (sessions / "a.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    old = (memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR)
    memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR = sessions, imported, archive
    try:
        rows = memory.overview()["sessions"]
        assert rows[0]["title"] == "写代码那个"
        assert rows[0]["key"] == "web:main"
    finally:
        memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR = old


def test_missing_title_reads_as_empty():
    sessions, imported, archive = _dirs()
    (sessions / "a.json").write_text(
        json.dumps({"key": "web:x", "turns": [], "facts": []}), encoding="utf-8"
    )
    old = (memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR)
    memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR = sessions, imported, archive
    try:
        rows = memory.overview()["sessions"]
        assert rows[0]["title"] == ""
    finally:
        memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR = old
