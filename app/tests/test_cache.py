"""设置页缓存：统计和清理不碰人设/笔记/导入记忆。"""

from __future__ import annotations

import os
from pathlib import Path

from agent_core.session import SessionStore
from services import cache_service, chat_media
from tests.support import test_tmp_root


def _base() -> Path:
    base = test_tmp_root()
    base.mkdir(parents=True, exist_ok=True)
    return base


def test_image_cache_stats_and_clear():
    old = chat_media.MEDIA_DIR
    folder = _base() / "cache_media_test"
    folder.mkdir(parents=True, exist_ok=True)
    for path in folder.glob("*"):
        path.unlink()
    chat_media.MEDIA_DIR = folder
    try:
        (folder / "a.png").write_bytes(b"12345")
        (folder / "b.png").write_bytes(b"123")
        stats = chat_media.stats()
        assert stats["count"] == 2
        assert stats["bytes"] == 8
        assert chat_media.clear() == 2
        assert chat_media.stats()["count"] == 0
    finally:
        chat_media.MEDIA_DIR = old


def test_text_cache_stats_and_archive_clear():
    old_sessions = cache_service.SESSION_DIR
    old_archive = cache_service.ARCHIVE_DIR
    base = _base() / "cache_text_test"
    sessions = base / "sessions"
    archive = base / "archive"
    sessions.mkdir(parents=True, exist_ok=True)
    archive.mkdir(parents=True, exist_ok=True)
    for path in list(sessions.glob("*")) + list(archive.glob("*")):
        path.unlink()
    (sessions / "a.json").write_text('{"turns": []}', encoding="utf-8")
    (sessions / "b.json").write_text('{"turns": []}', encoding="utf-8")
    (archive / "c.json").write_text('{"turns": []}', encoding="utf-8")
    cache_service.SESSION_DIR = sessions
    cache_service.ARCHIVE_DIR = archive
    try:
        stats = cache_service.text_stats()
        assert stats["sessions"] == 2
        assert stats["archive"] == 1
        assert stats["count"] == 3
        removed = cache_service.clear_archive()
        assert removed["count"] == 1
        assert cache_service.text_stats()["archive"] == 0
    finally:
        cache_service.SESSION_DIR = old_sessions
        cache_service.ARCHIVE_DIR = old_archive


def test_session_store_clear_all_removes_files():
    folder = _base() / "cache_sessions_test"
    folder.mkdir(parents=True, exist_ok=True)
    for path in folder.glob("*.json"):
        path.unlink()
    store = SessionStore(persist_dir=folder, ttl_seconds=0)
    store.get("a").add_user("hello")
    store.get("b").add_user("world")
    assert len(list(folder.glob("*.json"))) == 2
    assert store.clear_all() == 2
    assert list(folder.glob("*.json")) == []
    assert len(store.get("a").turns) == 0
