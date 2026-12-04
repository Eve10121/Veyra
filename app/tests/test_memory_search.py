"""记忆检索要能吃归档文件（裸列表那种），以前归档一有东西就 500。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from services import memory
from tests.support import test_tmp_root


def _dirs() -> tuple[Path, Path, Path]:
    base = test_tmp_root() / "memory_search_test"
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


def _patch(sessions: Path, imported: Path, archive: Path):
    old = (memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR)
    memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR = sessions, imported, archive
    return old


def _restore(old):
    memory.SESSION_DIR, memory.IMPORTED_DIR, memory.ARCHIVE_DIR = old


def test_search_reads_bare_list_archive():
    """归档是裸列表（[{archived_at, turns}]）时不能炸。"""
    sessions, imported, archive = _dirs()
    (sessions / "a.json").write_text(
        json.dumps(
            {
                "key": "web:main",
                "updated_at": 1794800000.0,
                "turns": [{"role": "user", "content": "最近提过甲市"}],
                "summary": "",
                "facts": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (archive / "web_main.json").write_text(
        json.dumps(
            [
                {
                    "archived_at": "2026-11-04 12:33:39",
                    "turns": [{"role": "user", "content": "老对话里也提过甲市湿地"}],
                },
                {
                    "archived_at": "",
                    "turns": [{"role": "assistant", "content": "别的话题"}],
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    old = _patch(sessions, imported, archive)
    try:
        data = memory.search("甲市")
        assert len(data["results"]) == 2
        # 时间戳字符串要能转成秒，且新消息排在老消息前面
        assert data["results"][0]["source"] == "session"
        assert data["results"][1]["source"] == "archive"
        assert data["scanned_turns"] == 3
    finally:
        _restore(old)


def test_search_accepts_entries_dict_archive():
    """{"entries":[...]} 那种写法也认。"""
    sessions, imported, archive = _dirs()
    (archive / "web_x.json").write_text(
        json.dumps(
            {
                "key": "web:x",
                "entries": [
                    {"archived_at": "2026-11-05 10:00:00", "turns": [{"role": "user", "content": "甲市"}]}
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    old = _patch(sessions, imported, archive)
    try:
        data = memory.search("甲市")
        assert len(data["results"]) == 1
        assert data["results"][0]["key"] == "web:x"
    finally:
        _restore(old)


def test_when_parses_strings_and_numbers():
    assert memory._when(1794800000.5) == 1794800000.5
    assert memory._when("1794800000") == 1794800000.0
    assert memory._when("2026-11-04 12:33:39") > 0
    assert memory._when("") == 0.0
    assert memory._when("乱写") == 0.0


def test_overview_active_follows_switch():
    """面板里的「（当前）」要跟着真实会话走，不能写死 web:main。

    2026-11-19 用户实测：切到「人格A」以后，标签还贴在 veyra 后面。
    """
    sessions, imported, archive = _dirs()
    for name, key in (("a.json", "web:main"), ("b.json", "web:persona-a")):
        (sessions / name).write_text(
            json.dumps(
                {"key": key, "updated_at": 1794800000.0, "turns": [], "summary": "", "facts": []},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    old = _patch(sessions, imported, archive)
    try:
        data = memory.overview("web:persona-a")
        assert data["active_key"] == "web:persona-a"
        assert [s["key"] for s in data["sessions"] if s["active"]] == ["web:persona-a"]

        data = memory.overview("web:main")
        assert [s["key"] for s in data["sessions"] if s["active"]] == ["web:main"]
    finally:
        _restore(old)
