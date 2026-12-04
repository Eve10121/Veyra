"""第三批记忆优化测试：SQLite FTS5 + BM25 索引、召回元信息、实时写入回调与撤销路由。"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

from agent_core import recall, recall_index
from agent_core.session import Conversation
from agent_setup import TurnSummaryMemory
from services import memory_profile, memory_recall
from tests.test_http_routes import _json, _live_server, _req
from tests.support import test_tmp_root


def _tmp_dir(name: str = "memory_batch3_test") -> Path:
    base = test_tmp_root() / name
    base.mkdir(parents=True, exist_ok=True)
    for path in sorted(base.rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
    for folder in ("sessions", "imported", "archive", "notes", "profiles"):
        (base / folder).mkdir(parents=True, exist_ok=True)
    return base


class _FakeExtractLLM:
    def __init__(self, reply: str = "[]") -> None:
        self.reply = reply
        self.model = "fake-facts"
        self.last_usage = {"prompt_tokens": 8, "completion_tokens": 4}

    async def chat(self, _messages, **_kwargs) -> str:
        return self.reply


def test_fts_index_ranks_bm25_and_reuses_unchanged_file():
    base = _tmp_dir()
    archive_file = base / "archive" / "web_main.json"
    archive_file.write_text(
        json.dumps(
            [
                {
                    "archived_at": "2026-11-28 20:00:00",
                    "turns": [
                        {"role": "user", "content": "老码头火锅店在清江浦区淮海西路"},
                        {"role": "assistant", "content": "记住了，周末一起去试试"},
                        {"role": "user", "content": "今天天气真好随便聊聊"},
                    ],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    hits = recall.search_paths([archive_file], "老码头火锅店", limit=3)
    assert hits
    assert "老码头火锅店" in hits[0]["content"]
    assert hits[0]["pair_content"].startswith("记住了")

    db_file = base / "recall_fts.sqlite3"
    assert db_file.is_file()
    first_mtime = db_file.stat().st_mtime_ns

    # 文件未变化时命中缓存，不重建记录；修改文件后自动增量刷新
    hits_cached = recall.search_paths([archive_file], "老码头", limit=2)
    assert hits_cached and "清江浦区" in hits_cached[0]["content"]

    time.sleep(0.02)
    archive_file.write_text(
        json.dumps(
            [
                {
                    "archived_at": "2026-12-01 19:00:00",
                    "turns": [
                        {"role": "user", "content": "海底捞火锅新店开了，位置在万达三楼"},
                        {"role": "assistant", "content": "好呀，周末去试试"},
                    ],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    updated_hits = recall.search_paths([archive_file], "万达", limit=2)
    assert updated_hits and "万达三楼" in updated_hits[0]["content"]
    assert recall.search_paths([archive_file], "老码头", limit=2) == []
    assert db_file.stat().st_mtime_ns >= first_mtime


def test_fts_index_enforces_persona_isolation():
    base = _tmp_dir()
    main_file = base / "archive" / "web_main.json"
    alt_file = base / "archive" / "web_dafeiyu.json"
    main_file.write_text(
        json.dumps(
            [{"archived_at": "2026-11-29 10:00:00", "turns": [{"role": "user", "content": "主会话喜欢抹茶拿铁"}]}],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    alt_file.write_text(
        json.dumps(
            [{"archived_at": "2026-11-29 10:05:00", "turns": [{"role": "user", "content": "大肥鱼人格秘密：海底藏宝图"}]}],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 两份档都写进同一个 FTS 库，各自查询仍严格隔离
    alt_hits = recall.search_paths([alt_file], "藏宝图", limit=2)
    assert alt_hits and "藏宝图" in alt_hits[0]["content"]

    cross_hits = recall.search_paths([main_file], "藏宝图", limit=2)
    assert cross_hits == []
    assert recall_index.index_path_for([main_file]).is_file()


async def test_recall_prepare_populates_recall_meta():
    base = _tmp_dir()
    old_profile_dir = memory_profile.PROFILE_DIR
    memory_profile.PROFILE_DIR = base / "profiles"
    try:
        (base / "archive" / "web_main.json").write_text(
            json.dumps(
                [
                    {
                        "archived_at": "2026-11-25 18:00:00",
                        "digest": "聊过苏州园林游览路线",
                        "turns": [{"role": "user", "content": "拙政园早上七点半开门"}],
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (base / "notes" / "苏州攻略.md").write_text(
            "# 景点预约\n拙政园需要提前三天在公众号预约门票。\n",
            encoding="utf-8",
        )
        conv = Conversation(key="web:main")
        await memory_recall.prepare(
            conv,
            "上次说的拙政园攻略是什么",
            session_dir=base / "sessions",
            imported_dir=base / "imported",
            llm=None,
        )
        assert conv._recall_meta["archive"] >= 1
        assert conv._recall_meta["notes"] == ["苏州攻略"]
    finally:
        memory_profile.PROFILE_DIR = old_profile_dir


async def test_quick_facts_triggers_on_facts_added_callback(make_settings):
    base = _tmp_dir()
    old_profile_dir = memory_profile.PROFILE_DIR
    memory_profile.PROFILE_DIR = base / "profiles"
    try:
        settings = make_settings(
            memory_summary=True,
            memory_summary_every=20,
            session_dir=str(base / "sessions"),
        )
        mem = TurnSummaryMemory(settings, llm=None)
        mem.facts_llm = _FakeExtractLLM('[{"slot": "偏好", "text": "喝美式不加糖"}]')
        events: list[tuple[str, list[dict]]] = []
        mem.on_facts_added = lambda key, items: events.append((key, items))

        conv = Conversation(key="web:main")
        assert mem.schedule_quick_facts(conv, "记住我喝美式不加糖", "记下啦") is True
        await asyncio.gather(*list(mem.summary_tasks))

        assert len(events) == 1
        assert events[0][0] == "web:main"
        assert events[0][1] == [{"slot": "偏好", "text": "喝美式不加糖"}]
    finally:
        memory_profile.PROFILE_DIR = old_profile_dir


def test_profile_remove_item_and_undo_skips_pinned():
    base = _tmp_dir()
    old_profile_dir = memory_profile.PROFILE_DIR
    memory_profile.PROFILE_DIR = base / "profiles"
    try:
        memory_profile.save(
            "web:main",
            [
                {"slot": "关系", "text": "称呼主人阿哲", "pinned": True},
                {"slot": "偏好", "text": "喜欢喝乌龙茶", "pinned": False},
            ],
        )
        assert memory_profile.remove_item("web:main", "喜欢喝乌龙茶", slot="偏好") is True
        assert [it["text"] for it in memory_profile.items("web:main")] == ["称呼主人阿哲"]

        # 已钉住条目不允许通过自动撤销接口删掉
        assert memory_profile.remove_item("web:main", "称呼主人阿哲", slot="关系") is False
        assert len(memory_profile.items("web:main")) == 1
    finally:
        memory_profile.PROFILE_DIR = old_profile_dir


def test_http_profile_undo_route():
    base = _tmp_dir("http_profile_undo_test")
    old_profile_dir = memory_profile.PROFILE_DIR
    memory_profile.PROFILE_DIR = base / "profiles"
    try:
        memory_profile.save(
            "web:main",
            [{"slot": "偏好", "text": "不吃香菜", "pinned": False}],
        )
        with _live_server() as (port, tok, _bridge, _hb):
            status, _headers, body = _req(
                port,
                "POST",
                "/api/memory/profile/undo",
                body={"key": "web:main", "slot": "偏好", "text": "不吃香菜"},
                headers={"X-Auth-Token": tok},
            )
            assert status == 200
            data = _json(body)
            assert data == {"ok": True, "removed": True, "key": "web:main"}
            assert memory_profile.items("web:main") == []
    finally:
        memory_profile.PROFILE_DIR = old_profile_dir
